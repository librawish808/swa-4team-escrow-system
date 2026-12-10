"""Unit and API tests for isolated admin-only E2E network QAS-01/02/03 endpoints."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.customer import admin_e2e
from app.main import create_app
from app.public_demo import create_public_demo_app


class AdminE2EApiTests(unittest.TestCase):
    def setUp(self):
        admin_e2e._manager.clear_all()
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
        admin_e2e._manager.clear_all()
        self.client_cm.__exit__(None, None, None)
        self.directory.cleanup()

    def _csrf(self, client: TestClient) -> str:
        res = client.get("/api/customer/session")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["csrf_token"]

    def _post(
        self,
        client: TestClient,
        path: str,
        body: dict | None = None,
        *,
        csrf_token: str | None = None,
        origin: str | None = None,
    ):
        token = csrf_token if csrf_token is not None else self._csrf(client)
        headers = {"X-CSRF-Token": token}
        if origin is not None:
            headers["Origin"] = origin
        return client.post(
            f"/api/customer{path}",
            json={} if body is None else body,
            headers=headers,
        )

    def _login_admin(self, client: TestClient | None = None) -> str:
        target = client or self.admin
        res = self._post(
            target,
            "/auth/admin-login",
            {"username": "admin", "password": "admin1234"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(res.json()["user"]["is_admin"])
        return self._csrf(target)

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

    def test_auth_and_csrf_boundaries_for_all_e2e_endpoints(self):
        guest = TestClient(self.app)
        self.addCleanup(guest.close)
        customer = self._signup_customer("일반사용자", "e2e-user@example.com")

        routes_and_bodies = [
            ("/admin/e2e/qas1/init", {"runs": 5}),
            ("/admin/e2e/qas1/missing/waybill", {"transaction_id": "tx-1", "request_id": "req-1"}),
            ("/admin/e2e/qas1/missing/finalize", {}),
            ("/admin/e2e/qas2/init", {"runs": 5}),
            ("/admin/e2e/qas2/missing/waybill", {"transaction_id": "tx-1", "waybill_no": "WB-1"}),
            ("/admin/e2e/qas2/missing/cancel", {"transaction_id": "tx-1"}),
            ("/admin/e2e/qas2/missing/finalize", {}),
            ("/admin/e2e/qas3/init", {"runs": 5}),
            ("/admin/e2e/qas3/missing/confirm", {"transaction_id": "tx-1", "fault": "RESPONSE_LOST"}),
            ("/admin/e2e/qas3/missing/finalize", {}),
        ]

        for path, body in routes_and_bodies:
            with self.subTest(role="guest", path=path):
                self.assertEqual(self._post(guest, path, body).status_code, 401)
            with self.subTest(role="customer", path=path):
                self.assertEqual(self._post(customer, path, body).status_code, 403)

        csrf_token = self._login_admin()

        # Missing CSRF token fails with 403
        no_csrf = self.admin.post("/api/customer/admin/e2e/qas1/init", json={"runs": 5})
        self.assertEqual(no_csrf.status_code, 403)

        # Disallowed Origin fails with 403
        bad_origin = self._post(
            self.admin,
            "/admin/e2e/qas1/init",
            {"runs": 5},
            csrf_token=csrf_token,
            origin="https://evil.example.com",
        )
        self.assertEqual(bad_origin.status_code, 403)

        # Unknown session returns 404 with expected Korean detail
        missing = self._post(
            self.admin,
            "/admin/e2e/qas1/does-not-exist/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["detail"], admin_e2e.SESSION_NOT_FOUND_DETAIL)

    def test_expanded_run_sizes_and_upper_bounds(self):
        csrf_token = self._login_admin()
        for qas, runs, items_key in (
            ("qas1", 1000, "transaction_ids"),
            ("qas2", 100, "cases"),
            ("qas3", 100, "transaction_ids"),
        ):
            with self.subTest(qas=qas):
                path = f"/admin/e2e/{qas}/init"
                rejected = self._post(
                    self.admin, path, {"runs": runs + 1}, csrf_token=csrf_token
                )
                self.assertEqual(rejected.status_code, 422, rejected.text)
                initialized = self._post(
                    self.admin, path, {"runs": runs}, csrf_token=csrf_token
                )
                self.assertEqual(initialized.status_code, 200, initialized.text)
                payload = initialized.json()
                self.assertEqual(payload["runs"], runs)
                self.assertEqual(len(payload[items_key]), runs)
                admin_e2e._manager.clear_all()

    def test_qas1_e2e_full_flow_and_cleanup(self):
        csrf_token = self._login_admin()
        runs = 30

        init_res = self._post(
            self.admin,
            "/admin/e2e/qas1/init",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(init_res.status_code, 200, init_res.text)
        init_data = init_res.json()
        session_id = init_data["session_id"]
        tx_ids = init_data["transaction_ids"]
        self.assertEqual(init_data["runs"], runs)
        self.assertEqual(len(tx_ids), runs)

        # Grab session temp_dir before finalize to verify cleanup afterward
        session_obj = admin_e2e._manager._sessions[session_id]
        temp_path = Path(session_obj.temp_dir.name)
        self.assertTrue(temp_path.exists())

        def submit_waybill(idx_and_tx: tuple[int, str]):
            idx, tx_id = idx_and_tx
            return self._post(
                self.admin,
                f"/admin/e2e/qas1/{session_id}/waybill",
                {"transaction_id": tx_id, "request_id": f"e2e-req-{idx}"},
                csrf_token=csrf_token,
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(submit_waybill, enumerate(tx_ids)))

        for res in responses:
            self.assertEqual(res.status_code, 200, res.text)
            payload = res.json()
            self.assertTrue(payload["accepted"])
            self.assertGreaterEqual(payload["server_ms"], 0.0)

        finalize_res = self._post(
            self.admin,
            f"/admin/e2e/qas1/{session_id}/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(finalize_res.status_code, 200, finalize_res.text)
        fin = finalize_res.json()
        self.assertEqual(fin["qas"], "QAS-01")
        self.assertEqual(fin["runs"], runs)
        self.assertEqual(fin["hold_decisions"], runs)
        self.assertEqual(fin["payout_instructions"], 0)
        self.assertEqual(fin["payout_transfers"], 0)
        self.assertTrue(fin["invariants_passed"], fin["invariant_violations"])
        self.assertEqual(fin["invariant_violations"], [])
        self.assertTrue(fin["passed"], fin)
        for metric_key in ("max_decision_ms", "p50_ms", "p95_ms", "p99_ms"):
            self.assertIn(metric_key, fin)
            self.assertGreaterEqual(fin[metric_key], 0.0)

        # Temp directory cleaned up and second finalize returns 404
        self.assertFalse(temp_path.exists())
        second = self._post(
            self.admin,
            f"/admin/e2e/qas1/{session_id}/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(second.status_code, 404)

        # Production customer DB remains untouched
        with self.app.state.customer_store.atomic():
            count = self.app.state.customer_store.db.execute(
                "SELECT COUNT(*) FROM transactions"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_qas2_e2e_concurrent_waybill_vs_cancel_single_winner(self):
        csrf_token = self._login_admin()
        runs = 12

        init_res = self._post(
            self.admin,
            "/admin/e2e/qas2/init",
            {"runs": runs},
            csrf_token=csrf_token,
        )
        self.assertEqual(init_res.status_code, 200, init_res.text)
        init_data = init_res.json()
        session_id = init_data["session_id"]
        cases = init_data["cases"]
        self.assertEqual(init_data["runs"], runs)
        self.assertEqual(len(cases), runs)

        session_obj = admin_e2e._manager._sessions[session_id]
        temp_path = Path(session_obj.temp_dir.name)

        with ThreadPoolExecutor(max_workers=2) as pool:
            for case in cases:
                tx_id = case["transaction_id"]
                wb = case["waybill_no"]
                barrier = threading.Barrier(2)

                def call_waybill(tid=tx_id, waybill_no=wb, b=barrier):
                    b.wait(timeout=10)
                    return self._post(
                        self.admin,
                        f"/admin/e2e/qas2/{session_id}/waybill",
                        {"transaction_id": tid, "waybill_no": waybill_no},
                        csrf_token=csrf_token,
                    )

                def call_cancel(tid=tx_id, b=barrier):
                    b.wait(timeout=10)
                    return self._post(
                        self.admin,
                        f"/admin/e2e/qas2/{session_id}/cancel",
                        {"transaction_id": tid},
                        csrf_token=csrf_token,
                    )

                fw = pool.submit(call_waybill)
                fc = pool.submit(call_cancel)
                rw = fw.result(timeout=15)
                rc = fc.result(timeout=15)

                self.assertEqual(rw.status_code, 200, rw.text)
                self.assertEqual(rc.status_code, 200, rc.text)
                jw = rw.json()
                jc = rc.json()
                self.assertEqual(jw["action"], "waybill")
                self.assertEqual(jc["action"], "cancel")
                # Exactly one winner per concurrent race
                self.assertNotEqual(jw["won"], jc["won"])
                self.assertGreaterEqual(jw["server_ms"], 0.0)
                self.assertGreaterEqual(jc["server_ms"], 0.0)

        finalize_res = self._post(
            self.admin,
            f"/admin/e2e/qas2/{session_id}/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(finalize_res.status_code, 200, finalize_res.text)
        fin = finalize_res.json()
        self.assertEqual(fin["qas"], "QAS-02")
        self.assertEqual(fin["runs"], runs)
        self.assertEqual(fin["single_winner_count"], runs)
        self.assertEqual(fin["dual_execution_count"], 0)
        self.assertEqual(fin["waybill_wins"] + fin["cancel_wins"], runs)
        self.assertTrue(fin["passed"], fin)

        self.assertFalse(temp_path.exists())
        self.assertEqual(
            self._post(
                self.admin,
                f"/admin/e2e/qas2/{session_id}/finalize",
                {},
                csrf_token=csrf_token,
            ).status_code,
            404,
        )

    def test_qas3_e2e_fault_injection_and_recovery(self):
        csrf_token = self._login_admin()
        runs = 10

        init_res = self._post(
            self.admin,
            "/admin/e2e/qas3/init",
            {"runs": runs},
            csrf_token=csrf_token,
        )
        self.assertEqual(init_res.status_code, 200, init_res.text)
        init_data = init_res.json()
        session_id = init_data["session_id"]
        tx_ids = init_data["transaction_ids"]
        self.assertEqual(init_data["runs"], runs)
        self.assertEqual(len(tx_ids), runs)

        session_obj = admin_e2e._manager._sessions[session_id]
        temp_path = Path(session_obj.temp_dir.name)

        for idx, tx_id in enumerate(tx_ids):
            fault = "RESPONSE_LOST" if idx % 2 == 0 else "DOWN"
            res = self._post(
                self.admin,
                f"/admin/e2e/qas3/{session_id}/confirm",
                {"transaction_id": tx_id, "fault": fault},
                csrf_token=csrf_token,
            )
            self.assertEqual(res.status_code, 200, res.text)
            data = res.json()
            self.assertEqual(data["transaction_id"], tx_id)
            self.assertEqual(data["fault"], fault)
            self.assertEqual(data["status"], "PAYOUT_PROCESSING")
            self.assertGreaterEqual(data["server_ms"], 0.0)

        finalize_res = self._post(
            self.admin,
            f"/admin/e2e/qas3/{session_id}/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(finalize_res.status_code, 200, finalize_res.text)
        fin = finalize_res.json()
        self.assertEqual(fin["qas"], "QAS-03")
        self.assertEqual(fin["runs"], runs)
        self.assertEqual(fin["completed_count"], runs)
        self.assertEqual(fin["duplicate_payouts"], 0)
        self.assertTrue(fin["passed"], fin)

        self.assertFalse(temp_path.exists())
        self.assertEqual(
            self._post(
                self.admin,
                f"/admin/e2e/qas3/{session_id}/finalize",
                {},
                csrf_token=csrf_token,
            ).status_code,
            404,
        )

    def test_max_sessions_limit_and_ttl_eviction(self):
        csrf_token = self._login_admin()
        session_ids: list[str] = []
        temp_paths: list[Path] = []

        for _ in range(admin_e2e.MAX_SESSIONS):
            res = self._post(
                self.admin,
                "/admin/e2e/qas1/init",
                {"runs": 5},
                csrf_token=csrf_token,
            )
            self.assertEqual(res.status_code, 200, res.text)
            sid = res.json()["session_id"]
            session_ids.append(sid)
            temp_paths.append(Path(admin_e2e._manager._sessions[sid].temp_dir.name))

        # 9th active session is rejected with 429
        overflow = self._post(
            self.admin,
            "/admin/e2e/qas2/init",
            {"runs": 5},
            csrf_token=csrf_token,
        )
        self.assertEqual(overflow.status_code, 429)

        # Backdate oldest session past TTL_SECONDS -> automatic eviction frees a slot
        oldest_sid = session_ids[0]
        oldest_path = temp_paths[0]
        admin_e2e._manager._sessions[oldest_sid].created_at -= (
            admin_e2e.TTL_SECONDS + 10.0
        )

        # Lookup on expired session returns 404 and cleans up temp dir
        expired_lookup = self._post(
            self.admin,
            f"/admin/e2e/qas1/{oldest_sid}/finalize",
            {},
            csrf_token=csrf_token,
        )
        self.assertEqual(expired_lookup.status_code, 404)
        self.assertFalse(oldest_path.exists())

        # Now init succeeds again
        recovered_slot = self._post(
            self.admin,
            "/admin/e2e/qas2/init",
            {"runs": 5},
            csrf_token=csrf_token,
        )
        self.assertEqual(recovered_slot.status_code, 200, recovered_slot.text)

    def test_public_demo_app_supports_e2e_routes(self):
        origin = "https://demo.example.com"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {
                    "CUSTOMER_COOKIE_SECURE": "true",
                    "CUSTOMER_ALLOWED_ORIGINS": origin,
                },
            ),
        ):
            root = Path(directory)
            demo_app = create_public_demo_app(
                database_path=str(root / "qas.sqlite3"),
                customer_database_path=str(root / "customers.sqlite3"),
                carrier_delay_seconds=0,
            )
            with TestClient(demo_app, base_url=origin) as client:
                csrf = client.get("/api/customer/session").json()["csrf_token"]
                login = client.post(
                    "/api/customer/auth/admin-login",
                    json={"username": "admin", "password": "admin1234"},
                    headers={"Origin": origin, "X-CSRF-Token": csrf},
                )
                self.assertEqual(login.status_code, 200, login.text)
                csrf = client.get("/api/customer/session").json()["csrf_token"]

                init_res = client.post(
                    "/api/customer/admin/e2e/qas2/init",
                    json={"runs": 5},
                    headers={"Origin": origin, "X-CSRF-Token": csrf},
                )
                self.assertEqual(init_res.status_code, 200, init_res.text)
                sid = init_res.json()["session_id"]
                for case in init_res.json()["cases"]:
                    wb_res = client.post(
                        f"/api/customer/admin/e2e/qas2/{sid}/waybill",
                        json={
                            "transaction_id": case["transaction_id"],
                            "waybill_no": case["waybill_no"],
                        },
                        headers={"Origin": origin, "X-CSRF-Token": csrf},
                    )
                    self.assertEqual(wb_res.status_code, 200, wb_res.text)
                    self.assertTrue(wb_res.json()["won"])

                fin_res = client.post(
                    f"/api/customer/admin/e2e/qas2/{sid}/finalize",
                    json={},
                    headers={"Origin": origin, "X-CSRF-Token": csrf},
                )
                self.assertEqual(fin_res.status_code, 200, fin_res.text)
                self.assertTrue(fin_res.json()["passed"])
                self.assertEqual(fin_res.json()["waybill_wins"], 5)


if __name__ == "__main__":
    unittest.main()
