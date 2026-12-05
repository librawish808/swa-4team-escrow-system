"""Offline tests for Supabase Auth JWKS verification, identity sync, and compatibility."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from psycopg import sql

from app.customer.migration import restore_snapshot, sqlite_snapshot
from app.customer.store import password_hash, password_matches
from app.customer.supabase_auth import SupabaseAuthError, SupabaseAuthVerifier
from app.main import create_app

ADDRESS = {
    "recipient_name": "테스트 구매자",
    "recipient_phone": "01012345678",
    "postal_code": "12345",
    "address": "테스트시 테스트로 10",
    "address_detail": "101호",
}
LOCAL_PASSWORD = "Reliable-pass-2026!"
SUPABASE_URL = "https://example.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
AUDIENCE = "authenticated"


def _make_ec_keypair(kid: str):
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "ES256"
    return private_key, jwk


def _sign_token(
    private_key,
    kid: str,
    *,
    sub: str = "sub-1",
    email: str = "user@example.com",
    user_metadata: dict | None = None,
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    exp_offset: int = 3600,
):
    now_ts = int(time.time())
    payload = {
        "sub": sub,
        "email": email,
        "aud": audience,
        "iss": issuer,
        "iat": now_ts,
        "exp": now_ts + exp_offset,
    }
    if user_metadata is not None:
        payload["user_metadata"] = user_metadata
    return jwt.encode(payload, private_key, algorithm="ES256", headers={"kid": kid})


class _FakePostgresCursor:
    def __init__(self, sqlite_conn: sqlite3.Connection):
        self._conn = sqlite_conn
        self.description = []
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement, parameters=()):
        text = statement.as_string() if isinstance(statement, sql.Composable) else str(statement)
        cur = self._conn.execute(text.replace("%s", "?"), parameters or ())
        self.description = (
            [SimpleNamespace(name=col[0]) for col in cur.description]
            if cur.description
            else []
        )
        self._rows = cur.fetchall()
        return self

    def executemany(self, statement, rows):
        text = statement.as_string() if isinstance(statement, sql.Composable) else str(statement)
        self._conn.executemany(text.replace("%s", "?"), rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakePostgresConnection:
    """Minimal psycopg-compatible facade backed by in-memory SQLite for migration tests."""

    def __init__(self, extra_tables: list[str] | None = None):
        self._db = sqlite3.connect(":memory:")
        self._extra_tables = extra_tables or []

    def close(self):
        self._db.close()

    @contextmanager
    def transaction(self):
        yield

    def cursor(self):
        return _FakePostgresCursor(self._db)

    def execute(self, statement, parameters=(), *, prepare=True, binary=False):
        text = statement.as_string() if isinstance(statement, sql.Composable) else str(statement)
        normalized = text.strip()
        if normalized.startswith("SELECT table_name FROM information_schema.tables"):
            cur = _FakePostgresCursor(self._db)
            cur._rows = [(name,) for name in self._extra_tables]
            return cur
        if normalized.startswith(
            (
                "CREATE SCHEMA",
                "REVOKE ALL ON SCHEMA",
                "SET LOCAL ",
                "SET TRANSACTION ",
                "SELECT pg_advisory_xact_lock",
            )
        ):
            return _FakePostgresCursor(self._db)
        if normalized.startswith("SELECT 1 FROM pg_roles"):
            return _FakePostgresCursor(self._db)
        if not prepare:
            self._db.executescript(normalized)
            return _FakePostgresCursor(self._db)
        if normalized.startswith("SELECT EXISTS(SELECT 1 FROM "):
            table = normalized.split("FROM ", 1)[1].rstrip(")").strip().strip('"')
            count = self._db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            cur = _FakePostgresCursor(self._db)
            cur._rows = [(count > 0,)]
            return cur
        cur = _FakePostgresCursor(self._db)
        return cur.execute(normalized, parameters)


class SupabaseAuthTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.priv1, self.jwk1 = _make_ec_keypair("key-1")
        self.priv2, self.jwk2 = _make_ec_keypair("key-2")
        self.jwks_payload = {"keys": [self.jwk1]}
        self.jwks_calls = 0

        def load_jwks():
            self.jwks_calls += 1
            return self.jwks_payload

        self.verifier = SupabaseAuthVerifier(
            supabase_url=SUPABASE_URL,
            anon_key="anon-test-key",
            jwks_loader=load_jwks,
            refresh_cooldown_seconds=0.0,
        )
        self.app = self._make_app(self.verifier)
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.directory.cleanup()

    def _make_app(self, verifier=None):
        return create_app(
            database_path=str(self.root / "qas.sqlite3"),
            customer_database_path=str(self.root / "customer.sqlite3"),
            carrier_delay_seconds=0,
            supabase_verifier=verifier,
        )

    def _bearer(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_valid_jwt_provisions_user_and_identity(self):
        token = _sign_token(
            self.priv1,
            "key-1",
            sub="supa-user-1",
            email="Buyer.One@Example.COM",
            user_metadata={"full_name": "김테스트"},
        )
        res = self.client.get("/api/customer/session", headers=self._bearer(token))
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["auth_method"], "supabase")
        self.assertEqual(body["csrf_token"], "")
        self.assertEqual(body["user"]["email"], "buyer.one@example.com")
        self.assertEqual(body["user"]["name"], "김테스트")
        self.assertEqual(res.headers.get("vary"), "Cookie, Authorization")

        store = self.app.state.customer_store
        with store.atomic():
            identity_row = store.db.execute(
                "SELECT user_id FROM customer_auth_identities WHERE provider='supabase' AND subject=?",
                ("supa-user-1",),
            ).fetchone()
            user_row = store.db.execute(
                "SELECT id, password_hash FROM customer_users WHERE email=?",
                ("buyer.one@example.com",),
            ).fetchone()
        self.assertIsNotNone(identity_row)
        self.assertEqual(identity_row[0], user_row[0])
        self.assertEqual(user_row[1], "!supabase")

    def test_invalid_expired_wrong_audience_wrong_issuer_and_missing_email_rejected(self):
        other_priv, _ = _make_ec_keypair("key-1")
        bad_tokens = [
            _sign_token(other_priv, "key-1"),
            _sign_token(self.priv1, "key-1", exp_offset=-10),
            _sign_token(self.priv1, "key-1", audience="wrong-aud"),
            _sign_token(self.priv1, "key-1", issuer="https://evil.example.com/auth/v1"),
            _sign_token(self.priv1, "key-1", email="   "),
            "not-a-jwt",
        ]
        for token in bad_tokens:
            with self.subTest(token=token[:20]):
                res = self.client.get("/api/customer/session", headers=self._bearer(token))
                self.assertEqual(res.status_code, 401, res.text)
                tx_res = self.client.get("/api/customer/transactions", headers=self._bearer(token))
                self.assertEqual(tx_res.status_code, 401, tx_res.text)

    def test_unknown_kid_refreshes_jwks_and_respects_cooldown(self):
        token1 = _sign_token(self.priv1, "key-1", sub="u1", email="u1@example.com")
        self.assertEqual(self.verifier.verify_token(token1).subject, "u1")
        self.assertEqual(self.jwks_calls, 1)

        # Rotate key on JWKS endpoint and verify unknown kid triggers refresh once.
        self.jwks_payload = {"keys": [self.jwk1, self.jwk2]}
        token2 = _sign_token(self.priv2, "key-2", sub="u2", email="u2@example.com")
        self.assertEqual(self.verifier.verify_token(token2).subject, "u2")
        self.assertEqual(self.jwks_calls, 2)

        # With cooldown active, repeated unknown kid does not refetch immediately.
        cooldown_verifier = SupabaseAuthVerifier(
            supabase_url=SUPABASE_URL,
            jwks_loader=lambda: (
                setattr(self, "jwks_calls", self.jwks_calls + 1) or {"keys": [self.jwk1]}
            ),
            refresh_cooldown_seconds=60.0,
        )
        cooldown_verifier.verify_token(token1)
        calls_before = self.jwks_calls
        with self.assertRaises(SupabaseAuthError):
            cooldown_verifier.verify_token(_sign_token(self.priv2, "unknown-kid"))
        self.assertEqual(self.jwks_calls, calls_before)

    def test_name_clamping_and_fallback_and_email_verified_flag(self):
        short_token = _sign_token(
            self.priv1,
            "key-1",
            sub="short-sub",
            email="a@example.com",
            user_metadata={"name": "X", "email_verified": False},
        )
        short_identity = self.verifier.verify_token(short_token)
        self.assertEqual(short_identity.name, "회원")
        self.assertFalse(short_identity.email_verified)

        long_token = _sign_token(
            self.priv1,
            "key-1",
            sub="long-sub",
            email="long@example.com",
            user_metadata={"preferred_username": "가" * 55},
        )
        long_identity = self.verifier.verify_token(long_token)
        self.assertEqual(len(long_identity.name), 40)
        self.assertFalse(long_identity.email_verified)

        verified_token = _sign_token(
            self.priv1,
            "key-1",
            sub="verified-sub",
            email="verified@example.com",
            user_metadata={"name": "인증회원", "email_verified": True},
        )
        verified_identity = self.verifier.verify_token(verified_token)
        self.assertTrue(verified_identity.email_verified)

    def test_jwks_without_issuer_fails_closed_and_initial_failure_respects_cooldown(self):
        no_issuer = SupabaseAuthVerifier(
            jwks_url="https://example.supabase.co/auth/v1/.well-known/jwks.json",
        )
        self.assertFalse(no_issuer.enabled)

        attempts = {"count": 0}

        def failing_loader():
            attempts["count"] += 1
            raise SupabaseAuthError("network down")

        failing = SupabaseAuthVerifier(
            supabase_url=SUPABASE_URL,
            jwks_loader=failing_loader,
            refresh_cooldown_seconds=60.0,
        )
        tok = _sign_token(self.priv1, "key-1", sub="u1", email="u1@example.com")
        with self.assertRaises(SupabaseAuthError):
            failing.verify_token(tok)
        with self.assertRaises(SupabaseAuthError):
            failing.verify_token(tok)
        self.assertEqual(attempts["count"], 1)

    def test_existing_local_user_links_by_email_and_keeps_transactions(self):
        # Create local account and transaction via cookie/CSRF flow.
        local_client = TestClient(self.app)
        self.addCleanup(local_client.close)
        csrf = local_client.get("/api/customer/session").json()["csrf_token"]
        signup = local_client.post(
            "/api/customer/auth/signup",
            headers={"X-CSRF-Token": csrf},
            json={"name": "기존판매자", "email": "legacy@example.com", "password": LOCAL_PASSWORD},
        )
        self.assertEqual(signup.status_code, 201, signup.text)
        legacy_user_id = signup.json()["user"]["id"]
        csrf = signup.json()["csrf_token"]
        created = local_client.post(
            "/api/customer/transactions",
            headers={"X-CSRF-Token": csrf},
            json={"title": "중고 노트북", "description": "기존 거래", "amount": 500000},
        )
        self.assertEqual(created.status_code, 201, created.text)
        tx_id = created.json()["id"]

        # Unverified Supabase JWT (missing or false email_verified) must NOT hijack the local account.
        unverified_token = _sign_token(
            self.priv1,
            "key-1",
            sub="supa-unverified-sub",
            email="LEGACY@Example.com",
            user_metadata={"name": "미인증공격자"},
        )
        blocked = self.client.get("/api/customer/session", headers=self._bearer(unverified_token))
        self.assertEqual(blocked.status_code, 403, blocked.text)

        # Verified Supabase JWT with the same email (mixed case) links and preserves transactions.
        supa_token = _sign_token(
            self.priv1,
            "key-1",
            sub="supa-legacy-sub",
            email="LEGACY@Example.com",
            user_metadata={"name": "새이름무시", "email_verified": True},
        )
        session_res = self.client.get("/api/customer/session", headers=self._bearer(supa_token))
        self.assertEqual(session_res.status_code, 200, session_res.text)
        self.assertEqual(session_res.json()["user"]["id"], legacy_user_id)

        list_res = self.client.get("/api/customer/transactions", headers=self._bearer(supa_token))
        self.assertEqual(list_res.status_code, 200, list_res.text)
        self.assertEqual([item["id"] for item in list_res.json()["transactions"]], [tx_id])

    def test_full_transaction_lifecycle_with_bearer_jwt_and_origin_check(self):
        seller_token = _sign_token(
            self.priv1, "key-1", sub="seller-sub", email="seller@example.com", user_metadata={"name": "판매자"}
        )
        buyer_token = _sign_token(
            self.priv1, "key-1", sub="buyer-sub", email="buyer@example.com", user_metadata={"name": "구매자"}
        )

        # Disallowed Origin is still rejected with 403 even with valid Bearer JWT.
        evil = self.client.post(
            "/api/customer/transactions",
            headers={**self._bearer(seller_token), "Origin": "https://evil.invalid"},
            json={"title": "카메라", "description": "상태 양호", "amount": 200000},
        )
        self.assertEqual(evil.status_code, 403, evil.text)

        # Create transaction without X-CSRF-Token.
        created = self.client.post(
            "/api/customer/transactions",
            headers={**self._bearer(seller_token), "Origin": "http://localhost:3000"},
            json={"title": "카메라", "description": "상태 양호", "amount": 200000},
        )
        self.assertEqual(created.status_code, 201, created.text)
        tx = created.json()
        invite_token = parse_qs(urlparse(tx["invite_path"]).query)["token"][0]

        joined = self.client.post(
            f"/api/customer/invitations/{invite_token}/join",
            headers=self._bearer(buyer_token),
            json=ADDRESS,
        )
        self.assertEqual(joined.status_code, 200, joined.text)
        self.assertEqual(joined.json()["status"], "WAITING_DEPOSIT")

        deposited = self.client.post(
            f"/api/customer/transactions/{tx['id']}/test-deposit",
            headers=self._bearer(buyer_token),
            json={},
        )
        self.assertEqual(deposited.status_code, 200, deposited.text)
        self.assertEqual(deposited.json()["status"], "DEPOSIT_CONFIRMED")

        shipped = self.client.post(
            f"/api/customer/transactions/{tx['id']}/waybill",
            headers=self._bearer(seller_token),
            json={"carrier": "CJ대한통운", "waybill_no": "123456789012"},
        )
        self.assertEqual(shipped.status_code, 200, shipped.text)
        self.assertEqual(shipped.json()["status"], "WAYBILL_REGISTERED")

        confirmed = self.client.post(
            f"/api/customer/transactions/{tx['id']}/confirm",
            headers=self._bearer(buyer_token),
            json={},
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["status"], "COMPLETED")
        self.assertTrue(confirmed.json()["bank"]["payout_reference"])

        logout_res = self.client.post(
            "/api/customer/auth/logout",
            headers=self._bearer(buyer_token),
            json={},
        )
        self.assertEqual(logout_res.status_code, 200, logout_res.text)
        self.assertEqual(logout_res.json(), {"ok": True})

    def test_supabase_sentinel_password_rejected_without_crash(self):
        self.assertFalse(password_matches("anything", "!supabase"))
        self.assertFalse(password_matches("anything", ""))
        self.assertFalse(password_matches("anything", "scrypt$invalidhex$abc"))
        self.assertTrue(password_matches(LOCAL_PASSWORD, password_hash(LOCAL_PASSWORD)))

        supa_token = _sign_token(
            self.priv1, "key-1", sub="sentinel-sub", email="sentinel@example.com"
        )
        self.assertEqual(
            self.client.get("/api/customer/session", headers=self._bearer(supa_token)).status_code,
            200,
        )

        local_client = TestClient(self.app)
        self.addCleanup(local_client.close)
        csrf = local_client.get("/api/customer/session").json()["csrf_token"]
        login_res = local_client.post(
            "/api/customer/auth/login",
            headers={"X-CSRF-Token": csrf},
            json={"email": "sentinel@example.com", "password": LOCAL_PASSWORD},
        )
        self.assertEqual(login_res.status_code, 401, login_res.text)

    def test_auth_config_and_local_cookie_backward_compatibility(self):
        enabled_res = self.client.get("/api/customer/auth/config")
        self.assertEqual(enabled_res.status_code, 200)
        self.assertEqual(
            enabled_res.json(),
            {
                "supabase_enabled": True,
                "supabase_url": SUPABASE_URL,
                "supabase_anon_key": "anon-test-key",
                "oauth_providers": ["google", "github"],
            },
        )
        self.assertEqual(enabled_res.headers.get("vary"), "Cookie, Authorization")

        # Anonymous cookie session still works and sets auth_method='anonymous' then 'local'.
        anon = self.client.get("/api/customer/session")
        self.assertEqual(anon.status_code, 200)
        self.assertEqual(anon.json()["auth_method"], "anonymous")
        self.assertIsNone(anon.json()["user"])
        csrf = anon.json()["csrf_token"]

        signup = self.client.post(
            "/api/customer/auth/signup",
            headers={"X-CSRF-Token": csrf},
            json={"name": "로컬유저", "email": "local@example.com", "password": LOCAL_PASSWORD},
        )
        self.assertEqual(signup.status_code, 201, signup.text)
        local_session = self.client.get("/api/customer/session")
        self.assertEqual(local_session.status_code, 200)
        self.assertEqual(local_session.json()["auth_method"], "local")
        self.assertEqual(local_session.json()["user"]["email"], "local@example.com")

        # Disabled verifier returns disabled config and 401 on Bearer requests.
        with patch.dict(os.environ, {}, clear=False):
            for key in (
                "SUPABASE_URL",
                "SUPABASE_ANON_KEY",
                "SUPABASE_JWKS_URL",
                "SUPABASE_JWT_ISSUER",
            ):
                os.environ.pop(key, None)
            disabled_app = create_app(
                database_path=str(self.root / "disabled-qas.sqlite3"),
                customer_database_path=str(self.root / "disabled-customer.sqlite3"),
                carrier_delay_seconds=0,
            )
            with TestClient(disabled_app) as disabled_client:
                cfg = disabled_client.get("/api/customer/auth/config")
                self.assertEqual(
                    cfg.json(),
                    {
                        "supabase_enabled": False,
                        "supabase_url": None,
                        "supabase_anon_key": None,
                        "oauth_providers": [],
                    },
                )
                bearer_res = disabled_client.get(
                    "/api/customer/session",
                    headers={"Authorization": "Bearer some.token.value"},
                )
                self.assertEqual(bearer_res.status_code, 401)

    def test_migration_restore_supports_11_table_and_legacy_10_table_snapshots(self):
        token = _sign_token(
            self.priv1, "key-1", sub="snap-sub", email="snap@example.com", user_metadata={"name": "스냅샷"}
        )
        self.assertEqual(
            self.client.get("/api/customer/session", headers=self._bearer(token)).status_code,
            200,
        )
        full_snapshot = sqlite_snapshot(self.root / "customer.sqlite3")
        self.assertIn("customer_auth_identities", full_snapshot["tables"])
        self.assertEqual(len(full_snapshot["tables"]["customer_auth_identities"]["rows"]), 1)

        # 1) Restore current 11-table snapshot.
        fake_pg_11 = _FakePostgresConnection()
        self.addCleanup(fake_pg_11.close)
        report_11 = restore_snapshot(fake_pg_11, "escrow_customer", full_snapshot)
        self.assertTrue(all(item["content_matches"] for item in report_11.values()))
        self.assertEqual(report_11["customer_auth_identities"]["rows"], 1)

        # 2) Restore legacy 10-table snapshot (missing customer_auth_identities).
        legacy_snapshot = {
            "format": 1,
            "tables": {
                k: v for k, v in full_snapshot["tables"].items() if k != "customer_auth_identities"
            },
        }
        fake_pg_10 = _FakePostgresConnection()
        self.addCleanup(fake_pg_10.close)
        report_10 = restore_snapshot(fake_pg_10, "escrow_customer", legacy_snapshot)
        self.assertTrue(all(item["content_matches"] for item in report_10.values()))
        self.assertEqual(report_10["customer_auth_identities"]["rows"], 0)

        # 3) Reject unknown extra table in snapshot.
        extra_table_snapshot = {
            "format": 1,
            "tables": {**full_snapshot["tables"], "unknown_table": {"columns": ["id"], "rows": []}},
        }
        fake_pg_bad = _FakePostgresConnection()
        self.addCleanup(fake_pg_bad.close)
        with self.assertRaises(ValueError):
            restore_snapshot(fake_pg_bad, "escrow_customer", extra_table_snapshot)

        # 4) Reject column mismatch on present table.
        bad_cols_snapshot = {
            "format": 1,
            "tables": {
                **full_snapshot["tables"],
                "customer_auth_identities": {"columns": ["provider", "subject"], "rows": []},
            },
        }
        fake_pg_bad_cols = _FakePostgresConnection()
        self.addCleanup(fake_pg_bad_cols.close)
        with self.assertRaisesRegex(ValueError, "Column mismatch"):
            restore_snapshot(fake_pg_bad_cols, "escrow_customer", bad_cols_snapshot)


if __name__ == "__main__":
    unittest.main()
