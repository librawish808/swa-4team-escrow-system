"""Aggregate recorded samples; align UTC windows without subtracting host latencies."""
import json
from datetime import datetime, timedelta
from pathlib import Path

root = Path(__file__).resolve().parent
offset = json.loads((root / 'runtime/clock-alignment.json').read_text())['selected_min_rtt']
reports = {}
for label in ['trial1-disconnect', 'final']:
    folder = root / label
    client = json.loads((folder / 'mac-http-1000.json').read_text())
    start = datetime.fromisoformat(client['released_at']) + timedelta(milliseconds=offset['server_minus_mac_ms'])
    end = start + timedelta(seconds=client['total_seconds'])
    samples = [json.loads(line) for line in (folder / 'host-monitor-burst.jsonl').read_text().splitlines()]
    samples = [s for s in samples if start <= datetime.fromisoformat(s['at']) <= end and 'cpu_pct' in s]
    first, last = samples[0], samples[-1]
    ticks = [b - a for a, b in zip(first['cpu_ticks'], last['cpu_ticks'])]
    host = {
        'sample_count': len(samples), 'first_sample_at': first['at'], 'last_sample_at': last['at'],
        'server_minus_mac_ms': offset['server_minus_mac_ms'], 'alignment_half_rtt_ms': offset['rtt_ms'] / 2,
        'cpu_pct_weighted': {k: v * 100 / sum(ticks) for k, v in zip(['user', 'nice', 'system', 'idle', 'iowait', 'irq', 'softirq', 'steal'], ticks)},
        'peak_steal_pct': max(s['cpu_pct']['steal'] for s in samples),
        'api_cpu_seconds_sampled': (last['api']['ticks'] - first['api']['ticks']) / 100,
        'api_peak_rss_mib': max(s['api']['rss_bytes'] for s in samples) / 2**20,
        'api_peak_threads': max(s['api']['threads'] for s in samples),
        'minimum_available_mib': min(s['mem_available_bytes'] for s in samples) / 2**20,
        'minimum_swap_free_mib': min(s['swap_free_bytes'] for s in samples) / 2**20,
        'vm_counter_delta': {k: last['vmstat'][k] - first['vmstat'][k] for k in first['vmstat']},
        'tcp_counter_delta': {k: last['tcp'][k] - first['tcp'][k] for k in first['tcp']},
        'scope': 'Shared-host counters; approximate burst-aligned window, not an exact latency decomposition. HZ=100 verified.',
    }
    report = {k: client[k] for k in ['released_at', 'server_deadline', 'requests', 'statuses', 'peak_client_inflight', 'launch_spread_ms', 'total_seconds', 'throughput_rps', 'http_latency_ms']}
    report['host'] = host
    audit = json.loads((folder / 'audit-after-deadline.json').read_text())
    report['audit_after_deadline'] = {k: v for k, v in audit.items() if not k.endswith('_detail')}
    reports[label] = report

oracle = json.loads((root.parent / 'qas01-http-monitor/final/mac-http-1000.json').read_text())
reports['comparison'] = {
    'oracle_http_p95_ms': oracle['http_latency_ms']['p95'],
    'tml_http_p95_ms': reports['final']['http_latency_ms']['p95'],
    'http_p95_reduction_pct': 100 * (1 - reports['final']['http_latency_ms']['p95'] / oracle['http_latency_ms']['p95']),
    'oracle_deadline_to_hold_max_ms': 211.464,
    'tml_deadline_to_hold_max_ms': reports['final']['audit_after_deadline']['deadline_to_hold_ms']['max'],
    'scope': 'One final run each, with same app/client and core worker/DB settings. Host, kernel, network and containerization differ; not hardware-only causal attribution.',
}
(root / 'comparison.json').write_text(json.dumps(reports, indent=2) + '\n')
print(json.dumps(reports, indent=2))
