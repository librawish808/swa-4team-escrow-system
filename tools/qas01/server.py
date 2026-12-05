"""Prepare isolated fixtures and audit the server DB without adding HTTP routes."""
import argparse
import asyncio
import json
import os
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.benchmark import percentile, run_qas01, run_qas01_stress
from app.domain import instant
from app.invariants import InvariantChecker
from app.repository import SqlTransactionRepository


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "audit", "benchmark"])
    parser.add_argument("--runs", type=int, default=1000)
    parser.add_argument("--lead-seconds", type=float, default=60)
    args = parser.parse_args()
    if args.command == "benchmark":
        print(json.dumps(asyncio.run(run_qas01(runs=args.runs))))
        print(json.dumps(asyncio.run(run_qas01_stress(runs=args.runs))))
        return
    repo = SqlTransactionRepository(os.environ["ESCROW_DB_PATH"])
    fixture_path = Path(os.environ.get("QAS_FIXTURE", "/data/fixture.json"))
    if args.command == "prepare":
        deadline = datetime.now(UTC) + timedelta(seconds=args.lead_seconds)
        ids = [repo.create_approved_return(deadline - timedelta(hours=72)) for _ in range(args.runs)]
        fixture = {"ids": ids, "deadline": deadline.isoformat(), "prepared_at": datetime.now(UTC).isoformat()}
        fixture_path.write_text(json.dumps(fixture))
        print(json.dumps(fixture))
        return
    fixture = json.loads(fixture_path.read_text())
    ids = set(fixture["ids"])
    with repo.connection() as db:
        transactions = [dict(r) for r in db.execute("SELECT * FROM transactions") if r["id"] in ids]
        receipts = [dict(r) for r in db.execute("SELECT * FROM receipts") if r["transaction_id"] in ids]
        operations = [dict(r) for r in db.execute("SELECT * FROM operations") if r["transaction_id"] in ids]
        transfers = [dict(r) for r in db.execute("SELECT * FROM mock_bank_transfers") if r["transaction_id"] in ids]
    observed = Path(os.environ["QAS_OBSERVATIONS"])
    completions = [json.loads(line) for line in observed.read_text().splitlines()] if observed.exists() else []
    times = [(instant(r["completed_at"]) - instant(fixture["deadline"])).total_seconds() * 1000 for r in completions if r["id"] in ids]
    timely = [r for r in receipts if instant(r["received_at"]) < instant(fixture["deadline"])]
    timely_ids = {r["transaction_id"] for r in timely}
    print(json.dumps({
        "audited_at": datetime.now(UTC).isoformat(), "deadline": fixture["deadline"],
        "transactions": len(transactions), "receipts": len(receipts), "timely_receipts": len(timely),
        "receipt_statuses": {s: sum(r["status"] == s for r in receipts) for s in sorted({r["status"] for r in receipts})},
        "hold_decisions": sum(r["hold_decided_at"] is not None for r in transactions),
        "observed_hold_completions": len(times),
        "deadline_to_hold_ms": {"p50": percentile(times, 50), "p95": percentile(times, 95), "p99": percentile(times, 99), "max": max(times, default=None)},
        "holds_within_200ms": sum(0 <= t <= 200 for t in times),
        "payout_instructions": sum(r["kind"] == "PAYOUT" for r in operations),
        "payout_transfers": sum(r["kind"] == "PAYOUT" for r in transfers),
        "payout_instructions_for_timely_receipts": sum(r["kind"] == "PAYOUT" and r["transaction_id"] in timely_ids for r in operations),
        "payout_transfers_for_timely_receipts": sum(r["kind"] == "PAYOUT" and r["transaction_id"] in timely_ids for r in transfers),
        "invariants": asdict(InvariantChecker.verify_database(repo)),
        "transactions_detail": transactions, "receipts_detail": receipts,
    }))


if __name__ == "__main__":
    main()
