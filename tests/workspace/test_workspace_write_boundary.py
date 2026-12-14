"""Failure-safe checkpoint bracketing shared by write tool adapters."""

import asyncio
import unittest

from devflow.application.workspace_protection.write_boundary import protected_workspace_write


class _Protection:
    def __init__(self, fail_before: bool = False, fail_after: bool = False) -> None:
        self.calls: list[tuple[str, str, tuple[str, ...] | None]] = []
        self.fail_before, self.fail_after = fail_before, fail_after

    def before(self, run_id: str, call_id: str, paths: tuple[str, ...]) -> None:
        self.calls.append(("before", call_id, paths))
        if self.fail_before:
            raise RuntimeError("before checkpoint failed")

    def after(self, run_id: str, call_id: str) -> None:
        self.calls.append(("after", call_id, None))
        if self.fail_after:
            raise RuntimeError("after checkpoint failed")


class WorkspaceWriteBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_and_exception_always_record_after(self):
        for failure in (None, RuntimeError("tool failed"), ValueError("result unknown")):
            protection = _Protection()
            with self.subTest(failure=failure):
                if failure is None:
                    with protected_workspace_write(protection, "run", "call", ("src/a.py",)):
                        await asyncio.sleep(0)
                else:
                    with self.assertRaises(type(failure)):
                        with protected_workspace_write(protection, "run", "call", ("src/a.py",)):
                            raise failure
                self.assertEqual([call[0] for call in protection.calls], ["before", "after"])

    async def test_cancellation_records_after(self):
        protection = _Protection()
        started = asyncio.Event()

        async def execute() -> None:
            with protected_workspace_write(protection, "run", "call", ("src/a.py",)):
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(execute())
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual([call[0] for call in protection.calls], ["before", "after"])

    async def test_failed_before_blocks_tool_and_does_not_record_after(self):
        protection = _Protection(fail_before=True)
        started = False
        with self.assertRaisesRegex(RuntimeError, "before checkpoint failed"):
            with protected_workspace_write(protection, "run", "call", ("src/a.py",)):
                started = True
        self.assertFalse(started)
        self.assertEqual([call[0] for call in protection.calls], ["before"])

    async def test_failed_after_propagates(self):
        protection = _Protection(fail_after=True)
        with self.assertRaisesRegex(RuntimeError, "after checkpoint failed"):
            with protected_workspace_write(protection, "run", "call", ("src/a.py",)):
                pass
        self.assertEqual([call[0] for call in protection.calls], ["before", "after"])

    async def test_absent_protection_is_a_noop(self):
        with protected_workspace_write(None, "run", "call", ("src/a.py",)):
            await asyncio.sleep(0)


if __name__ == "__main__":
    unittest.main()
