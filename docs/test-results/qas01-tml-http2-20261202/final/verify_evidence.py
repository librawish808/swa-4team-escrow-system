"""Verify this run's raw HTTP, audit, observer, and consistent SQLite backup."""
import gzip
import json
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parent
read = lambda name: json.loads((root / name).read_text())
fixture = read('fixture-1000.json')
client = read('mac-http-1000.json')
audit = read('audit-final-completed.json')
early = read('audit-after-deadline.json')
observations = [json.loads(s) for s in (root / 'hold-completions-final.jsonl').read_text().splitlines()]
ids = set(fixture['ids'])
responses = client['results']
receipts = {r['transaction_id']: r for r in audit['receipts_detail']}
tx = {r['id']: r for r in audit['transactions_detail']}
early_tx = {r['id']: r for r in early['transactions_detail']}
deadline = datetime.fromisoformat(fixture['deadline'])
latencies = [(datetime.fromisoformat(o['completed_at']) - deadline).total_seconds() * 1000 for o in observations]
response_records_match = True
for result in responses:
    r = receipts.get(result['id'])
    body = result.get('body', {})
    exposed = body.get('receipts', [])
    response_records_match &= bool(r and len(exposed) == 1 and body.get('id') == result['id']
        and exposed[0]['id'] == r['id'] and exposed[0]['received_at'] == r['received_at']
        and exposed[0]['waybill_no'] == r['waybill_no'] and body.get('payment_held') is True)
checks = {
    'fixture_1000_unique': len(fixture['ids']) == len(ids) == 1000,
    'client_1000_unique_matching_ids': len(responses) == len({r['id'] for r in responses}) == 1000 and {r['id'] for r in responses} == ids,
    'all_http_202_no_retries': client['statuses'] == {'202': 1000} and all(r.get('status') == 202 and 'error' not in r for r in responses),
    'peak_client_inflight_1000': client['peak_client_inflight'] == 1000,
    'database_ids_match': set(receipts) == set(tx) == ids,
    'requests_match_fixture_index': all(receipts[tid]['request_id'] == f'load-{i}' for i, tid in enumerate(fixture['ids'])),
    'responses_match_committed_receipt_ids_and_times': response_records_match,
    'all_receipts_timely': all(datetime.fromisoformat(r['received_at']) < deadline for r in receipts.values()),
    'all_1000_carrier_checks_valid': audit['receipt_statuses'] == {'VALID': 1000},
    'all_first_holds_preserved': all(tx[tid]['hold_decided_at'] == early_tx[tid]['hold_decided_at'] and tx[tid]['hold_decided_at'] is not None for tid in ids),
    'observer_1000_unique_matching_ids': len(observations) == len({o['id'] for o in observations}) == 1000 and {o['id'] for o in observations} == ids,
    'observer_matches_audit': max(latencies) == audit['deadline_to_hold_ms']['max'] and sum(0 <= v <= 200 for v in latencies) == audit['holds_within_200ms'],
    'no_payout_or_transfer': audit['payout_instructions'] == audit['payout_transfers'] == audit['payout_instructions_for_timely_receipts'] == audit['payout_transfers_for_timely_receipts'] == 0,
    'invariants_pass': audit['invariants']['passed'] is True and audit['invariants']['violations'] == [],
}
with tempfile.TemporaryDirectory() as directory:
    backup = Path(directory) / 'backup.sqlite3'
    backup.write_bytes(gzip.decompress((root / 'final-database.sqlite3.gz').read_bytes()))
    with sqlite3.connect(backup) as db:
        integrity = db.execute('PRAGMA integrity_check').fetchall()
        counts = {table: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in ['transactions', 'receipts', 'operations', 'mock_bank_transfers']}
        rows = {r[0]: r[1] for r in db.execute('SELECT id, hold_decided_at FROM transactions')}
        checks['backup_integrity_ok'] = integrity == [('ok',)]
        checks['backup_counts_match'] = counts == {'transactions': 1000, 'receipts': 1000, 'operations': 0, 'mock_bank_transfers': 0}
        checks['backup_hold_timestamps_match'] = rows == {tid: t['hold_decided_at'] for tid, t in tx.items()}
        checks['backup_all_valid'] = db.execute("SELECT COUNT(*) FROM receipts WHERE status='VALID'").fetchone()[0] == 1000
report = {
    'evidence_checks': checks, 'all_evidence_checks_passed': all(checks.values()),
    'acceptance_1000_passed': client['statuses'] == {'202': 1000},
    'common_deadline_200ms_passed': len(latencies) == 1000 and all(0 <= v <= 200 for v in latencies),
    'deadline_to_committed_hold_max_ms': max(latencies), 'margin_to_200ms': 200 - max(latencies),
    'observations_at_final_audit': audit['audited_at'], 'backup_counts': counts,
    'scope': 'One final Mac-to-tml-server HTTP burst; mocked bank/carrier; one API process, four 3-second carrier workers. Not a repeated-load or production guarantee.',
}
(root / 'verification.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
raise SystemExit(not report['all_evidence_checks_passed'])
