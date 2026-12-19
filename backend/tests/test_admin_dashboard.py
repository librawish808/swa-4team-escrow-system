"""Unit and API tests for admin auth, system telemetry, metrics, and QAS-01/02/03 runners."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.customer import system_monitor
from app.customer.admin_auth import ADMIN_EMAIL, verify_admin_credentials
from app.main import create_app
from app.public_demo import create_public_demo_app


class AdminUnitTests(unittest.TestCase):
    def test_verify_admin_credentials_uses_defaults_and_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADMIN_USERNAME", None)
            os.environ.pop("ADMIN_PASSWORD", None)
            self.assertTrue(verify_admin_credentials("admin", "admin1234"))
            self.assertFalse(verify_admin_credentials("admin", "wrong"))
            self.assertFalse(verify_admin_credentials("other", "admin1234"))

        with patch.dict(
            os.environ,
            {"ADMIN_USERNAME": "ops-root", "ADMIN_PASSWORD": "SuperSecret!99"},
        ):
            self.assertTrue(verify_admin_credentials("ops-root", "SuperSecret!99"))
            self.assertFalse(verify_admin_credentials("admin", "admin1234"))

    def test_request_metrics_separates_api_and_transaction_ops(self):
        metrics = system_monitor.RequestMetrics(maxlen=500)
        metrics.record("/api/customer/session", "GET", 200, 1.5)
        metrics.record("/api/customer/transactions", "POST", 201, 8.0)
        metrics.record("/api/customer/invitations/abc/join", "POST", 409, 4.0)
        metrics.record("/api/customer/transactions/1", "GET", 500, 12.0)

        snap = metrics.snapshot()
        self.assertEqual(snap["api"]["count"], 4)
        self.assertEqual(snap["api"]["error_count"], 1)
        self.assertEqual(snap["api"]["error_rate_pct"], 25.0)
        self.assertEqual(snap["api"]["max_ms"], 12.0)
        self.assertEqual(snap["transactions"]["count"], 2 + 1)
        self.assertEqual(snap["transactions"]["error_count"], 1)
        self.assertEqual(snap["recent_samples"][0]["path"], "/api/customer/transactions/1")
        self.assertEqual(snap["recent_samples"][-1]["path"], "/api/customer/session")

    def test_collect_system_telemetry_and_nvidia_smi_parsing(self):
        sample_smi = "0, NVIDIA RTX PRO 6000, 32607, 17, 0, 29\n"
        orig_run_cmd = system_monitor._run_cmd

        def selective_cmd(args, timeout=2.0):
            if args and args[0] == "nvidia-smi":
                return sample_smi.strip()
            return orig_run_cmd(args, timeout=timeout)

        with patch.object(system_monitor, "_run_cmd", side_effect=selective_cmd):
            telemetry = system_monitor.collect_system_telemetry()

        self.assertIn("hostname", telemetry["host"])
        self.assertGreaterEqual(telemetry["cpu"]["logical_cores"], 1)
        self.assertGreater(telemetry["memory"]["total_bytes"], 0)
        self.assertGreater(telemetry["disk"]["total_bytes"], 0)
        self.assertTrue(telemetry["gpu"]["available"])
        self.assertEqual(len(telemetry["gpu"]["gpus"]), 1)
        self.assertEqual(telemetry["gpu"]["gpus"][0]["name"], "NVIDIA RTX PRO 6000")
        self.assertEqual(telemetry["gpu"]["gpus"][0]["temperature_c"], 29.0)


class AdminApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.app = create_app(
            database_path=str(self.root / "qas.sqlite3"),
            customer_database_path=str(self.root / "customer.sqlite3"),
            carrier_delay_seconds=0,
        )
        self.client_cm = TestClient(self.app)
        self.admin = self.client_cm.__enter__()

    def tearDown(self):
        self.client_cm.__exit__(None, None, None)
        self.directory.cleanup()

    def _csrf(self, client: TestClient) -> str:
        res = client.get("/api/customer/session")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["csrf_token"]

    def _post(self, client: TestClient, path: str, body: dict | None = None):
        token = self._csrf(client)
        return client.post(
            f"/api/customer{path}",
            json={} if body is None else body,
            headers={"X-CSRF-Token": token},
        )

    def _signup_customer(self, name: str, email: str) -> TestClient:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        res = self._post(
            client,
            "/auth/signup",
            {"name": name, "email": email, "password": "Customer-pass-2026!"},
        )
        self.assertEqual(res.status_code, 201, res.text)
        self.assertFalse(res.json()["user"]["is_admin"])
        return client

    def test_admin_login_auth_boundaries_and_session(self):
        guest = TestClient(self.app)
        self.addCleanup(guest.close)

        # Unauthenticated requests fail with 401
        self.assertEqual(guest.get("/api/customer/admin/overview").status_code, 401)
        self.assertEqual(self._post(guest, "/admin/qas/1").status_code, 401)

        # Wrong credentials fail with 401
        bad_login = self._post(
            self.admin,
            "/auth/admin-login",
            {"username": "admin", "password": "wrong-password"},
        )
        self.assertEqual(bad_login.status_code, 401)

        # Normal customer signup with reserved admin email is rejected (422 by EmailStr or 409 in handler)
        reserved = self._post(
            guest,
            "/auth/signup",
            {"name": "사칭", "email": ADMIN_EMAIL, "password": "Customer-pass-2026!"},
        )
        self.assertIn(reserved.status_code, (409, 422))

        # Normal customer cannot access admin routes (403)
        customer = self._signup_customer("일반회원", "user@example.com")
        self.assertEqual(customer.get("/api/customer/admin/overview").status_code, 403)
        self.assertEqual(self._post(customer, "/admin/qas/1").status_code, 403)
        self.assertEqual(self._post(customer, "/admin/qas/2").status_code, 403)
        self.assertEqual(self._post(customer, "/admin/qas/3").status_code, 403)

        # Valid admin login succeeds with HttpOnly cookie and is_admin=True
        ok_login = self._post(
            self.admin,
            "/auth/admin-login",
            {"username": "admin", "password": "admin1234"},
        )
        self.assertEqual(ok_login.status_code, 200, ok_login.text)
        payload = ok_login.json()
        self.assertTrue(payload["user"]["is_admin"])
        self.assertEqual(payload["auth_method"], "admin")
        self.assertIn("httponly", ok_login.headers.get("set-cookie", "").lower())

        session_res = self.admin.get("/api/customer/session")
        self.assertEqual(session_res.status_code, 200)
        self.assertTrue(session_res.json()["user"]["is_admin"])

    def test_admin_overview_telemetry_business_kpis_and_metrics(self):
        seller = self._signup_customer("판매자", "seller@example.com")
        buyer = self._signup_customer("구매자", "buyer@example.com")

        tx_res = self._post(
            seller,
            "/transactions",
            {"title": "카메라 바디", "description": "상태 양호", "amount": 350000},
        )
        self.assertEqual(tx_res.status_code, 201, tx_res.text)
        tx = tx_res.json()

        from urllib.parse import parse_qs, urlparse

        invite_token = parse_qs(urlparse(tx["invite_path"]).query)["token"][0]
        join_res = self._post(
            buyer,
            f"/invitations/{invite_token}/join",
            {
                "recipient_name": "구매자",
                "recipient_phone": "01012345678",
                "postal_code": "12345",
                "address": "서울시 강남구 테헤란로 1",
                "address_detail": "101호",
            },
        )
        self.assertEqual(join_res.status_code, 200, join_res.text)
        self.assertEqual(
            self._post(buyer, f"/transactions/{tx['id']}/test-deposit").status_code, 200
        )
        self.assertEqual(
            self._post(
                seller,
                f"/transactions/{tx['id']}/waybill",
                {"carrier": "CJ대한통운", "waybill_no": "123456789012"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self._post(buyer, f"/transactions/{tx['id']}/confirm").status_code, 200
        )

        # Create a second active transaction
        tx2_res = self._post(
            seller,
            "/transactions",
            {"title": "렌즈", "description": "단렌즈", "amount": 150000},
        )
        self.assertEqual(tx2_res.status_code, 201)

        login_res = self._post(
            self.admin,
            "/auth/admin-login",
            {"username": "admin", "password": "admin1234"},
        )
        self.assertEqual(login_res.status_code, 200)

        overview_res = self.admin.get("/api/customer/admin/overview")
        self.assertEqual(overview_res.status_code, 200, overview_res.text)
        data = overview_res.json()

        self.assertIn("collected_at", data)
        sys_info = data["system"]
        for section in ("host", "cpu", "memory", "gpu", "disk", "database_engine"):
            self.assertIn(section, sys_info)
        self.assertEqual(sys_info["database_engine"], "sqlite")
        self.assertGreater(sys_info["memory"]["total_bytes"], 0)
        self.assertGreater(sys_info["disk"]["total_bytes"], 0)

        biz = data["business"]
        # Admin user is excluded from customer total_users
        self.assertEqual(biz["total_users"], 2)
        self.assertGreaterEqual(biz["active_sessions"], 3)
        self.assertEqual(biz["total_transactions"], 2)
        self.assertEqual(biz["completed_transactions"], 1)
        self.assertEqual(biz["active_transactions"], 1)
        self.assertEqual(biz["cancelled_transactions"], 0)
        self.assertEqual(biz["total_volume_krw"], 500000)
        self.assertEqual(biz["completed_volume_krw"], 350000)
        self.assertEqual(biz["status_counts"]["COMPLETED"], 1)
        self.assertEqual(biz["status_counts"]["WAITING_BUYER"], 1)
        self.assertEqual(len(biz["recent_transactions"]), 2)
        self.assertEqual(biz["recent_transactions"][0]["title"], "렌즈")

        perf = data["performance"]
        self.assertGreater(perf["api"]["count"], 0)
        self.assertGreater(perf["transactions"]["count"], 0)
        self.assertTrue(len(perf["recent_samples"]) > 0)
        # /api/customer/admin/overview polling itself must not be recorded in metrics
        self.assertTrue(
            all(
                sample["path"] != "/api/customer/admin/overview"
                for sample in perf["recent_samples"]
            )
        )

    def test_admin_qas_runners_execute_and_pass(self):
        self.assertEqual(
            self._post(
                self.admin,
                "/auth/admin-login",
                {"username": "admin", "password": "admin1234"},
            ).status_code,
            200,
        )

        qas1 = self._post(self.admin, "/admin/qas/1", {"mode": "standard"})
        self.assertEqual(qas1.status_code, 200, qas1.text)
        qas1_json = qas1.json()
        self.assertEqual(qas1_json["qas"], "QAS-01")
        self.assertEqual(qas1_json["mode"], "standard")
        self.assertTrue(qas1_json["passed"], qas1_json)
        self.assertEqual(qas1_json["result"]["runs"], 100)

        qas2 = self._post(self.admin, "/admin/qas/2", {"runs": 10})
        self.assertEqual(qas2.status_code, 200, qas2.text)
        qas2_json = qas2.json()
        self.assertEqual(qas2_json["qas"], "QAS-02")
        self.assertTrue(qas2_json["passed"], qas2_json)
        self.assertEqual(qas2_json["result"]["runs"], 10)
        self.assertEqual(qas2_json["result"]["single_winner_count"], 10)
        self.assertEqual(qas2_json["result"]["dual_execution_count"], 0)

        qas3 = self._post(self.admin, "/admin/qas/3", {})
        self.assertEqual(qas3.status_code, 200, qas3.text)
        qas3_json = qas3.json()
        self.assertEqual(qas3_json["qas"], "QAS-03")
        self.assertTrue(qas3_json["passed"], qas3_json)
        self.assertEqual(qas3_json["result"]["duplicate_payouts"], 0)

    def test_public_demo_app_exposes_admin_routes_and_keeps_qas_private(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            demo_app = create_public_demo_app(
                database_path=str(root / "qas.sqlite3"),
                customer_database_path=str(root / "customers.sqlite3"),
                carrier_delay_seconds=0,
            )
            with TestClient(demo_app) as client:
                # Technical QAS routes remain 404 in public demo mode
                self.assertEqual(client.post("/api/demo/qas-01").status_code, 404)

                csrf = client.get("/api/customer/session").json()["csrf_token"]
                login_res = client.post(
                    "/api/customer/auth/admin-login",
                    json={"username": "admin", "password": "admin1234"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(login_res.status_code, 200, login_res.text)
                self.assertTrue(login_res.json()["user"]["is_admin"])

                overview = client.get("/api/customer/admin/overview")
                self.assertEqual(overview.status_code, 200, overview.text)

                new_csrf = client.get("/api/customer/session").json()["csrf_token"]
                qas2 = client.post(
                    "/api/customer/admin/qas/2",
                    json={"runs": 5},
                    headers={"X-CSRF-Token": new_csrf},
                )
                self.assertEqual(qas2.status_code, 200, qas2.text)
                self.assertTrue(qas2.json()["passed"])

    def test_supabase_bearer_cannot_impersonate_admin_email(self):
        from app.customer.supabase_auth import SupabaseAuthVerifier, SupabaseIdentity

        class StubVerifier(SupabaseAuthVerifier):
            def __init__(self):
                super().__init__(supabase_url="https://example.supabase.co")

            def verify_token(self, token: str) -> SupabaseIdentity:
                return SupabaseIdentity(
                    subject="attacker-sub",
                    email="admin@escrow.local",
                    name="공격자",
                    email_verified=True,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_app(
                database_path=str(root / "qas.sqlite3"),
                customer_database_path=str(root / "customers.sqlite3"),
                carrier_delay_seconds=0,
                supabase_verifier=StubVerifier(),
            )
            with TestClient(app) as client:
                res = client.get(
                    "/api/customer/session",
                    headers={"Authorization": "Bearer fake-token"},
                )
                self.assertEqual(res.status_code, 403, res.text)
                admin_res = client.get(
                    "/api/customer/admin/overview",
                    headers={"Authorization": "Bearer fake-token"},
                )
                self.assertEqual(admin_res.status_code, 403, admin_res.text)

    def test_nvidia_smi_non_numeric_temperature_returns_none(self):
        from unittest.mock import patch
        from app.customer import system_monitor

        with patch.object(
            system_monitor,
            "_run_cmd",
            return_value="0, NVIDIA GeForce RTX 5090, 32607, 17, 0, [N/A]\n",
        ):
            gpu = system_monitor._collect_gpu()
        self.assertTrue(gpu["available"])
        self.assertIsNone(gpu["gpus"][0]["temperature_c"])


if __name__ == "__main__":
    unittest.main()
