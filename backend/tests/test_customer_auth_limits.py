"""The local frontend proxy must not share an account-sized login budget."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app


class CustomerAuthLimitTests(unittest.TestCase):
    def test_distinct_accounts_share_a_generous_proxy_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(database_path=str(Path(directory) / "qas.db"),
                             customer_database_path=str(Path(directory) / "customers.db"),
                             carrier_delay_seconds=0)
            with patch.dict("os.environ", {"CUSTOMER_AUTH_IP_LIMIT": "200"}):
                with TestClient(app) as client:
                    csrf = client.get("/api/customer/session").json()["csrf_token"]
                    for index in range(11):
                        response = client.post("/api/customer/auth/login",
                                               headers={"X-CSRF-Token": csrf},
                                               json={"email": f"person{index}@example.com", "password": "wrong-password"})
                        self.assertEqual(response.status_code, 401, response.text)
                    for index in range(11):
                        response = client.post("/api/customer/auth/login",
                                               headers={"X-CSRF-Token": csrf},
                                               json={"email": "same-person@example.com", "password": "wrong-password"})
                        self.assertEqual(response.status_code, 429 if index == 10 else 401, response.text)


if __name__ == "__main__":
    unittest.main()
