"""Test-only observer; keep the application's scheduler and worker counts unchanged."""

import json
import os
import threading
from datetime import UTC, datetime

from app import main
from app.domain import Decision, instant
from app.repository import SqlTransactionRepository

_lock = threading.Lock()
_seen = set()


class ObservedRepository(SqlTransactionRepository):
    @staticmethod
    def _record_holds(transaction_ids, completed):
        with _lock:
            new_ids = [tx for tx in transaction_ids if tx not in _seen]
            if not new_ids:
                return
            with open(os.environ["QAS_OBSERVATIONS"], "a") as stream:
                stream.writelines(
                    json.dumps({"id": tx, "completed_at": completed.isoformat()}) + "\n"
                    for tx in new_ids
                )
            _seen.update(new_ids)

    def claim_once(self, snapshot, decision, now):
        result = super().claim_once(snapshot, decision, now)
        completed = datetime.now(UTC)
        if (
            result
            and decision == Decision.HOLD
            and now >= instant(snapshot["deadline"])
        ):
            self._record_holds([snapshot["id"]], completed)
        return result

    def evaluate_due_deadlines(self, now, policy, limit=1000):
        result = super().evaluate_due_deadlines(now, policy, limit=limit)
        completed = datetime.now(UTC)
        self._record_holds(
            [tx for tx, decision in result if decision == Decision.HOLD], completed
        )
        return result


# Test-only replacement of the imported class alias with its observing subclass.
main.SqlTransactionRepository = ObservedRepository  # ty: ignore[invalid-assignment]
app = main.app
