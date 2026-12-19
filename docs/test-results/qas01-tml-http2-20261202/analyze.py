"""Summarize one burst per variant, and separately summarize ASGI diagnostic spans."""
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

root = Path(__file__).resolve().parent
read = lambda p: json.loads(p.read_text())
reports = {}
for folder in ['profile', 'profile-stock', 'profile-retained', 'profile-batched', 'final']:
    p = root/folder
    c = read(p/('mac-http-1000.json' if folder == 'final' else 'client.json'))
    r = {k:v for k,v in c.items() if k!='results'}
    if (p/'http-profile.json').exists():
        records = read(p/'http-profile.json')
        spans = {}
        for name,a,b in [('asgi_ms','arrived_ns','response_done_ns'),('writer_queue_ms','route_started_ns','writer_acquired_ns'),('service_ms','writer_acquired_ns','service_done_ns')]:
            values = sorted((v[b]-v[a])/1e6 for v in records if a in v and b in v)
            spans[name] = {'count':len(values),'p50':values[math.ceil(len(values)*.5)-1],'p95':values[math.ceil(len(values)*.95)-1],'max':max(values)}
        r['server_diagnostic_spans'] = spans
    reports[folder] = r
c = reports['final']
clock = read(root/'runtime/clock-alignment.json')['selected']
start = datetime.fromisoformat(c['released_at'])+timedelta(milliseconds=clock['server_ahead_ms'])
end = start+timedelta(seconds=c['total_seconds'])
samples = [json.loads(s) for s in (root/'final/host-monitor.jsonl').read_text().splitlines()]
samples = [s for s in samples if start <= datetime.fromisoformat(s['at']) <= end and 'cpu_pct' in s]
f,l=samples[0],samples[-1]
ticks=[b-a for a,b in zip(f['cpu_ticks'],l['cpu_ticks'])]
reports['final']['host'] = {'sample_count':len(samples),'window_start':f['at'],'window_end':l['at'],'alignment_uncertainty_ms':clock['rtt_ms']/2,'cpu_pct_weighted':dict(zip(['user','nice','system','idle','iowait','irq','softirq','steal'],[100*t/sum(ticks) for t in ticks])),'api_sampled_cpu_seconds':(l['api']['ticks']-f['api']['ticks'])/100,'api_peak_rss_mib':max(s['api']['rss_bytes'] for s in samples)/2**20,'minimum_available_mib':min(s['mem_available_bytes'] for s in samples)/2**20,'tcp_delta':{k:l['tcp'][k]-f['tcp'][k] for k in f['tcp']},'vmstat_delta':{k:l['vmstat'][k]-f['vmstat'][k] for k in f['vmstat']},'scope':'Shared host. Only sample-contained counters, not exact request CPU or latency decomposition; HZ100.'}
baseline=read(root.parent/'qas01-tml-20261202/final/mac-http-1000.json')
reports['comparison']={'previous_final_p95_ms':baseline['http_latency_ms']['p95'],'current_final_p95_ms':c['http_latency_ms']['p95'],'reduction_pct':100*(1-c['http_latency_ms']['p95']/baseline['http_latency_ms']['p95']),'fresh_stock_p95_ms':reports['profile-stock']['http_latency_ms']['p95'],'fresh_stock_reduction_pct':100*(1-c['http_latency_ms']['p95']/reports['profile-stock']['http_latency_ms']['p95']),'scope':'One run each; profile-stock has ASGI profiling. Final runs use observer only. Same app, host, API1/carrier4/3s/50ms/SQLite/SSH and N/N connection limits; changed client implementation.'}
(root/'summary.json').write_text(json.dumps(reports,indent=2)+'\n')
print(json.dumps({'host':reports['final']['host'],'comparison':reports['comparison'],'profile-batched':reports['profile-batched']['server_diagnostic_spans']},indent=2))
