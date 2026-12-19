"""Existing customer HTTP flows: claim commit, exclusion, and recovery."""
import sqlite3
from unittest.mock import patch
from app.external.results import LookupStatus, ShipmentResult
from tests import test_customer_api as stories

class CustomerQasIntegrationTests(stories.CustomerApiTests):
    def prepared(self, ship=False):
        tx = self.create(); self.join(tx); self.fund(tx)
        if ship: self.ship(tx)
        return tx, self.app.state.customer_store

    def committed(self, tx):
        with sqlite3.connect(self.root / 'customer.sqlite3') as db:
            return db.execute('SELECT status FROM transactions WHERE id=?', (tx['id'],)).fetchone()[0]

    def test_waybill_claim_committed_before_carrier_and_blocks_refund(self):
        tx, store = self.prepared(); original = store.service.delivery.register_waybill
        def carrier(*args):
            self.assertEqual(self.committed(tx), 'WAYBILL_PROCESSING')
            self.assertEqual(store.repo._depth, 0)
            self.assertEqual(self.post(self.buyer, f"/transactions/{tx['id']}/cancel").status_code, 409)
            return original(*args)
        with patch.object(store.service.delivery, 'register_waybill', side_effect=carrier) as send, patch.object(store.service.bank, 'request_refund', wraps=store.service.bank.request_refund) as refund:
            self.ship(tx); self.assertEqual(send.call_count, 1); refund.assert_not_called()

    def test_refund_claim_committed_before_bank_and_blocks_waybill(self):
        tx, store = self.prepared(); original = store.service.bank.request_refund
        def bank(*args):
            self.assertEqual(self.committed(tx), 'REFUND_PROCESSING')
            self.assertEqual(store.repo._depth, 0)
            res = self.post(self.seller, f"/transactions/{tx['id']}/waybill", {'carrier':'CJ대한통운','waybill_no':'999999990001'})
            self.assertEqual(res.status_code, 409)
            return original(*args)
        with patch.object(store.service.bank, 'request_refund', side_effect=bank), patch.object(store.service.delivery, 'register_waybill', wraps=store.service.delivery.register_waybill) as send:
            self.assertEqual(self.post(self.buyer, f"/transactions/{tx['id']}/cancel").json()['status'], 'CANCELLED'); send.assert_not_called()

    def test_payout_interruption_recovers_once(self):
        tx, store = self.prepared(True)
        def crash(*args):
            self.assertEqual(self.committed(tx), 'PAYOUT_PROCESSING'); self.assertEqual(store.repo._depth, 0)
            raise RuntimeError('simulated interruption')
        with patch.object(store.service.bank, 'request_payout', side_effect=crash):
            with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
                self.post(self.buyer, f"/transactions/{tx['id']}/confirm")
        store.recover(); store.recover()
        self.assertEqual(self.committed(tx), 'COMPLETED')
        self.assertEqual(len(store.bank.executed_transfers(tx['id'], 'PAYOUT')), 1)

    def test_carrier_unknown_retains_claim_and_recovers(self):
        tx, store = self.prepared()
        with patch.object(store.service.delivery, 'register_waybill', return_value=ShipmentResult(LookupStatus.UNKNOWN)):
            res = self.post(self.seller, f"/transactions/{tx['id']}/waybill", {'carrier':'CJ대한통운','waybill_no':'999999990002'})
        self.assertEqual(res.status_code, 503); self.assertEqual(self.committed(tx), 'WAYBILL_PROCESSING')
        self.assertEqual(self.post(self.buyer, f"/transactions/{tx['id']}/cancel").status_code, 409)
        store.recover(); self.assertEqual(self.committed(tx), 'WAYBILL_REGISTERED')
        self.assertEqual(len(store.bank.executed_transfers(tx['id'])), 0)

    def test_explicit_bank_rejection_is_not_resent_as_unknown(self):
        tx, store = self.prepared(True)
        with store.atomic():
            store.db.execute('DELETE FROM customer_deposits WHERE transaction_id=?', (tx['id'],))
        with patch.object(store.service.bank, 'request_payout', wraps=store.service.bank.request_payout) as send:
            response = self.post(self.buyer, f"/transactions/{tx['id']}/confirm")
            self.assertEqual(response.json()['status'], 'PAYOUT_PROCESSING')
            store.recover(); store.recover()
            self.assertEqual(send.call_count, 1)
        self.assertEqual(len(store.bank.executed_transfers(tx['id'])), 0)
