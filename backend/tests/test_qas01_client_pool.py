"""Lock stock scheduling semantics before optimizing the load-generator pool."""

import asyncio
import random
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpcore
import httpx
from httpcore._async.connection import AsyncHTTPConnection
from httpcore._async.connection_pool import AsyncPoolRequest
from httpcore._async.http11 import AsyncHTTP11Connection, HTTPConnectionState

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.qas01.pool import (
    RetainedConnectionPool,
    RetainedTransport,
    expired_connections,
)


class Connection:
    def __init__(self, name, origin, *, state="active", available=False):
        self.name, self.origin = name, origin
        self.state, self.available = state, available
        self.idle_calls = 0

    def is_closed(self):
        return self.state == "closed"

    def has_expired(self):
        return self.state == "expired"

    def is_idle(self):
        self.idle_calls += 1
        return self.state == "idle"

    def can_handle_request(self, origin):
        return self.origin == origin

    def is_available(self):
        return self.available


class ClientPoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_batched_socket_checks_detect_disconnect_expiry_and_reuse(self):
        origin = httpcore.URL("http://a.test").origin
        pairs = [socket.socketpair() for _ in range(4)]

        class Stream:
            def __init__(self, sock):
                self.sock = sock

            def get_extra_info(self, name):
                if name == "socket":
                    return self.sock
                raise AssertionError("per-socket readability syscall was used")

        connections = []
        try:
            for index, (sock, _) in enumerate(pairs):
                outer = AsyncHTTPConnection(origin)
                inner = AsyncHTTP11Connection(origin, Stream(sock))
                inner._state = HTTPConnectionState.IDLE
                inner._expire_at = time.monotonic() + 60
                outer._connection = inner
                connections.append(outer)
            pairs[0][1].close()  # EOF from the server.
            connections[1]._connection._expire_at = time.monotonic() - 1
            connections[3]._connection._state = HTTPConnectionState.ACTIVE
            pairs[3][1].send(b"response in flight")
            self.assertEqual(expired_connections(connections), set(connections[:2]))
        finally:
            for pair in pairs:
                for sock in pair:
                    sock.close()

    async def test_assignments_closure_order_and_retention_match_stock(self):
        rng = random.Random(20261202)
        origins = [
            httpcore.URL("http://a.test").origin,
            httpcore.URL("http://b.test").origin,
        ]
        for _ in range(250):
            maximum = rng.randint(1, 10)
            keepalive = rng.choice([0, maximum // 2, maximum])
            descriptions = [
                (
                    str(i),
                    rng.choice(origins),
                    rng.choice(["active", "idle", "closed", "expired"]),
                    rng.choice([False, True]),
                )
                for i in range(rng.randint(0, maximum))
            ]
            requests = [rng.choice(origins) for _ in range(rng.randint(0, 12))]
            outcomes = []
            for cls in [httpcore.AsyncConnectionPool, RetainedConnectionPool]:
                pool = cls(max_connections=maximum, max_keepalive_connections=keepalive)
                pool._connections = [
                    Connection(n, o, state=s, available=a)
                    for n, o, s, a in descriptions
                ]
                pool._requests = [
                    AsyncPoolRequest(
                        httpcore.Request(
                            "GET",
                            "http://a.test" if o == origins[0] else "http://b.test",
                        )
                    )
                    for o in requests
                ]
                created = []

                def create(origin, created=created):
                    connection = Connection(f"new-{len(created)}", origin)
                    created.append(connection)
                    return connection

                pool.create_connection = create
                closing = pool._assign_requests_to_connections()
                outcomes.append(
                    (
                        [c.name for c in pool._connections],
                        [c.name for c in closing],
                        [
                            r.connection.name if r.connection else None
                            for r in pool._requests
                        ],
                    )
                )
            self.assertEqual(*outcomes)

    async def test_retaining_1000_connections_avoids_nested_idle_scans(self):
        pool = RetainedConnectionPool(
            max_connections=1000, max_keepalive_connections=1000
        )
        pool._connections = [
            Connection(str(i), None, state="idle") for i in range(1000)
        ]
        self.assertEqual(pool._assign_requests_to_connections(), [])
        self.assertEqual(len(pool.connections), 1000)
        self.assertLessEqual(sum(c.idle_calls for c in pool.connections), 2000)

    async def test_real_tcp_reuses_connections_and_recovers_after_cancellation(self):
        held = asyncio.Event()
        connections = set()
        peers = set()

        async def serve(reader, writer):
            connections.add(writer)
            try:
                while True:
                    head = await reader.readuntil(b"\r\n\r\n")
                    peers.add(writer.get_extra_info("peername"))
                    if b"GET /hold " in head:
                        held.set()
                        await reader.read()
                        break
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                    await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                writer.close()
                await writer.wait_closed()
                connections.discard(writer)

        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            limits = httpx.Limits(max_connections=32, max_keepalive_connections=32)
            transport = RetainedTransport(limits)
            self.assertEqual(
                (
                    transport._pool._max_connections,
                    transport._pool._max_keepalive_connections,
                    transport._pool._retries,
                ),
                (32, 32, 0),
            )
            async with httpx.AsyncClient(
                transport=transport,
                trust_env=False,
                base_url=f"http://127.0.0.1:{port}",
            ) as client:
                first = await asyncio.gather(*(client.get("/") for _ in range(32)))
                self.assertTrue(
                    all(r.status_code == 200 and r.text == "ok" for r in first)
                )
                initial = set(peers)
                second = await asyncio.gather(*(client.get("/") for _ in range(32)))
                self.assertEqual(peers, initial)
                self.assertTrue(all(r.text == "ok" for r in second))
                task = asyncio.create_task(client.get("/hold"))
                await asyncio.wait_for(held.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual((await client.get("/")).text, "ok")
        self.assertFalse(connections)

    async def test_version_change_requires_explicit_revalidation(self):
        with (
            patch.object(httpcore, "__version__", "unknown"),
            self.assertRaisesRegex(RuntimeError, "use --pool stock"),
        ):
            RetainedTransport(
                httpx.Limits(max_connections=1000, max_keepalive_connections=1000)
            )
