"""PostgreSQL customer storage on a private schema and one atomic domain connection.

The existing customer unit of work is serialized, like SQLite BEGIN IMMEDIATE.
A transaction advisory lock preserves that contract across processes as well.
This demo intentionally uses one reconnectable connection, not a new pool library.
"""

import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus as PgTransactionStatus

from app.customer.store import CUSTOMER_SCHEMA_SQL
from app.transaction.models import Transaction, TransactionStatus
from app.transaction.repository import (
    ConcurrentModificationError,
    TransactionRepository,
)

DOMAIN_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY, seller_id TEXT NOT NULL, buyer_id TEXT,
    amount INTEGER NOT NULL, invite_token TEXT NOT NULL, waybill_no TEXT,
    status TEXT NOT NULL, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS operation_claims (
    transaction_id TEXT NOT NULL, operation_type TEXT NOT NULL,
    PRIMARY KEY (transaction_id, operation_type));
"""
TABLES = (
    "transactions",
    "operation_claims",
    "customer_users",
    "customer_auth_identities",
    "customer_sessions",
    "customer_auth_attempts",
    "customer_details",
    "customer_events",
    "customer_deposits",
    "customer_transfers",
    "customer_shipments",
    "customer_returns",
    "customer_return_receipts",
)


def load_settings(path):
    settings = json.loads(Path(path).read_text())
    allowed = {
        "host",
        "port",
        "dbname",
        "user",
        "password",
        "sslmode",
        "sslrootcert",
        "connect_timeout",
    }
    if set(settings) - allowed or settings.get("sslmode") != "verify-full":
        raise ValueError("PostgreSQL configuration must use verified TLS")
    return settings


def validate_schema(schema):
    if not re.fullmatch(r"escrow_[a-z0-9_]{1,55}", schema):
        raise ValueError("Use a dedicated escrow_ schema")
    return schema


def set_schema(connection, schema):
    connection.execute(
        sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(
            sql.Identifier(validate_schema(schema))
        )
    )


def initialize_schema(connection, schema):
    validate_schema(schema)
    with connection.transaction():
        connection.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(
                sql.Identifier(schema)
            )
        )
        for role in ("anon", "authenticated", "service_role"):
            if connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)
            ).fetchone():
                connection.execute(
                    sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(
                        sql.Identifier(schema), sql.Identifier(role)
                    )
                )
        set_schema(connection, schema)
        connection.execute(DOMAIN_SCHEMA_SQL + CUSTOMER_SCHEMA_SQL, prepare=False)


class CustomerConnection:
    """Adapt only DB-API bind markers for the shared, static customer SQL.

    All SQL syntax is portable. Parameter values are always bound by psycopg;
    they are never passed through the marker conversion or interpolated.
    """

    def __init__(self, repository):
        self.repository = repository

    @property
    def in_transaction(self):
        return (
            self.repository._postgres.info.transaction_status
            != PgTransactionStatus.IDLE
        )

    def execute(self, statement, parameters=()):
        with self.repository.atomic():
            return self.repository._postgres.execute(
                statement.replace("?", "%s"), parameters or None, binary=True
            )

    def executescript(self, statement):
        with self.repository.atomic():
            return self.repository._postgres.execute(statement, prepare=False)

    def commit(self):
        # Transaction ownership belongs to the repository's outermost atomic().
        if self.repository._depth == 0:
            self.repository._postgres.commit()


class PostgresTransactionRepository(TransactionRepository):
    engine = "postgresql"
    COLUMNS = (
        "id, seller_id, buyer_id, amount, invite_token, waybill_no, status, version"
    )

    def __init__(self, settings, *, schema="escrow_customer"):
        self.settings = settings
        self.schema = validate_schema(schema)
        self._lock = threading.RLock()
        self._depth = 0
        self._postgres = self._connect()
        self._connection = CustomerConnection(self)
        try:
            initialize_schema(self._postgres, self.schema)
        except BaseException:
            self._postgres.close()
            raise

    def _connect(self):
        return psycopg.connect(**self.settings, autocommit=True, prepare_threshold=None)

    @property
    def connection(self):
        return self._connection

    @property
    def lock(self):
        return self._lock

    @contextmanager
    def atomic(self):
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            if self._postgres.closed or self._postgres.broken:
                self._postgres.close()
                self._postgres = self._connect()
            # Reconnect only before work starts; never retry an uncertain commit.
            with self._postgres.transaction():
                set_schema(self._postgres, self.schema)
                self._postgres.execute("SET LOCAL lock_timeout = '10s'")
                self._postgres.execute("SET LOCAL statement_timeout = '15s'")
                self._postgres.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (self.schema,),
                )
                self._depth = 1
                try:
                    yield
                finally:
                    self._depth = 0

    def close(self):
        with self._lock:
            self._postgres.close()

    def commit_if_outside_atomic(self):
        # Every stand-alone statement is already executed within atomic().
        pass

    @staticmethod
    def _row_to_tx(row):
        return Transaction(
            id=row[0],
            seller_id=row[1],
            buyer_id=row[2],
            amount=row[3],
            invite_token=row[4],
            waybill_no=row[5],
            status=TransactionStatus(row[6]),
            version=row[7],
        )

    def find_by_id(self, transaction_id):
        with self.atomic():
            row = self.connection.execute(
                f"SELECT {self.COLUMNS} FROM transactions WHERE id=?", (transaction_id,)
            ).fetchone()
            return self._row_to_tx(row) if row else None

    def find_by_status(self, statuses):
        values = [status.value for status in statuses]
        if not values:
            return []
        with self.atomic():
            rows = self.connection.execute(
                f"SELECT {self.COLUMNS} FROM transactions WHERE status IN ({','.join('?' for _ in values)})",
                values,
            ).fetchall()
            return [self._row_to_tx(row) for row in rows]

    def find_all(self):
        with self.atomic():
            return [
                self._row_to_tx(row)
                for row in self.connection.execute(
                    f"SELECT {self.COLUMNS} FROM transactions ORDER BY id"
                ).fetchall()
            ]

    def save(self, transaction):
        with self.atomic():
            result = self.connection.execute(
                "UPDATE transactions SET buyer_id=?,waybill_no=?,status=?,version=version+1 WHERE id=? AND version=? AND status=? AND seller_id=? AND (buyer_id=? OR (buyer_id IS NULL AND ? IS NULL))",
                (
                    transaction.buyer_id,
                    transaction.waybill_no,
                    transaction.status.value,
                    transaction.id,
                    transaction.version,
                    transaction._stored_status.value,
                    transaction.seller_id,
                    transaction._stored_buyer_id,
                    transaction._stored_buyer_id,
                ),
            )
            if result.rowcount == 1:
                transaction.version += 1
                transaction.remember_persisted()
                return
            if self.connection.execute(
                "SELECT 1 FROM transactions WHERE id=?", (transaction.id,)
            ).fetchone():
                raise ConcurrentModificationError("Transaction changed concurrently")
            self.connection.execute(
                f"INSERT INTO transactions ({self.COLUMNS}) VALUES (?,?,?,?,?,?,?,?)",
                (
                    transaction.id,
                    transaction.seller_id,
                    transaction.buyer_id,
                    transaction.amount,
                    transaction.invite_token,
                    transaction.waybill_no,
                    transaction.status.value,
                    transaction.version,
                ),
            )
            transaction.remember_persisted()
