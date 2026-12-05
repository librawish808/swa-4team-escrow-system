"""Diagnostic wrapper around the unchanged client; do not use as final comparison."""

import argparse
import asyncio
import json
import resource
import time
from pathlib import Path

import httpx

from . import client


async def run(args):
    records = []
    original = httpx.AsyncClient.send

    async def send(self, request, *positional, **kwargs):
        if not request.url.path.endswith("/return-waybills"):
            return await original(self, request, *positional, **kwargs)
        record: dict = {
            "id": request.url.path.split("/")[-2],
            "send_ns": time.perf_counter_ns(),
            "events": [],
        }

        async def trace(event, info):
            record["events"].append((event, time.perf_counter_ns()))

        request.extensions["trace"] = trace
        try:
            return await original(self, request, *positional, **kwargs)
        finally:
            record["done_ns"] = time.perf_counter_ns()
            records.append(record)

    httpx.AsyncClient.send = send
    started = time.perf_counter()
    before = resource.getrusage(resource.RUSAGE_SELF)
    try:
        await client.run(args)
    finally:
        httpx.AsyncClient.send = original
        after = resource.getrusage(resource.RUSAGE_SELF)
        Path(args.trace_output).write_text(
            json.dumps(
                {
                    "wall_seconds": time.perf_counter() - started,
                    "client_cpu_seconds": after.ru_utime
                    + after.ru_stime
                    - before.ru_utime
                    - before.ru_stime,
                    "records": records,
                }
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--trace-output", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18081")
    asyncio.run(run(parser.parse_args()))
