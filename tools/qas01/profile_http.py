"""Opt-in test-only ASGI/SQLite scheduling timings; application payloads stay intact."""

import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

from app import main

from . import observe

_request: ContextVar[dict | None] = ContextVar("qas_http_request", default=None)


class ProfiledRepository(observe.ObservedRepository):
    @contextmanager
    def write_sequence(self):
        record = _request.get()
        if record is not None:
            record["route_started_ns"] = time.perf_counter_ns()
        with super().write_sequence():
            if record is not None:
                record["writer_acquired_ns"] = time.perf_counter_ns()
            try:
                yield
            finally:
                if record is not None:
                    record["service_done_ns"] = time.perf_counter_ns()


class ProfiledApp:
    def __init__(self, app, output, expected=1000):
        self.app = app
        self.output = Path(output)
        self.expected = expected
        self.records = []

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            try:
                return await self.app(scope, receive, send)
            finally:
                if self.records:
                    self.output.write_text(json.dumps(self.records))
        if scope["type"] != "http" or not scope["path"].endswith("/return-waybills"):
            return await self.app(scope, receive, send)
        record = {
            "id": scope["path"].split("/")[-2],
            "arrived_at": datetime.now(UTC).isoformat(),
            "arrived_ns": time.perf_counter_ns(),
        }
        token = _request.set(record)

        async def timed_send(message):
            if message["type"] == "http.response.start":
                record["response_started_ns"] = time.perf_counter_ns()
                record["status"] = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                record["response_done_ns"] = time.perf_counter_ns()

        try:
            await self.app(scope, receive, timed_send)
        finally:
            _request.reset(token)
            self.records.append(record)
            if len(self.records) == self.expected:
                self.output.write_text(json.dumps(self.records))


output = os.environ.get("QAS_HTTP_PROFILE")
if output:
    # Test-only injection, matching the existing commit observer.
    main.SqlTransactionRepository = ProfiledRepository  # ty: ignore[invalid-assignment]
    app = ProfiledApp(main.app, output)
else:
    app = observe.app
