"""The public entrypoint exposes authenticated customer flows, never QAS tools."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.public_demo import create_public_demo_app
from fastapi.testclient import TestClient


class PublicDemoTests(unittest.TestCase):
    def test_qas_docs_and_similar_prefixes_are_unreachable(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_public_demo_app(
                database_path=str(Path(directory) / "qas.sqlite3"),
                customer_database_path=str(Path(directory) / "customers.sqlite3"),
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/healthz").json()["real_payments"], False)
                for path in [
                    "/docs",
                    "/openapi.json",
                    "/api/transactions",
                    "/api/demo/transactions",
                    "/api/demo/qas-01",
                    "/api/demo/qas-01/stress",
                    "/transactions/1/cancel",
                    "/api/customer-evil/session",
                    "/api/customer/../demo/qas-01",
                ]:
                    for method in ["get", "post"]:
                        with self.subTest(path=path, method=method):
                            self.assertEqual(
                                getattr(client, method)(path).status_code, 404
                            )
                with app.state.service.repository.connection() as db:
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0
                    )

    def test_https_signup_csrf_and_private_data_boundaries_survive(self):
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
            app = create_public_demo_app(
                database_path=str(Path(directory) / "qas.sqlite3"),
                customer_database_path=str(Path(directory) / "customers.sqlite3"),
            )
            with TestClient(app, base_url=origin) as client:
                session = client.get("/api/customer/session")
                self.assertIn("Secure", session.headers["set-cookie"])
                self.assertIn("HttpOnly", session.headers["set-cookie"])
                token = session.json()["csrf_token"]
                payload = {
                    "name": "데모 판매자",
                    "email": "demo@example.com",
                    "password": "Demo-test-only-2026!",
                }
                self.assertEqual(
                    client.post("/api/customer/auth/signup", json=payload).status_code,
                    403,
                )
                self.assertEqual(
                    client.post(
                        "/api/customer/auth/signup",
                        json=payload,
                        headers={
                            "Origin": "https://evil.example.com",
                            "X-CSRF-Token": token,
                        },
                    ).status_code,
                    403,
                )
                response = client.post(
                    "/api/customer/auth/signup",
                    json=payload,
                    headers={"Origin": origin, "X-CSRF-Token": token},
                )
                self.assertEqual(response.status_code, 201)
                self.assertEqual(
                    client.get("/api/customer/session").json()["user"]["email"],
                    "demo@example.com",
                )
                with TestClient(app, base_url=origin) as guest:
                    self.assertEqual(
                        guest.get("/api/customer/transactions").status_code, 401
                    )
