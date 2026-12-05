"""Run on the Mac: one barrier releases N distinct HTTP requests, without retries."""

import argparse
import asyncio
import json
import platform
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

if __package__:
    from .pool import RetainedTransport
else:
    from pool import RetainedTransport


def percentile(values, p):
    import math

    return (
        sorted(values)[max(0, math.ceil(len(values) * p / 100) - 1)] if values else None
    )


async def run(args):
    fixture = json.loads(Path(args.fixture).read_text())
    gate = asyncio.Event()
    ready = 0
    inflight = peak = 0
    results = []
    keepalive = getattr(args, "keepalive_connections", None)
    keepalive = len(fixture["ids"]) if keepalive is None else keepalive
    limits = httpx.Limits(
        max_connections=len(fixture["ids"]), max_keepalive_connections=keepalive
    )
    pool_kind = getattr(args, "pool", "stock")
    transport = RetainedTransport(limits) if pool_kind == "retained" else None
    async with httpx.AsyncClient(
        base_url=args.url,
        limits=limits,
        transport=transport,
        timeout=120,
        trust_env=False,
    ) as client:
        # Verify reachability before releasing the burst.
        (await client.get("/")).raise_for_status()

        async def request(index, transaction_id):
            nonlocal ready, inflight, peak
            ready += 1
            await gate.wait()
            started = time.perf_counter()
            inflight += 1
            peak = max(peak, inflight)
            try:
                response = await client.post(
                    f"/api/transactions/{transaction_id}/return-waybills",
                    json={
                        "actor_id": "buyer-demo",
                        "request_id": f"load-{index}",
                        "waybill_no": "VALID-001",
                    },
                )
                result = {"id": transaction_id, "status": response.status_code}
                try:
                    result["body"] = response.json()
                except ValueError:
                    result["body_text"] = response.text[:2000]
            except Exception as exc:  # noqa: BLE001 - retain every failed request in the load report
                result = {"id": transaction_id, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                inflight -= 1
            result.update(
                start_offset_ms=(started - released) * 1000,
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )
            results.append(result)

        tasks = [
            asyncio.create_task(request(i, tx)) for i, tx in enumerate(fixture["ids"])
        ]
        while ready < len(tasks):
            await asyncio.sleep(0)
        released_at = datetime.now(UTC).isoformat()
        released = time.perf_counter()
        gate.set()
        await asyncio.gather(*tasks)
        total = time.perf_counter() - released
    latencies = [r["elapsed_ms"] for r in results]
    report = {
        "client_platform": platform.platform(),
        "httpx_version": httpx.__version__,
        "transport": "HTTP/1.1 over SSH local port forwarding",
        "url": args.url,
        "released_at": released_at,
        "server_deadline": fixture["deadline"],
        "requests": len(tasks),
        "peak_client_inflight": peak,
        "max_connections": len(fixture["ids"]),
        "max_keepalive_connections": keepalive,
        "pool_implementation": pool_kind,
        "launch_spread_ms": max(r["start_offset_ms"] for r in results),
        "total_seconds": total,
        "throughput_rps": len(tasks) / total,
        "statuses": dict(Counter(str(r.get("status", "error")) for r in results)),
        "http_latency_ms": {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
            "p99": percentile(latencies, 99),
            "max": max(latencies),
        },
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18081")
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--pool",
        choices=["stock", "retained"],
        default="stock",
        help="retained avoids nested idle scans while preserving the N/N connection limits",
    )
    parser.add_argument(
        "--keepalive-connections",
        type=int,
        default=None,
        help="Idle connection limit; omit to reproduce the original N-keepalive run",
    )
    asyncio.run(run(parser.parse_args()))
