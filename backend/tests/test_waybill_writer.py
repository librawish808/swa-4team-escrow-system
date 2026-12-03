import asyncio
import unittest
from contextvars import ContextVar
from threading import Event

from app.waybill_writer import WaybillWriter


class WaybillWriterTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_success_failure_and_contexts_stay_per_request(self):
        writer = WaybillWriter(batch_size=4)
        request_id = ContextVar("test_request")

        def execute():
            value = request_id.get()
            if value == 3:
                raise ValueError("three")
            return value

        async def submit(i):
            token = request_id.set(i)
            try:
                return await writer.submit(execute)
            finally:
                request_id.reset(token)

        results = await asyncio.gather(
            *(submit(i) for i in range(12)), return_exceptions=True
        )
        self.assertIsInstance(results[3], ValueError)
        self.assertEqual(
            [r for r in results if not isinstance(r, Exception)],
            [i for i in range(12) if i != 3],
        )
        await writer.close()
        with self.assertRaises(RuntimeError):
            await writer.submit(lambda: None)

    async def test_cancelled_waiter_does_not_stall_other_writes_and_close_drains(self):
        writer = WaybillWriter(batch_size=1)
        entered, release = Event(), Event()

        def first():
            entered.set()
            if not release.wait(timeout=2):
                raise RuntimeError("release timeout")
            return 1

        first_task = asyncio.create_task(writer.submit(first))
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        cancelled = asyncio.create_task(writer.submit(lambda: 2))
        third = asyncio.create_task(writer.submit(lambda: 3))
        await asyncio.sleep(0)
        cancelled.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cancelled
        close = asyncio.create_task(writer.close())
        await asyncio.sleep(0)
        self.assertFalse(close.done())
        release.set()
        await asyncio.wait_for(close, timeout=2)
        self.assertEqual(await first_task, 1)
        self.assertEqual(await third, 3)


if __name__ == "__main__":
    unittest.main()
