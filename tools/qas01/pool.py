"""Load-client pool optimized for retaining every permitted HTTP connection."""

import select
import time

import httpcore
import httpx
from httpcore._async.connection import AsyncHTTPConnection
from httpcore._async.http11 import AsyncHTTP11Connection


def expired_connections(connections):
    """Check HTTP/1.1 idle socket readiness in one poll, without awaiting."""
    pending = []
    expired = set()
    poller = select.poll()
    for connection in connections:
        inner = (
            connection._connection
            if isinstance(connection, AsyncHTTPConnection)
            else None
        )
        if isinstance(inner, AsyncHTTP11Connection):
            if not inner.is_idle():
                continue
            socket = inner._network_stream.get_extra_info("socket")
            if socket is not None and socket.fileno() >= 0:
                fd = socket.fileno()
                poller.register(fd, select.POLLIN)
                pending.append((connection, inner._expire_at, fd))
                continue
        if connection.has_expired():
            expired.add(connection)
    readable = {fd for fd, _ in poller.poll(0)}
    now = time.monotonic()
    expired.update(
        connection
        for connection, expires, fd in pending
        if fd in readable or (expires is not None and now > expires)
    )
    return expired


class RetainedConnectionPool(httpcore.AsyncConnectionPool):
    def _assign_requests_to_connections(self):
        if self._max_keepalive_connections != self._max_connections:
            return super()._assign_requests_to_connections()

        # When every allowed connection may be retained, idle-count pruning
        # cannot occur. Prune closed/expired connections once instead of recounting
        # the entire pool for each idle connection on every response close.
        live = []
        closing = []
        expired = expired_connections(self._connections)
        for connection in self._connections:
            if connection.is_closed():
                continue
            if connection in expired:
                closing.append(connection)
            else:
                live.append(connection)
        self._connections[:] = live

        for request in self._requests:
            if not request.is_queued():
                continue
            origin = request.request.url.origin
            connection = next(
                (
                    c
                    for c in self._connections
                    if c.can_handle_request(origin) and c.is_available()
                ),
                None,
            )
            if connection is None:
                if len(self._connections) == self._max_connections:
                    idle = next((c for c in self._connections if c.is_idle()), None)
                    if idle is not None:
                        self._connections.remove(idle)
                        closing.append(idle)
                if len(self._connections) < self._max_connections:
                    connection = self.create_connection(origin)
                    self._connections.append(connection)
            if connection is not None:
                request.assign_to_connection(connection)
        return closing


class RetainedTransport(httpx.AsyncHTTPTransport):
    def __init__(self, limits):
        if (httpx.__version__, httpcore.__version__) != ("0.28.1", "1.0.9"):
            raise RuntimeError(
                "Retained pool requires HTTPX 0.28.1 / HTTPcore 1.0.9; use --pool stock"
            )
        super().__init__(limits=limits, trust_env=False)
        original_pool = self._pool
        assert isinstance(original_pool, httpcore.AsyncConnectionPool)
        self._pool = RetainedConnectionPool(
            ssl_context=original_pool._ssl_context,
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            retries=0,
        )
