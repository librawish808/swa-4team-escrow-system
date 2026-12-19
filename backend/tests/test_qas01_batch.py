"""Deadline batching must preserve financial decisions and recovery semantics."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from app.domain import Decision, DomainError, ShipmentResult
from app.policy import PolicyController
from app.repository import SqlTransactionRepository


class DeadlineBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = SqlTransactionRepository(
            str(Path(self.temp.name) / "batch.sqlite3")
        )
        self.deadline = datetime(2026, 11, 26, 9, tzinfo=UTC)
        self.before = self.deadline - timedelta(milliseconds=50)
        self.policy = PolicyController()

    def transaction(self, receipt_status=None):
        transaction_id = self.repo.create_approved_return(
            self.deadline - timedelta(hours=72)
        )
        if receipt_status is not None:
            self.repo.accept_waybill(
                transaction_id,
                "buyer-demo",
                "request-1",
                "VALID-001",
                lambda: self.before,
            )
            with self.repo.connection(write=True) as db:
                db.execute(
                    "UPDATE receipts SET status=? WHERE transaction_id=?",
                    (receipt_status, transaction_id),
                )
        return transaction_id

    def sweep(self, now=None, policy=None, limit=1000):
        return self.repo.evaluate_due_deadlines(
            now or self.deadline, policy or self.policy, limit=limit
        )

    def test_pending_valid_unknown_and_manual_review_receipts_keep_funds_held(self):
        ids = [
            self.transaction(status)
            for status in ("PENDING", "VALID", "UNKNOWN", "MANUAL_REVIEW")
        ]
        self.assertEqual(dict(self.sweep()), {tx: Decision.HOLD for tx in ids})
        for tx in ids:
            with self.subTest(transaction_id=tx):
                self.assertIsNotNone(self.repo.get(tx)["hold_decided_at"])
                self.assertEqual(self.repo.get(tx)["operations"], [])

    def test_missing_or_invalid_receipt_creates_one_payout_instruction(self):
        ids = [self.transaction(status) for status in (None, "INVALID")]
        self.assertEqual(dict(self.sweep()), {tx: Decision.PAYOUT for tx in ids})
        self.assertEqual(self.sweep(), [])
        for tx in ids:
            operations = self.repo.get(tx)["operations"]
            self.assertEqual([op["kind"] for op in operations], ["PAYOUT"])

    def test_delivered_receipt_creates_refund_instruction(self):
        tx = self.transaction("DELIVERED")
        self.assertEqual(dict(self.sweep()), {tx: Decision.REFUND})
        self.assertEqual(
            [op["kind"] for op in self.repo.get(tx)["operations"]], ["REFUND"]
        )

    def test_sweep_does_not_decide_before_deadline(self):
        ids = [self.transaction(), self.transaction("PENDING")]
        before = {tx: self.repo.get(tx) for tx in ids}
        self.assertEqual(self.sweep(self.before), [])
        self.assertEqual({tx: self.repo.get(tx) for tx in ids}, before)

    def test_repeated_sweep_leaves_existing_hold_version_and_events_unchanged(self):
        tx = self.transaction("PENDING")
        original = self.repo.get(tx)
        self.assertEqual(dict(self.sweep()), {tx: Decision.HOLD})
        held = self.repo.get(tx)
        self.assertEqual(held["version"], original["version"] + 1)
        self.assertEqual(len(held["events"]), len(original["events"]) + 1)
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.repo.get(tx), held)

    def test_invalid_result_after_hold_is_revisited_and_paid(self):
        tx = self.transaction("PENDING")
        self.sweep()
        receipt = self.repo.claim_receipt(self.deadline)
        self.assertTrue(
            self.repo.finish_receipt(
                receipt, ShipmentResult(False), self.deadline, 3, 1
            )
        )
        self.assertEqual(dict(self.sweep()), {tx: Decision.PAYOUT})
        self.assertEqual(
            [op["kind"] for op in self.repo.get(tx)["operations"]], ["PAYOUT"]
        )

    def test_arrival_after_hold_is_revisited_and_refunded(self):
        tx = self.transaction("VALID")
        self.sweep()
        self.repo.mark_mock_arrived(tx, self.deadline)
        self.assertEqual(dict(self.sweep()), {tx: Decision.REFUND})
        self.assertEqual(
            [op["kind"] for op in self.repo.get(tx)["operations"]], ["REFUND"]
        )

    def test_delivered_lookup_after_hold_is_revisited_and_refunded(self):
        tx = self.transaction("PENDING")
        self.sweep()
        receipt = self.repo.claim_receipt(self.deadline)
        self.assertTrue(
            self.repo.finish_receipt(
                receipt,
                ShipmentResult(True, "seller-demo", delivered=True),
                self.deadline,
                3,
                1,
            )
        )
        self.assertEqual(dict(self.sweep()), {tx: Decision.REFUND})
        self.assertEqual(
            [op["kind"] for op in self.repo.get(tx)["operations"]], ["REFUND"]
        )

    def test_first_hold_timestamp_survives_unknown_then_valid_lookup(self):
        tx = self.transaction("PENDING")
        self.sweep()
        first_hold = self.repo.get(tx)["hold_decided_at"]
        for seconds, result in (
            (1, ShipmentResult(None)),
            (3, ShipmentResult(True, "seller-demo")),
        ):
            now = self.deadline + timedelta(seconds=seconds)
            receipt = self.repo.claim_receipt(now)
            self.assertIsNotNone(receipt)
            self.assertTrue(self.repo.finish_receipt(receipt, result, now, 3, 1))
            self.assertEqual(dict(self.sweep(now)), {tx: Decision.HOLD})
            self.assertEqual(self.repo.get(tx)["hold_decided_at"], first_hold)
            evaluated = self.repo.get(tx)
            self.assertEqual(self.sweep(now), [])
            self.assertEqual(self.repo.get(tx), evaluated)

    def test_concurrent_acceptance_and_replay_survive_failed_transaction(self):
        ids = [self.transaction() for _ in range(100)]

        def accept_and_replay(transaction_id):
            def accept(waybill):
                return self.repo.accept_waybill(
                    transaction_id,
                    "buyer-demo",
                    "parallel-request",
                    waybill,
                    lambda: self.before,
                )

            first = accept("VALID-001")
            # A rejected replay must roll back and release its pooled connection.
            try:
                accept("VALID-002")
            except DomainError as exc:
                self.assertEqual(exc.status_code, 409)
            else:
                self.fail("Conflicting replay was accepted")
            self.assertEqual(accept("VALID-001"), first)
            return first

        with ThreadPoolExecutor(max_workers=16) as pool:
            receipt_ids = list(pool.map(accept_and_replay, ids))
        self.assertEqual(len(set(receipt_ids)), 100)
        for tx in ids:
            transaction = self.repo.get(tx)
            self.assertEqual(len(transaction["receipts"]), 1)
            self.assertEqual(transaction["version"], 1)
            self.assertEqual(transaction["operations"], [])

    def test_closed_repository_rejects_future_reads_and_connections(self):
        tx = self.transaction()
        self.repo.close()
        with self.assertRaisesRegex(RuntimeError, "Repository is closed"):
            self.repo.get(tx)
        with (
            self.assertRaisesRegex(RuntimeError, "Repository is closed"),
            self.repo.connection(),
        ):
            self.fail("Closed repository yielded a connection")

    def test_close_allows_checked_out_transaction_to_finish_then_closes_connection(
        self,
    ):
        tx = self.transaction()
        with self.repo.connection() as db:
            self.repo.close()
            self.assertEqual(
                db.execute("SELECT id FROM transactions WHERE id=?", (tx,)).fetchone()[
                    0
                ],
                tx,
            )
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_close_is_idempotent(self):
        self.transaction()
        self.repo.close()
        self.repo.close()
        with (
            self.assertRaisesRegex(RuntimeError, "Repository is closed"),
            self.repo.connection(),
        ):
            self.fail("Repeated close reopened the repository")

    def test_batch_limit_does_not_lose_unprocessed_transactions(self):
        ids = {self.transaction("PENDING") for _ in range(3)}
        first = dict(self.sweep(limit=2))
        second = dict(self.sweep(limit=2))
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 1)
        self.assertEqual(set(first) | set(second), ids)
        self.assertTrue(set(first).isdisjoint(second))

    def test_policy_failure_rolls_back_all_decisions_in_batch(self):
        ids = [self.transaction("PENDING") for _ in range(2)]
        before = {tx: self.repo.get(tx) for tx in ids}

        class FailingPolicy(PolicyController):
            calls = 0

            def evaluate_return_deadline(self, transaction, now):
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError("injected policy failure")
                return super().evaluate_return_deadline(transaction, now)

        with self.assertRaisesRegex(RuntimeError, "injected policy failure"):
            self.sweep(policy=FailingPolicy())
        self.assertEqual({tx: self.repo.get(tx) for tx in ids}, before)

    def test_bulk_hold_update_failure_rolls_back_prior_updates(self):
        ids = sorted(self.transaction("PENDING") for _ in range(2))
        before = {tx: self.repo.get(tx) for tx in ids}
        with self.repo.connection(write=True) as db:
            db.execute(
                f"""CREATE TRIGGER reject_second_hold BEFORE UPDATE ON transactions
                WHEN NEW.id='{ids[1]}' AND NEW.hold_decided_at IS NOT NULL
                BEGIN SELECT RAISE(ABORT, 'injected hold update failure'); END"""
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected hold update failure"):
            self.sweep()
        self.assertEqual({tx: self.repo.get(tx) for tx in ids}, before)


if __name__ == "__main__":
    unittest.main()
