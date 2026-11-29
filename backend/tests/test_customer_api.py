"""Customer stories across HTTP, identity, durable state and sandbox transfers."""
import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


ADDRESS = {
    "recipient_name": "테스트 구매자",
    "recipient_phone": "01012345678",
    "postal_code": "12345",
    "address": "테스트시 테스트로 10",
    "address_detail": "101호",
}
PASSWORD = "Reliable-pass-2026!"


class CustomerApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.app = self.make_app()
        self.owner = TestClient(self.app)
        self.owner.__enter__()
        self.clients = [self.owner]
        self.seller = self.account("seller")
        self.buyer = self.account("buyer")
        self.stranger = self.account("stranger")

    def tearDown(self):
        for client in self.clients[1:]:
            client.close()
        self.owner.__exit__(None, None, None)
        self.directory.cleanup()

    def make_app(self):
        return create_app(
            database_path=str(self.root / "qas.sqlite3"),
            customer_database_path=str(self.root / "customer.sqlite3"),
            carrier_delay_seconds=0,
        )

    def account(self, name):
        client = TestClient(self.app)
        self.clients.append(client)
        response = self.post(client, "/auth/signup", {
            "name": name, "email": f"{name}@example.com", "password": PASSWORD,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["user"]["name"], name)
        return client

    def post(self, client, route, body=None, **kwargs):
        session = client.get("/api/customer/session")
        self.assertEqual(session.status_code, 200, session.text)
        headers = {"X-CSRF-Token": session.json()["csrf_token"], **kwargs.pop("headers", {})}
        return client.post(f"/api/customer{route}", json=body or {}, headers=headers, **kwargs)

    def create(self):
        response = self.post(self.seller, "/transactions", {
            "title": "무선 헤드폰", "description": "사용 상태와 가격을 합의한 상품", "amount": 125000,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def join(self, tx):
        from urllib.parse import parse_qs, urlparse
        token = parse_qs(urlparse(tx["invite_path"]).query)["token"][0]
        response = self.post(self.buyer, f"/invitations/{token}/join", ADDRESS)
        self.assertEqual(response.status_code, 200, response.text)
        return token, response.json()

    def fund(self, tx):
        response = self.post(self.buyer, f'/transactions/{tx["id"]}/test-deposit')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "DEPOSIT_CONFIRMED")
        return response.json()

    def ship(self, tx):
        response = self.post(self.seller, f'/transactions/{tx["id"]}/waybill', {
            "carrier": "CJ대한통운", "waybill_no": "123456789012",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "WAYBILL_REGISTERED")
        return response.json()

    def test_two_users_complete_and_replay_purchase_without_second_transfer(self):
        tx = self.create()
        self.assertEqual(tx["role"], "seller")
        self.assertEqual(tx["status"], "WAITING_BUYER")
        _, joined = self.join(tx)
        self.assertEqual(joined["role"], "buyer")
        funded = self.fund(tx)
        self.assertTrue(funded["bank"]["deposit_received"])
        self.assertTrue(funded["bank"]["deposit_reference"])
        self.ship(tx)
        response = self.post(self.buyer, f'/transactions/{tx["id"]}/confirm')
        self.assertEqual(response.status_code, 200, response.text)
        done = response.json()
        self.assertEqual(done["status"], "COMPLETED")
        self.assertTrue(done["bank"]["payout_reference"])
        self.assertIsNone(done["bank"]["refund_reference"])
        repeated = self.post(self.buyer, f'/transactions/{tx["id"]}/confirm').json()
        self.assertEqual(repeated["bank"]["payout_reference"], done["bank"]["payout_reference"])
        self.assertEqual(len(repeated["events"]), len(done["events"]))
        seller_view = self.seller.get(f'/api/customer/transactions/{tx["id"]}').json()
        self.assertEqual(seller_view["status"], "COMPLETED")
        self.assertEqual(seller_view["recipient"]["address"], ADDRESS["address"])

    def test_authentication_csrf_and_origin_are_enforced(self):
        guest = TestClient(self.app)
        self.addCleanup(guest.close)
        self.assertEqual(guest.get("/api/customer/transactions").status_code, 401)
        missing = self.seller.post("/api/customer/transactions", json={"title": "상품", "amount": 1000})
        self.assertEqual(missing.status_code, 403, missing.text)
        foreign = self.post(self.seller, "/transactions", {"title": "상품", "description": "", "amount": 1000},
                            headers={"Origin": "https://unrelated.invalid"})
        self.assertEqual(foreign.status_code, 403, foreign.text)
        session = guest.get("/api/customer/session")
        cookie = session.headers.get("set-cookie", "").lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertIn("no-store", session.headers.get("cache-control", ""))

    def test_unrelated_user_cannot_see_or_change_transaction(self):
        tx = self.create()
        self.join(tx)
        own = self.stranger.get("/api/customer/transactions").json()
        self.assertEqual(own["transactions"], [])
        for route in (f'/transactions/{tx["id"]}',):
            response = self.stranger.get(f"/api/customer{route}")
            self.assertIn(response.status_code, (403, 404), response.text)
            self.assertNotIn(ADDRESS["address"], response.text)
        for action in ("test-deposit", "confirm", "cancel"):
            response = self.post(self.stranger, f'/transactions/{tx["id"]}/{action}')
            self.assertIn(response.status_code, (403, 404), response.text)
        wrong_role = self.post(self.seller, f'/transactions/{tx["id"]}/test-deposit')
        self.assertEqual(wrong_role.status_code, 403, wrong_role.text)
        early = self.post(self.buyer, f'/transactions/{tx["id"]}/confirm')
        self.assertEqual(early.status_code, 409, early.text)

    def test_invitation_limits_preview_and_allows_exactly_one_buyer(self):
        tx = self.create()
        token, joined = self.join(tx)
        preview = TestClient(self.app)
        self.addCleanup(preview.close)
        response = preview.get(f"/api/customer/invitations/{token}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("recipient", response.json())
        self.assertNotIn("email", response.text)
        self.assertNotIn(ADDRESS["address"], response.text)
        self.assertFalse(response.json()["can_join"])
        repeated = self.post(self.buyer, f"/invitations/{token}/join", ADDRESS)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["buyer"], joined["buyer"])
        other = self.post(self.stranger, f"/invitations/{token}/join", ADDRESS)
        self.assertEqual(other.status_code, 409, other.text)
        separate = self.create()
        from urllib.parse import parse_qs, urlparse
        own_token = parse_qs(urlparse(separate["invite_path"]).query)["token"][0]
        own = self.post(self.seller, f"/invitations/{own_token}/join", ADDRESS)
        self.assertIn(own.status_code, (403, 409), own.text)

    def test_funded_cancellation_refunds_once_and_cannot_pay_out(self):
        tx = self.create()
        self.join(tx)
        self.fund(tx)
        response = self.post(self.buyer, f'/transactions/{tx["id"]}/cancel')
        self.assertEqual(response.status_code, 200, response.text)
        cancelled = response.json()
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertTrue(cancelled["bank"]["refund_reference"])
        self.assertIsNone(cancelled["bank"]["payout_reference"])
        again = self.post(self.seller, f'/transactions/{tx["id"]}/cancel')
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["bank"], cancelled["bank"])
        confirm = self.post(self.buyer, f'/transactions/{tx["id"]}/confirm')
        self.assertEqual(confirm.status_code, 409, confirm.text)

    def test_shipping_prevents_cancellation_and_buyer_cannot_ship(self):
        tx = self.create()
        self.join(tx)
        self.fund(tx)
        wrong = self.post(self.buyer, f'/transactions/{tx["id"]}/waybill', {
            "carrier": "CJ대한통운", "waybill_no": "123456789012",
        })
        self.assertEqual(wrong.status_code, 403, wrong.text)
        shipped = self.ship(tx)
        repeated = self.ship(tx)
        self.assertEqual(len(shipped["events"]), len(repeated["events"]))
        response = self.post(self.seller, f'/transactions/{tx["id"]}/cancel')
        self.assertEqual(response.status_code, 409, response.text)

    def test_validation_and_actor_spoofing_do_not_create_transactions(self):
        for body in (
            {"title": "상품", "description": "", "amount": -1},
            {"title": "상품", "description": "", "amount": 1000.5},
            {"title": "상품", "description": "", "amount": 1000, "seller_id": "another-person"},
        ):
            response = self.post(self.seller, "/transactions", body)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.seller.get("/api/customer/transactions").json()["transactions"], [])

    def test_logout_revokes_old_session_and_login_rotates_csrf(self):
        old_cookies = dict(self.seller.cookies)
        old_csrf = self.seller.get("/api/customer/session").json()["csrf_token"]
        self.assertEqual(self.post(self.seller, "/auth/logout").status_code, 200)
        stolen = TestClient(self.app, cookies=old_cookies)
        self.addCleanup(stolen.close)
        self.assertEqual(stolen.get("/api/customer/transactions").status_code, 401)
        login = self.post(self.seller, "/auth/login", {"email": "SELLER@example.com", "password": PASSWORD})
        self.assertEqual(login.status_code, 200, login.text)
        self.assertNotEqual(login.json()["csrf_token"], old_csrf)
        stale = self.seller.post("/api/customer/auth/logout", json={}, headers={"X-CSRF-Token": old_csrf})
        self.assertEqual(stale.status_code, 403, stale.text)
        for file in self.root.glob("customer.sqlite3*"):
            self.assertNotIn(PASSWORD.encode(), file.read_bytes())

    def test_concurrent_invitation_acceptance_has_one_winner(self):
        tx = self.create()
        from urllib.parse import parse_qs, urlparse
        token = parse_qs(urlparse(tx["invite_path"]).query)["token"][0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.post, client, f"/invitations/{token}/join", ADDRESS)
                       for client in (self.buyer, self.stranger)]
            responses = [future.result() for future in futures]
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        detail = self.seller.get(f'/api/customer/transactions/{tx["id"]}').json()
        self.assertEqual(detail["status"], "WAITING_DEPOSIT")

    def test_restart_keeps_account_transaction_deposit_and_session(self):
        tx = self.create()
        self.join(tx)
        before = self.fund(tx)
        cookies = dict(self.buyer.cookies)
        # End the first lifespan to model a fresh process using the same database.
        self.owner.__exit__(None, None, None)
        self.app = self.make_app()
        self.owner = TestClient(self.app)
        self.clients[0] = self.owner
        self.owner.__enter__()
        restarted = TestClient(self.app, cookies=cookies)
        self.clients.append(restarted)
        response = restarted.get(f'/api/customer/transactions/{tx["id"]}')
        self.assertEqual(response.status_code, 200, response.text)
        after = response.json()
        self.assertEqual(after["status"], "DEPOSIT_CONFIRMED")
        self.assertEqual(after["bank"], before["bank"])
        self.assertEqual(after["recipient"]["address"], ADDRESS["address"])
        repeated = self.post(restarted, f'/transactions/{tx["id"]}/test-deposit')
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["bank"], before["bank"])


if __name__ == "__main__":
    unittest.main()
