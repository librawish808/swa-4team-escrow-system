"""Existing QAS-01 service operating on the real customer transaction/ledger."""
import asyncio
import concurrent.futures
from datetime import UTC, datetime, timedelta
import sqlite3
import threading
import time
from unittest.mock import patch

from app.customer.store import CustomerStore
from app.domain import ShipmentResult
from app.main import create_app
from app.service import TransactionService as ExistingReturnService
from tests import test_customer_api as stories


class CustomerReturnIntegrationTests(stories.CustomerApiTests):
    def make_app(self):
        return create_app(database_path=str(self.root / "qas.sqlite3"),
                          customer_database_path=str(self.root / "customer.sqlite3"),
                          carrier_delay_seconds=0, customer_return_runner_enabled=False)

    def committed(self, tx):
        with sqlite3.connect(self.root / "customer.sqlite3") as db:
            return db.execute("SELECT status FROM transactions WHERE id=?", (tx["id"],)).fetchone()[0]

    def prepared(self):
        tx = self.create()
        self.join(tx)
        self.fund(tx)
        self.ship(tx)
        store = self.app.state.customer_store
        at = datetime.now(UTC)
        store.return_service.clock = lambda: at
        request = self.post(self.buyer, f'/transactions/{tx["id"]}/return-requests')
        self.assertEqual(request.status_code, 200, request.text)
        approve = self.post(self.seller, f'/transactions/{tx["id"]}/return-approve')
        self.assertEqual(approve.status_code, 200, approve.text)
        return tx, store, datetime.fromisoformat(approve.json()["return"]["deadline"])

    def receipt(self, tx, store, deadline, key="r1", waybill="VALID-RETURN"):
        store.return_service.clock = lambda: deadline - timedelta(seconds=1)
        response = self.post(self.buyer, f'/transactions/{tx["id"]}/return-waybills',
                             {"request_id": key, "waybill_no": waybill})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def verify(self, store):
        svc = store.return_service
        receipt = svc.repository.claim_receipt(svc.clock())
        self.assertIsNotNone(receipt)
        asyncio.run(svc.verify_receipt(receipt))

    def test_reuses_qas01_service_same_transaction_and_policy(self):
        tx, store, deadline = self.prepared()
        self.assertIsInstance(store.return_service, ExistingReturnService)
        value = self.receipt(tx, store, deadline)
        self.assertEqual(value["id"], tx["id"])
        self.assertTrue(value["return"]["payment_held"])
        self.assertNotIn("confirm_purchase", value["available_actions"])
        self.assertEqual(self.post(self.buyer, f'/transactions/{tx["id"]}/confirm').status_code, 409)
        current = store.return_service.repository.get(tx["id"])
        self.assertEqual(current["id"], store.repo.find_by_id(tx["id"]).id)
        self.assertEqual(current["version"], store.repo.find_by_id(tx["id"]).version)

    def test_timely_receipt_holds_even_when_carrier_returns_after_deadline(self):
        tx, store, deadline = self.prepared()
        self.receipt(tx, store, deadline)
        svc = store.return_service
        svc.clock = lambda: deadline + timedelta(seconds=1)
        pending = svc.repository.claim_receipt(svc.clock())
        entered, release = threading.Event(), threading.Event()

        async def slow(waybill, seller):
            entered.set()
            self.assertTrue(await asyncio.to_thread(release.wait, 5))
            return ShipmentResult(True, seller, waybill_no=waybill)

        with patch.object(svc.delivery, "get_shipment_status", side_effect=slow), concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(asyncio.run, svc.verify_receipt(pending))
            try:
                self.assertTrue(entered.wait(3))
                start = time.monotonic()
                svc.process_due_deadlines()
                self.assertLess(time.monotonic() - start, .5)
                self.assertEqual(self.committed(tx), "WAYBILL_REGISTERED")
                self.assertEqual(len(store.bank.executed_transfers(tx["id"])), 0)
            finally:
                release.set()
                task.result(timeout=5)
        self.assertTrue(svc.get_transaction_status(tx["id"])["payment_held"])
        self.assertEqual(svc.repository.get(tx["id"])["receipts"][0]["status"], "VALID")

    def test_expiry_without_receipt_claims_then_pays_customer_seller_once(self):
        tx, store, deadline = self.prepared()
        svc = store.return_service
        svc.clock = lambda: deadline + timedelta(seconds=1)
        svc.process_due_deadlines()
        self.assertEqual(self.committed(tx), "PAYOUT_PROCESSING")
        self.assertEqual(len(store.bank.executed_transfers(tx["id"])), 0)
        asyncio.run(svc.dispatch_transfers())
        asyncio.run(svc.dispatch_transfers())
        self.assertEqual(self.committed(tx), "COMPLETED")
        transfers = store.bank.executed_transfers(tx["id"])
        self.assertEqual(len(transfers), 1)
        self.assertEqual(transfers[0]["requestKey"], store.repo.find_by_id(tx["id"]).payout_request_key)

    def test_return_refund_response_lost_uses_existing_recovery_without_duplicate(self):
        tx, store, deadline = self.prepared()
        self.receipt(tx, store, deadline)
        self.verify(store)
        send = store.service.bank.request_refund

        def lose_response(*args):
            self.assertEqual(self.committed(tx), "REFUND_PROCESSING")
            self.assertEqual(store.repo._depth, 0)
            send(*args)
            raise RuntimeError("lost refund response")

        with patch.object(store.service.bank, "request_refund", side_effect=lose_response):
            with self.assertRaisesRegex(RuntimeError, "lost refund response"):
                self.post(self.seller, f'/transactions/{tx["id"]}/return-arrived')
        store.recover()
        store.recover()
        self.assertEqual(self.committed(tx), "CANCELLED")
        self.assertEqual(len(store.bank.executed_transfers(tx["id"], "REFUND")), 1)
        self.assertEqual(store.return_service.get_transaction_status(tx["id"])["status"], "CANCELLED")

    def test_receipt_restart_replay_and_late_request(self):
        tx, store, deadline = self.prepared()
        self.receipt(tx, store, deadline)
        self.receipt(tx, store, deadline)
        changed = self.post(self.buyer, f'/transactions/{tx["id"]}/return-waybills',
                            {"request_id": "r1", "waybill_no": "VALID-OTHER"})
        self.assertEqual(changed.status_code, 409)
        store.return_service.clock = lambda: deadline + timedelta(seconds=1)
        late = self.post(self.buyer, f'/transactions/{tx["id"]}/return-waybills',
                         {"request_id": "late", "waybill_no": "VALID-LATE"})
        self.assertEqual(late.status_code, 409)
        restarted = CustomerStore(str(self.root / "customer.sqlite3"))
        try:
            restarted.return_service.clock = lambda: deadline + timedelta(seconds=1)
            restarted.return_service.process_due_deadlines()
            self.assertEqual(self.committed(tx), "WAYBILL_REGISTERED")
            self.assertEqual(len(restarted.return_service.repository.get(tx["id"])["receipts"]), 1)
        finally:
            restarted.close()

    def test_return_roles_and_csrf_are_enforced(self):
        tx, store, deadline = self.prepared()
        bad = self.post(self.buyer, f'/transactions/{tx["id"]}/return-approve')
        self.assertEqual(bad.status_code, 403)
        bad = self.post(self.seller, f'/transactions/{tx["id"]}/return-waybills',
                        {"request_id": "seller", "waybill_no": "VALID-BAD"})
        self.assertEqual(bad.status_code, 403)
        self.receipt(tx, store, deadline)
        self.verify(store)
        self.assertEqual(self.post(self.buyer, f'/transactions/{tx["id"]}/return-arrived').status_code, 403)
        no_csrf = self.buyer.post(f'/api/customer/transactions/{tx["id"]}/return-waybills',
                                 json={"request_id": "no-csrf", "waybill_no": "VALID-BAD"})
        self.assertEqual(no_csrf.status_code, 403)

    def test_existing_deadline_runner_completes_the_same_customer_transaction(self):
        tx, store, deadline = self.prepared()
        store.return_service.clock = lambda: deadline + timedelta(seconds=1)
        runner = self.app.state.customer_return_runner
        self.owner.portal.call(runner.start)
        try:
            end = time.monotonic() + 5
            while time.monotonic() < end and self.committed(tx) != "COMPLETED":
                time.sleep(.02)
            self.assertEqual(self.committed(tx), "COMPLETED")
            self.assertEqual(len(store.bank.executed_transfers(tx["id"], "PAYOUT")), 1)
        finally:
            self.owner.portal.call(runner.stop)
