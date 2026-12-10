"""The diagnostic must not attribute another thread's work to its caller."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest

from tests.agent.r1b_attribution import Attribution


class AttributionTests(unittest.IsolatedAsyncioTestCase):
    def test_thread_stacks_and_exclusive_accounting(self):
        attribution = Attribution()
        barrier = Barrier(2)

        @attribution.wrap
        def child():
            barrier.wait(timeout=5)
            raise ValueError("test")

        @attribution.wrap
        def parent():
            with self.assertRaisesRegex(ValueError, "test"):
                child()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(parent) for _ in range(2)]
            for future in futures:
                future.result(timeout=10)
        rows = attribution.report()["sync"]
        self.assertEqual(len({row["thread"] for row in rows}), 2)
        for row in rows:
            self.assertEqual(row["calls"], 1)
            self.assertGreaterEqual(row["exclusive_wall"], 0)
            if row["name"].endswith("parent"):
                self.assertEqual(row["parent"], "<sync-root>")
                child_row = next(item for item in rows if item["thread"] == row["thread"] and item["name"].endswith("child"))
                self.assertAlmostEqual(row["exclusive_wall"] + child_row["wall"], row["wall"])
            else:
                self.assertTrue(row["parent"].endswith("parent"))

    async def test_async_spans_count_invocations_not_resumptions(self):
        attribution = Attribution()

        @attribution.wrap
        async def action():
            for _ in range(5):
                await asyncio.sleep(0)

        await asyncio.gather(action(), action())
        report = attribution.report()
        self.assertEqual(report["sync"], [])
        self.assertEqual(len(report["async"]), 2)
        self.assertTrue(all(row["end"] >= row["start"] for row in report["async"]))
