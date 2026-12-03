"""Summarize recorded wall-time spans and raw host counters, without changing metrics."""
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

root = Path(__file__).resolve().parent


def quantiles(values):
    ordered = sorted(values)
    return {key: ordered[max(0, math.ceil(len(ordered) * p) - 1)]
            for key, p in [('p50', .5), ('p95', .95), ('p99', .99), ('max', 1)]}


result = {}
for label in ['before', 'after', 'batched', 'asgi', 'trace', 'no-keepalive', 'final']:
    folder = root / label
    client_path = folder / ('mac-http-1000.json' if label == 'final' else 'client.json')
    if not client_path.exists():
        continue
    client = json.loads(client_path.read_text())
    report = {key: client[key] for key in ['released_at', 'server_deadline', 'requests', 'peak_client_inflight', 'statuses', 'http_latency_ms', 'total_seconds']}
    profile_path = folder / 'http-profile.json'
    if profile_path.exists():
        records = json.loads(profile_path.read_text())
        report['profile_records'] = len(records)
        stages = [('admission_or_thread_queue', 'arrived_ns', 'route_started_ns'),
                  ('repository_writer_queue', 'route_started_ns', 'writer_acquired_ns'),
                  ('db_service', 'writer_acquired_ns', 'service_done_ns'),
                  ('response_scheduling_and_encoding', 'service_done_ns', 'response_started_ns'),
                  ('asgi_total', 'arrived_ns', 'response_done_ns')]
        report['server_spans_ms'] = {}
        for name, start, end in stages:
            spans = [(r[end] - r[start]) / 1e6 for r in records if start in r and end in r]
            report['server_spans_ms'][name] = {**quantiles(spans), 'count': len(spans)}
        by_id = {r['id']: r for r in client['results']}
        spans = [by_id[r['id']]['elapsed_ms'] - (r['response_done_ns'] - r['arrived_ns']) / 1e6 for r in records]
        report['outside_asgi_ms'] = quantiles(spans)
        report['outside_asgi_scope'] = 'Client/transport/ingress/egress/HTTP pool cleanup, not network-only. Per-ID duration subtraction; no cross-host clock subtraction.'
    monitor_path = folder / 'host-monitor-burst.jsonl'
    if monitor_path.exists() and monitor_path.stat().st_size:
        start = datetime.fromisoformat(client['released_at'])
        end = start + timedelta(seconds=client['total_seconds'])
        samples = [json.loads(s) for s in monitor_path.read_text().splitlines()]
        samples = [s for s in samples if start <= datetime.fromisoformat(s['at']) <= end and 'cpu_pct' in s]
        if len(samples) > 1:
            first, last = samples[0], samples[-1]
            ticks = [b - a for a, b in zip(first['cpu_ticks'], last['cpu_ticks'])]
            report['host'] = {
                'samples': len(samples), 'window': 'Approximate Mac UTC burst window; CPU counters are host-local. Not used for latency subtraction.',
                'cpu_pct_weighted': {key: value / sum(ticks) * 100 for key, value in zip(['user', 'nice', 'system', 'idle', 'iowait', 'irq', 'softirq', 'steal'], ticks)},
                'peak_steal_pct': max(s['cpu_pct']['steal'] for s in samples),
                'min_available_mib': min(s['mem_available_bytes'] for s in samples) / 2**20,
                'peak_api_rss_mib': max(s['api']['rss_bytes'] for s in samples if s['api']) / 2**20,
                'api_cpu_seconds_sampled': (last['api']['ticks'] - first['api']['ticks']) / 100,
                'sshd_cpu_seconds_sampled': (last['sshd_ticks'] - first['sshd_ticks']) / 100,
                'tcp_counter_delta': {key: last['tcp'][key] - first['tcp'][key] for key in first['tcp']},
                'vm_counter_delta': {key: last['vmstat'][key] - first['vmstat'][key] for key in first['vmstat']},
            }
    audit_path = folder / ('audit-after-deadline.json' if label == 'final' else 'audit.json')
    if audit_path.exists():
        audit = json.loads(audit_path.read_text())
        report['audit'] = {key: value for key, value in audit.items() if not key.endswith('_detail')}
    result[label] = report

trace_path = root / 'trace/client-trace.json'
if trace_path.exists():
    trace = json.loads(trace_path.read_text())
    report = {'client_cpu_seconds': trace['client_cpu_seconds'], 'wall_seconds': trace['wall_seconds'], 'spans_ms': {}}
    stages = [('pool_until_connect', None, 'connection.connect_tcp.started'),
              ('local_tcp_connect', 'connection.connect_tcp.started', 'connection.connect_tcp.complete'),
              ('send_until_body_sent', None, 'http11.send_request_body.complete'),
              ('receive_headers_wait', 'http11.receive_response_headers.started', 'http11.receive_response_headers.complete'),
              ('receive_body', 'http11.receive_response_body.started', 'http11.receive_response_body.complete'),
              ('after_body_until_client_return', 'http11.receive_response_body.complete', None)]
    for name, start, end in stages:
        spans = []
        for record in trace['records']:
            events = dict(record['events'])
            a = events.get(start) if start else record['send_ns']
            b = events.get(end) if end else record['done_ns']
            if a is not None and b is not None:
                spans.append((b - a) / 1e6)
        report['spans_ms'][name] = {**quantiles(spans), 'count': len(spans)}
    result['client_trace_detail'] = report

(root / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps({name: {'http_p95_ms': r['http_latency_ms']['p95'], 'steal_pct': r.get('host', {}).get('cpu_pct_weighted', {}).get('steal')} for name, r in result.items() if 'http_latency_ms' in r}, indent=2))
