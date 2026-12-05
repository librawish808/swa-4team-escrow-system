"""The observer timestamps committed decisions, including one atomic batch."""

import importlib.util
import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import main
from app.domain import Decision
from app.repository import SqlTransactionRepository


class Qas01ObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        original = main.SqlTransactionRepository
        path = Path(__file__).resolve().parents[2] / "tools/qas01/observe.py"
        spec = importlib.util.spec_from_file_location("qas01_observer", path)
        assert spec is not None and spec.loader is not None
        cls.observer = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(cls.observer)
        finally:
            main.SqlTransactionRepository = original

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "holds.jsonl"
        env = patch.dict(os.environ, {"QAS_OBSERVATIONS": str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        self.observer._seen.clear()
        self.addCleanup(self.observer._seen.clear)
        self.repo = self.observer.ObservedRepository(
            str(Path(temp.name) / "db.sqlite3")
        )
        self.now = datetime.now(UTC)

    def records(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_batch_holds_share_post_commit_timestamp_and_skip_other_decisions(self):
        decisions = [("a", Decision.HOLD), ("b", Decision.HOLD), ("c", Decision.PAYOUT)]
        finished = []

        def committed(*args, **kwargs):
            finished.append(datetime.now(UTC))
            self.assertFalse(self.path.exists())
            return decisions

        with patch.object(
            SqlTransactionRepository, "evaluate_due_deadlines", committed, create=True
        ):
            self.assertEqual(
                self.repo.evaluate_due_deadlines(self.now, object()), decisions
            )
        rows = self.records()
        self.assertEqual([row["id"] for row in rows], ["a", "b"])
        self.assertEqual(rows[0]["completed_at"], rows[1]["completed_at"])
        self.assertGreaterEqual(
            datetime.fromisoformat(rows[0]["completed_at"]), finished[0]
        )

    def test_failed_batch_records_no_completions(self):
        with (
            patch.object(
                SqlTransactionRepository,
                "evaluate_due_deadlines",
                side_effect=RuntimeError("rollback"),
                create=True,
            ),
            self.assertRaisesRegex(RuntimeError, "rollback"),
        ):
            self.repo.evaluate_due_deadlines(self.now, object())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.observer._seen, set())

    def test_single_decision_and_later_batch_are_deduplicated(self):
        tx = self.repo.create_approved_return(self.now - timedelta(hours=72))
        self.repo.accept_waybill(
            tx,
            "buyer-demo",
            "request",
            "VALID-001",
            lambda: self.now - timedelta(milliseconds=1),
        )
        self.assertTrue(
            self.repo.claim_once(self.repo.get(tx), Decision.HOLD, self.now)
        )
        with patch.object(
            SqlTransactionRepository,
            "evaluate_due_deadlines",
            return_value=[(tx, Decision.HOLD)],
            create=True,
        ):
            self.repo.evaluate_due_deadlines(self.now, object())
        self.assertEqual([row["id"] for row in self.records()], [tx])
