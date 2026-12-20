"""Durable customer identity, metadata and sandbox records on the domain connection."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException

from ..external.bank_adapter import BankAdapter
from ..external.bank_client import BankApiClient
from ..external.delivery_adapter import DeliveryAdapter
from ..external.delivery_client import DeliveryApiClient
from ..external.errors import ExternalConnectionError
from ..external.mock_bank import MockBankServer
from ..external.mock_courier import MockCourierServer
from ..reliability.request_guard import SqlRequestGuard
from ..transaction.models import TransactionStatus as S
from ..transaction.repository import SqliteTransactionRepository
from ..transaction.service import TransactionService
from .returns import RETURN_SCHEMA, CustomerReturnService, CustomerTransactionPolicy

SESSION_SECONDS = 7 * 24 * 60 * 60

CUSTOMER_SCHEMA_SQL = RETURN_SCHEMA + """
CREATE TABLE IF NOT EXISTS customer_users (
    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_auth_identities (
    provider TEXT NOT NULL, subject TEXT NOT NULL, user_id TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (provider, subject));
CREATE INDEX IF NOT EXISTS customer_auth_identities_user ON customer_auth_identities(user_id);
CREATE TABLE IF NOT EXISTS customer_sessions (
    token_hash TEXT PRIMARY KEY, user_id TEXT, csrf_token TEXT NOT NULL, expires_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS customer_auth_attempts (
    key TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires_at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS customer_details (
    transaction_id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
    recipient_json TEXT, carrier TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_events (
    id TEXT PRIMARY KEY, transaction_id TEXT NOT NULL, kind TEXT NOT NULL,
    label TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(transaction_id, kind));
CREATE TABLE IF NOT EXISTS customer_deposits (
    transaction_id TEXT PRIMARY KEY, amount INTEGER NOT NULL, reference TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_transfers (
    request_key TEXT PRIMARY KEY, transaction_id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
    amount INTEGER NOT NULL, status TEXT NOT NULL, reference TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_shipments (
    waybill_no TEXT PRIMARY KEY, recipient TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS customer_session_expiry ON customer_sessions(expires_at);
CREATE INDEX IF NOT EXISTS customer_transaction_participants ON transactions(seller_id, buyer_id);
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return f"scrypt${salt}${value}"


def password_matches(password: str, encoded: str) -> bool:
    if not encoded or not isinstance(encoded, str):
        return False
    parts = encoded.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    _, salt, digest_hex = parts
    if not salt or not digest_hex:
        return False
    try:
        bytes.fromhex(salt)
    except ValueError:
        return False
    return hmac.compare_digest(password_hash(password, salt), encoded)


def sandbox_unit(method):
    """Commit sandbox work separately from the transaction's processing claim."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.store.atomic():
            return method(self, *args, **kwargs)
    return wrapped


class PersistentBank(MockBankServer):
    """The external system is a labeled sandbox; its receipts survive restarts."""
    def __init__(self, store: CustomerStore):
        super().__init__()
        self.store = store

    @sandbox_unit
    def make_deposit(self, transaction_id: str, amount: int) -> None:
        self.store.db.execute(
            "INSERT INTO customer_deposits VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (transaction_id, amount, f"TEST-DEP-{uuid.uuid4().hex}", now()),
        )

    @sandbox_unit
    def query_deposit(self, transaction_id: str) -> dict:
        self._check_reachable()
        row = self.store.db.execute(
            "SELECT amount, reference, created_at FROM customer_deposits WHERE transaction_id=?", (transaction_id,)
        ).fetchone()
        return {"found": True, "amount": row[0], "depositId": row[1], "depositedAt": row[2]} if row else {"found": False}

    @sandbox_unit
    def submit_transfer(self, kind: str, transaction_id: str, request_key: str) -> dict:
        self._check_reachable()
        existing = self.query_transfer(request_key)
        if existing["found"]:
            return {**existing, "duplicate": True}
        dep = self.query_deposit(transaction_id)
        opposite = self.store.db.execute(
            "SELECT 1 FROM customer_transfers WHERE transaction_id=?", (transaction_id,)
        ).fetchone()
        status = "DONE" if dep["found"] and not opposite else "REJECTED"
        if not opposite:
            self.store.db.execute(
                "INSERT INTO customer_transfers VALUES (?, ?, ?, ?, ?, ?, ?)",
                (request_key, transaction_id, kind, dep.get("amount", 0), status, f"TEST-BTX-{uuid.uuid4().hex}", now()),
            )
            return self.query_transfer(request_key)
        return {"found": True, "requestKey": request_key, "status": status, "bankTxId": None}

    @sandbox_unit
    def query_transfer(self, request_key: str) -> dict:
        self._check_reachable()
        row = self.store.db.execute(
            "SELECT transaction_id,kind,amount,status,reference FROM customer_transfers WHERE request_key=?", (request_key,)
        ).fetchone()
        if not row:
            return {"found": False, "requestKey": request_key}
        return {"found": True, "requestKey": request_key, "transactionId": row[0], "kind": row[1], "amount": row[2], "status": row[3], "bankTxId": row[4]}

    @sandbox_unit
    def all_transfers(self):
        rows = self.store.db.execute("SELECT request_key FROM customer_transfers ORDER BY created_at, request_key").fetchall()
        return [self.query_transfer(row[0]) for row in rows]

    def executed_transfers(self, transaction_id=None, kind=None):
        return [record for record in self.all_transfers()
                if record["status"] == "DONE"
                and (transaction_id is None or record["transactionId"] == transaction_id)
                and (kind is None or record["kind"] == kind)]


class PersistentCourier(MockCourierServer):
    def __init__(self, store: CustomerStore):
        super().__init__()
        self.store = store

    @sandbox_unit
    def add_shipment(self, waybill_no, recipient, delivered_at=None):
        self.store.db.execute(
            "INSERT INTO customer_shipments (waybill_no, recipient) VALUES (?, ?)", (waybill_no, recipient)
        )

    @sandbox_unit
    def query_shipment(self, waybill_no):
        if self.down:
            raise ExternalConnectionError("test courier: unavailable")
        row = self.store.db.execute(
            "SELECT recipient FROM customer_shipments WHERE waybill_no=?", (waybill_no,)
        ).fetchone()
        return {"found": bool(row), "waybillNo": waybill_no, "recipient": row[0] if row else None, "deliveredAt": None}


class CustomerStore:
    def __init__(self, path: str = ":memory:", *, repository=None):
        if repository is None and path != ":memory:":
            destination = Path(path).expanduser().resolve()
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass  # Preserve permissions of an existing database.
            else:
                os.close(descriptor)
            path = str(destination)
        self.repo = repository if repository is not None else SqliteTransactionRepository(path)
        self.db = self.repo.connection
        if repository is None:
            self.db.execute("PRAGMA busy_timeout=10000")
        self.db.executescript(CUSTOMER_SCHEMA_SQL)
        self.db.commit()
        self.guard = SqlRequestGuard(self.repo)
        self.bank = PersistentBank(self)
        self.courier = PersistentCourier(self)
        self.service = TransactionService(
            self.repo, CustomerTransactionPolicy(), self.guard,
            BankAdapter(BankApiClient(self.bank)), DeliveryAdapter(DeliveryApiClient(self.courier)),
            context_loader=self.load_return_context,
        )
        self.return_service = CustomerReturnService(self)
        self.recover()

    def load_return_context(self, tx):
        with self.atomic():
            row = self.db.execute("SELECT 1 FROM customer_returns WHERE transaction_id=?", (tx.id,)).fetchone()
            if row is None:
                return None
            return {"transaction": self.return_service.repository.get(tx.id), "now": self.return_service.clock()}

    @contextmanager
    def atomic(self):
        # BEGIN IMMEDIATE serializes competing joins and transitions across processes,
        # while the domain repository lock also protects this shared connection.
        with self.repo.atomic():
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            yield

    def close(self):
        self.repo.close()

    def recover(self):
        report = self.service.recover_processing_transactions()
        with self.atomic():
            for transaction_id, _, code in report.outcomes:
                if code == "COMPLETED":
                    self.event(transaction_id, "COMPLETED", "구매확정 및 테스트 지급 완료")
                elif code == "CANCELLED":
                    self.event(transaction_id, "CANCELLED", "거래 취소 및 테스트 환불 완료")
                elif code == "WAYBILL_REGISTERED":
                    self.event(transaction_id, "WAYBILL_REGISTERED", "운송장 확인 및 등록 완료")

    def user(self, user_id):
        row = self.db.execute("SELECT id,name,email FROM customer_users WHERE id=?", (user_id,)).fetchone()
        return {"id": row[0], "name": row[1], "email": row[2]} if row else None

    def resolve_supabase_user(
        self, subject: str, email: str, name: str, *, email_verified: bool = False
    ) -> dict:
        row = self.db.execute(
            "SELECT user_id FROM customer_auth_identities WHERE provider=? AND subject=?",
            ("supabase", subject),
        ).fetchone()
        if row:
            existing_user = self.user(row[0])
            if existing_user:
                return existing_user
        normalized_email = email.strip().casefold()
        existing = self.db.execute(
            "SELECT id FROM customer_users WHERE email=?",
            (normalized_email,),
        ).fetchone()
        if existing:
            if not email_verified:
                raise HTTPException(
                    403,
                    "기존 계정과 연동하려면 이메일 인증이 필요합니다.",
                )
            self.db.execute(
                "INSERT INTO customer_auth_identities (provider, subject, user_id, created_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                ("supabase", subject, existing[0], now()),
            )
            return self.user(existing[0])
        user_id = uuid.uuid4().hex
        stamp = now()
        self.db.execute(
            "INSERT INTO customer_users (id, email, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, normalized_email, name, "!supabase", stamp),
        )
        self.db.execute(
            "INSERT INTO customer_auth_identities (provider, subject, user_id, created_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            ("supabase", subject, user_id, stamp),
        )
        return self.user(user_id)

    def session(self, token):
        if not token:
            return None
        row = self.db.execute(
            "SELECT user_id,csrf_token,expires_at FROM customer_sessions WHERE token_hash=?", (digest(token),)
        ).fetchone()
        if not row or row[2] <= time.time():
            return None
        return {"user": self.user(row[0]) if row[0] else None, "csrf_token": row[1]}

    def new_session(self, old_token=None, user_id=None):
        if old_token:
            self.db.execute("DELETE FROM customer_sessions WHERE token_hash=?", (digest(old_token),))
        self.db.execute("DELETE FROM customer_sessions WHERE expires_at <= ?", (time.time(),))
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO customer_sessions VALUES (?, ?, ?, ?)", (digest(token), user_id, csrf, time.time() + SESSION_SECONDS))
        return token, {"user": self.user(user_id) if user_id else None, "csrf_token": csrf}

    def rate_limit(self, key, limit=10):
        key, stamp = digest(key), time.time()
        row = self.db.execute("SELECT attempts,expires_at FROM customer_auth_attempts WHERE key=?", (key,)).fetchone()
        if row and row[1] > stamp and row[0] >= limit:
            raise HTTPException(429, "로그인 시도가 많습니다. 15분 후 다시 시도하세요.")
        self.db.execute(
            "INSERT INTO customer_auth_attempts VALUES (?,1,?) ON CONFLICT(key) DO UPDATE SET attempts=CASE WHEN customer_auth_attempts.expires_at<=? THEN 1 ELSE customer_auth_attempts.attempts+1 END, expires_at=CASE WHEN customer_auth_attempts.expires_at<=? THEN ? ELSE customer_auth_attempts.expires_at END",
            (key, stamp + 900, stamp, stamp, stamp + 900),
        )

    def event(self, transaction_id, kind, label):
        stamp = now()
        self.db.execute("INSERT INTO customer_events VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING", (uuid.uuid4().hex, transaction_id, kind, label, stamp))
        self.db.execute("UPDATE customer_details SET updated_at=? WHERE transaction_id=?", (stamp, transaction_id))

    def transaction(self, transaction_id, actor_id):
        tx = self.repo.find_by_id(transaction_id)
        if not tx or actor_id not in (tx.seller_id, tx.buyer_id):
            raise HTTPException(404, "거래를 찾을 수 없습니다.")
        return tx

    def view(self, tx, actor_id):
        row = self.db.execute("SELECT title,description,recipient_json,carrier,created_at,updated_at FROM customer_details WHERE transaction_id=?", (tx.id,)).fetchone()
        role = "seller" if actor_id == tx.seller_id else "buyer"
        actions = []
        if tx.status == S.WAITING_BUYER and role == "seller": actions.append("share_invite")
        if tx.status == S.WAITING_DEPOSIT and role == "buyer": actions.append("test_deposit")
        if tx.status == S.DEPOSIT_CONFIRMED and role == "seller": actions.append("register_waybill")
        if tx.status == S.WAYBILL_REGISTERED and role == "buyer": actions.append("confirm_purchase")
        if tx.status in (S.WAITING_BUYER, S.WAITING_DEPOSIT, S.DEPOSIT_CONFIRMED): actions.append("cancel")
        has_return = self.db.execute("SELECT 1 FROM customer_returns WHERE transaction_id=?", (tx.id,)).fetchone()
        return_state = self.return_service.get_transaction_status(tx.id, actor_id) if has_return else None
        if return_state and return_state["payment_held"] and "confirm_purchase" in actions:
            actions.remove("confirm_purchase")
        events = self.db.execute("SELECT id,kind,label,created_at FROM customer_events WHERE transaction_id=? ORDER BY created_at, id", (tx.id,)).fetchall()
        dep = self.db.execute("SELECT reference FROM customer_deposits WHERE transaction_id=?", (tx.id,)).fetchone()
        transfers = dict(self.db.execute("SELECT kind,reference FROM customer_transfers WHERE transaction_id=? AND status='DONE'", (tx.id,)).fetchall())
        def participant(user_id):
            value = self.user(user_id)
            return {"id": value["id"], "name": value["name"]} if value else None
        return {
            "id": tx.id, "title": row[0], "description": row[1], "amount": tx.amount,
            "status": tx.status.value, "role": role, "seller": participant(tx.seller_id), "buyer": participant(tx.buyer_id),
            "created_at": row[4], "updated_at": row[5],
            "invite_path": f"/join?token={tx.invite_token}" if role == "seller" and tx.status == S.WAITING_BUYER else None,
            "recipient": json.loads(row[2]) if row[2] else None, "carrier": row[3], "waybill_no": tx.waybill_no,
            "events": [{"id": e[0], "kind": e[1], "label": e[2], "created_at": e[3]} for e in events],
            "bank": {"mode": "test", "deposit_received": bool(dep), "deposit_reference": dep[0] if dep else None,
                     "payout_reference": transfers.get("PAYOUT"), "refund_reference": transfers.get("REFUND")},
            "available_actions": actions,
            "return": return_state,
        }
