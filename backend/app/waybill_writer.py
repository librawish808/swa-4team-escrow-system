"""Await SQLite write admission without blocking an executor thread per request."""

import asyncio
from collections import deque
from contextvars import copy_context


class WaybillWriter:
    def __init__(self, batch_size=64):
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self.batch_size = batch_size
        self.pending = deque()
        self.task = None
        self.closed = False

    async def submit(self, accept):
        if self.closed:
            raise RuntimeError("Waybill writer is closed")
        future = asyncio.get_running_loop().create_future()
        self.pending.append((future, copy_context(), accept))
        if self.task is None:
            self.task = asyncio.create_task(self._drain())
        return await future

    @staticmethod
    def _execute(batch):
        results = []
        for _, context, accept in batch:
            try:
                results.append((True, context.run(accept)))
            except Exception as error:  # noqa: BLE001 - re-raised by this request's future
                results.append((False, error))
        return results

    async def _drain(self):
        try:
            while self.pending:
                batch = [
                    self.pending.popleft()
                    for _ in range(min(self.batch_size, len(self.pending)))
                ]
                batch = [item for item in batch if not item[0].cancelled()]
                if not batch:
                    continue
                try:
                    results = await asyncio.to_thread(self._execute, batch)
                except Exception as error:  # noqa: BLE001 - propagate executor failure to callers
                    results = [(False, error)] * len(batch)
                for (future, _, _), result in zip(batch, results):
                    if future.done():
                        continue
                    success, value = result
                    if success:
                        future.set_result(value)
                    else:
                        future.set_exception(value)
        finally:
            self.task = None

    async def close(self):
        self.closed = True
        if self.task is not None:
            await self.task
