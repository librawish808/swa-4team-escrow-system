import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from unittest.mock import patch

from app.domain import DomainError
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient


class WaybillSchedulingTests(unittest.TestCase):
    def test_burst_waits_without_occupying_multiple_writer_threads_or_health(self):
        with TemporaryDirectory() as directory:
            app = create_app(database_path=str(Path(directory) / "api.sqlite3"))
            with TestClient(app) as client, ThreadPoolExecutor(max_workers=8) as pool:
                ids = [
                    client.post("/api/demo/transactions", json={}).json()["id"]
                    for _ in range(8)
                ]
                original = app.state.service.register_return_waybill_and_get_status
                entered, release, guard = Event(), Event(), Lock()
                active = peak = 0

                def held_writer(*args):
                    nonlocal active, peak
                    with guard:
                        active += 1
                        peak = max(peak, active)
                    entered.set()
                    try:
                        if not release.wait(timeout=3):
                            raise RuntimeError("test writer was not released")
                        return original(*args)
                    finally:
                        with guard:
                            active -= 1

                def submit(tid):
                    return client.post(
                        f"/api/transactions/{tid}/return-waybills",
                        json={
                            "actor_id": "buyer-demo",
                            "request_id": "one",
                            "waybill_no": "VALID-001",
                        },
                    )

                with patch.object(
                    app.state.service,
                    "register_return_waybill_and_get_status",
                    held_writer,
                ):
                    futures = [pool.submit(submit, tid) for tid in ids]
                    try:
                        self.assertTrue(entered.wait(timeout=1))
                        time.sleep(0.05)
                        self.assertEqual(client.get("/").status_code, 200)
                    finally:
                        release.set()
                    responses = [f.result(timeout=3) for f in futures]
                self.assertEqual([r.status_code for r in responses], [202] * 8)
                self.assertEqual(
                    len({r.json()["receipts"][0]["id"] for r in responses}), 8
                )
                self.assertEqual(
                    peak,
                    1,
                    "queued writes should not consume multiple executor threads",
                )

    def test_response_keeps_json_types_and_all_service_fields(self):
        with (
            TemporaryDirectory() as directory,
            TestClient(
                create_app(database_path=str(Path(directory) / "api.sqlite3"))
            ) as client,
        ):
            payload = {
                "id": "x",
                "amount": 100000,
                "payment_held": True,
                "return_label": "운송장 확인 중",
                "receipts": [{"attempts": 1, "lease": None}],
                "operations": [],
                "future_field": {"x": 0.5},
            }
            app = client.app
            assert isinstance(app, FastAPI)
            with patch.object(
                app.state.service,
                "register_return_waybill_and_get_status",
                return_value=payload,
            ):
                response = client.post(
                    "/api/transactions/x/return-waybills",
                    json={
                        "actor_id": "buyer-demo",
                        "request_id": "one",
                        "waybill_no": "VALID-001",
                    },
                )
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.headers["content-type"], "application/json")
            self.assertEqual(response.json(), payload)

    def test_failed_writer_does_not_block_next_request(self):
        with TemporaryDirectory() as directory:
            app = create_app(database_path=str(Path(directory) / "api.sqlite3"))
            with TestClient(app) as client:
                transaction = client.post("/api/demo/transactions", json={}).json()[
                    "id"
                ]
                body = {
                    "actor_id": "buyer-demo",
                    "request_id": "one",
                    "waybill_no": "VALID-001",
                }
                endpoint = f"/api/transactions/{transaction}/return-waybills"
                with patch.object(
                    app.state.service,
                    "register_return_waybill_and_get_status",
                    side_effect=DomainError("conflict", 409),
                ):
                    self.assertEqual(client.post(endpoint, json=body).status_code, 409)
                self.assertEqual(client.post(endpoint, json=body).status_code, 202)


if __name__ == "__main__":
    unittest.main()
