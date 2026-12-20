"""Run the customer stories against real Postgres, isolated from live demo data."""

import concurrent.futures
import os
import unittest
import uuid
from urllib.parse import parse_qs, urlparse

import psycopg
from app.customer.migration import (
    compare_snapshots,
    postgres_snapshot,
    restore_snapshot,
    sqlite_snapshot,
)
from app.customer.postgres import load_settings
from app.main import create_app
from fastapi.testclient import TestClient
from psycopg import sql

from tests import test_customer_api as stories

CONFIG = os.environ.get("ESCROW_POSTGRES_TEST_CONFIG")


@unittest.skipUnless(
    CONFIG, "Set ESCROW_POSTGRES_TEST_CONFIG for real PostgreSQL tests"
)
class CustomerPostgresTests(stories.CustomerApiTests):
    def setUp(self):
        self.schema = "escrow_test_migration_" + uuid.uuid4().hex
        self.addCleanup(self.drop_schema)
        super().setUp()

    def drop_schema(self):
        # The test owns only this randomly named schema, never escrow_customer.
        if not self.schema.startswith("escrow_test_migration_"):
            raise ValueError("Refusing to drop a non-test schema")
        with psycopg.connect(**load_settings(CONFIG), autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.schema)
                )
            )

    def make_app(self):
        return create_app(
            database_path=str(self.root / "qas.sqlite3"),
            customer_postgres_config=CONFIG,
            customer_postgres_schema=self.schema,
            carrier_delay_seconds=0,
        )

    def test_two_instances_accept_exactly_one_buyer(self):
        tx = self.create()
        token = parse_qs(urlparse(tx["invite_path"]).query)["token"][0]
        with (
            TestClient(self.make_app(), cookies=dict(self.stranger.cookies)) as other,
            concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool,
        ):
            futures = [
                pool.submit(
                    self.post, client, f"/invitations/{token}/join", stories.ADDRESS
                )
                for client in (self.buyer, other)
            ]
            self.assertEqual(
                sorted(f.result().status_code for f in futures), [200, 409]
            )

    def test_two_instances_confirm_with_one_transfer(self):
        tx = self.create()
        self.join(tx)
        self.fund(tx)
        self.ship(tx)
        with (
            TestClient(self.make_app(), cookies=dict(self.buyer.cookies)) as other,
            concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool,
        ):
            responses = list(
                pool.map(
                    lambda client: self.post(
                        client, f"/transactions/{tx['id']}/confirm"
                    ),
                    (self.buyer, other),
                )
            )
        self.assertEqual([r.status_code for r in responses], [200, 200])
        with self.app.state.customer_store.atomic():
            self.assertEqual(
                self.app.state.customer_store.db.execute(
                    "SELECT COUNT(*) FROM customer_transfers WHERE transaction_id=?",
                    (tx["id"],),
                ).fetchone(),
                (1,),
            )

    def test_connection_can_reopen_before_the_next_unit_of_work(self):
        self.app.state.customer_store.repo._postgres.close()
        self.assertEqual(self.seller.get("/api/customer/transactions").status_code, 200)

    def test_parameter_values_are_not_interpreted_as_sql(self):
        title = "물음표 ? % ' 한글 상품"
        response = self.post(
            self.seller, "/transactions", {"title": title, "amount": 1000}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["title"], title)

    def test_api_roles_cannot_use_customer_schema(self):
        with psycopg.connect(**load_settings(CONFIG), autocommit=True) as connection:
            for role in ("anon", "authenticated", "service_role"):
                self.assertEqual(
                    connection.execute(
                        "SELECT has_schema_privilege(%s,%s,'USAGE')",
                        (role, self.schema),
                    ).fetchone(),
                    (False,),
                )

    def test_sqlite_copy_preserves_all_fields_and_rejects_overwrite(self):
        source = self.root / "migration-source.sqlite3"
        app = create_app(
            database_path=str(self.root / "source-qas.sqlite3"),
            customer_database_path=str(source),
        )
        with TestClient(app) as client:
            session = client.get("/api/customer/session").json()
            response = client.post(
                "/api/customer/auth/signup",
                headers={"X-CSRF-Token": session["csrf_token"]},
                json={
                    "name": "이전 계정",
                    "email": "migration@example.com",
                    "password": stories.PASSWORD,
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            cookies = dict(client.cookies)
        target = self.schema + "_copy"
        try:
            snapshot = sqlite_snapshot(source)
            with psycopg.connect(
                **load_settings(CONFIG), autocommit=True, prepare_threshold=None
            ) as connection:
                result = restore_snapshot(connection, target, snapshot)
                self.assertTrue(
                    all(value["content_matches"] for value in result.values())
                )
                with self.assertRaisesRegex(ValueError, "Target must be empty"):
                    restore_snapshot(connection, target, snapshot)
                compare_snapshots(snapshot, postgres_snapshot(connection, target))
            with TestClient(
                create_app(
                    database_path=str(self.root / "copy-qas.sqlite3"),
                    customer_postgres_config=CONFIG,
                    customer_postgres_schema=target,
                ),
                cookies=cookies,
            ) as client:
                self.assertEqual(
                    client.get("/api/customer/session").json()["user"]["name"],
                    "이전 계정",
                )
        finally:
            with psycopg.connect(
                **load_settings(CONFIG), autocommit=True
            ) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(target)
                    )
                )


from tests import test_customer_qas_integration as integration


class CustomerPostgresQasIntegrationTests(CustomerPostgresTests, integration.CustomerQasIntegrationTests):
    """Run the same commit/hold/recovery cases on an isolated PostgreSQL schema."""

    def committed(self, tx):
        with psycopg.connect(**load_settings(CONFIG), autocommit=True) as connection:
            with connection.transaction():
                connection.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(self.schema)))
                return connection.execute('SELECT status FROM transactions WHERE id=%s', (tx['id'],)).fetchone()[0]


from tests import test_customer_return_integration as return_stories


class CustomerPostgresReturnIntegrationTests(CustomerPostgresTests, return_stories.CustomerReturnIntegrationTests):
    def make_app(self):
        return create_app(database_path=str(self.root / "qas.sqlite3"),
                          customer_postgres_config=CONFIG, customer_postgres_schema=self.schema,
                          carrier_delay_seconds=0, customer_return_runner_enabled=False)

    def committed(self, tx):
        return CustomerPostgresQasIntegrationTests.committed(self, tx)

    @unittest.skip("SQLite reopen case; PostgreSQL reconnect is tested separately")
    def test_receipt_restart_replay_and_late_request(self):
        pass
