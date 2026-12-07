"""Desktop bootstrap retains original resources until their verified close."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
import devflow.bootstrap as bootstrap
from devflow.infrastructure.checkpoints.sqlite import (
    CheckpointStoreInUse, _StoreLease, open_checkpoint_store,
)
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from tests.integration import test_execution_shutdown as shutdown_fixture


@unittest.skipUnless(os.name == "nt", "Uses actual Windows desktop resources and leases")
class DesktopResourceLifetimeTests(unittest.IsolatedAsyncioTestCase):
    def startup(self):
        return {"protocol_version": 1, "launch_id": "resource_lifetime", "token": "ab" * 32,
            "supported_versions": {key: [value] for key, value in bootstrap.VERSIONS.items()},
            "required_capabilities": ["desktop.lifecycle"]}

    async def request(self, listening, method, route, body=None):
        reader, writer = await asyncio.open_connection(listening["host"], listening["port"])
        payload = b"" if body is None else json.dumps(body).encode()
        headers = (f"{method} {route} HTTP/1.1\r\nHost: {listening['host']}:{listening['port']}\r\n"
            f"Authorization: Bearer {'ab' * 32}\r\nContent-Length: {len(payload)}\r\n")
        if body is not None:
            headers += "Content-Type: application/json\r\n"
        try:
            writer.write(headers.encode() + b"\r\n" + payload)
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 10)
        finally:
            writer.close()
            await writer.wait_closed()
        head, content = response.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(b"HTTP/1.1 200 "), response)
        return json.loads(content)

    def assert_leases_held(self, directory):
        with self.assertRaises(InstanceAlreadyRunning):
            with DataDirectoryLease(directory):
                self.fail("Original directory lease was released")
        with self.assertRaises(CheckpointStoreInUse):
            lease = _StoreLease(directory / "checkpoints.sqlite3.driver.lock")
            lease.close()

    async def test_cancelled_bootstrap_keeps_original_driver_and_serves_draining_until_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            ready, retained = asyncio.Event(), {}
            original_store, original_lifecycle = bootstrap.open_checkpoint_store, bootstrap.DesktopLifecycle

            @asynccontextmanager
            async def store(path):
                async with original_store(path) as saver:
                    retained["saver"] = saver
                    yield saver

            def lifecycle(*args, **kwargs):
                value = original_lifecycle(*args, **kwargs)
                retained["lifecycle"] = value
                return value

            def listening(_stream, response, **_kwargs):
                retained["saver"].acquire_driver("original-driver")
                retained["listening"] = response
                ready.set()

            task = None
            try:
                with patch.object(bootstrap, "open_checkpoint_store", store), \
                        patch.object(bootstrap, "DesktopLifecycle", lifecycle), \
                        patch.object(bootstrap, "write_listening_pipe", listening):
                    task = asyncio.create_task(bootstrap.run_desktop(directory,
                        desktop_to_json("StartupRequest", self.startup())))
                    await asyncio.wait_for(ready.wait(), 10)
                    task.cancel()
                    async with asyncio.timeout(10):
                        while (retained["lifecycle"]._shutdown_task is None
                                or not retained["lifecycle"]._shutdown_task.done()):
                            await asyncio.sleep(0.01)
                    self.assertFalse(task.done())
                    self.assertTrue(retained["saver"].driver_active("original-driver"))
                    self.assert_leases_held(directory)
                    status = await self.request(retained["listening"], "GET", "/desktop/v1/shutdown")
                    self.assertEqual((status["phase"], status["safe_to_exit"]), ("draining", False))
                    self.assertFalse(status["drain"]["checkpoint_flushed"])
                    self.assertEqual(status["evidence_refs"], [])
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                    self.assert_leases_held(directory)
                    retained["saver"].release_driver("original-driver")
                    retry = {"protocol_version": 1, "request_id": status["request_id"], "action": "cancel_and_exit"}
                    status = await self.request(retained["listening"], "POST", "/desktop/v1/shutdown", retry)
                    async with asyncio.timeout(10):
                        while not status["safe_to_exit"]:
                            await asyncio.sleep(0.01)
                            status = await self.request(retained["listening"], "GET", "/desktop/v1/shutdown")
                    self.assertEqual(status["request_id"], retry["request_id"])
                    self.assertTrue(status["evidence_refs"])
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(asyncio.shield(task), 10)
            finally:
                if "saver" in retained and retained["saver"].driver_active("original-driver"):
                    retained["saver"].release_driver("original-driver")
                if task is not None and not task.done() and "lifecycle" in retained:
                    current = retained["lifecycle"]
                    current.request_shutdown(current._shutdown_id or "test-cleanup")
                    await current.wait_shutdown()
                    # A safe response is the production exit signal.
                    if "listening" in retained:
                        await self.request(retained["listening"], "GET", "/desktop/v1/shutdown")
                    await asyncio.gather(task, return_exceptions=True)
            with DataDirectoryLease(directory):
                async with open_checkpoint_store(directory / "checkpoints.sqlite3"):
                    pass

    async def test_failed_checkpoint_close_retains_callback_and_directory_lease(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            resources = bootstrap._DesktopResources()
            lease = DataDirectoryLease(directory).__enter__()
            resources.callback(lease.close)
            context = open_checkpoint_store(directory / "checkpoints.sqlite3")
            saver = await context.__aenter__()

            async def close_checkpoints():
                await saver.close()
                await context.__aexit__(None, None, None)

            resources.push_async_callback(close_checkpoints)
            original_close = saver.close
            failure = OSError("Original checkpoint close failed")

            async def fail_close():
                raise failure

            try:
                with patch.object(saver, "close", side_effect=fail_close):
                    with self.assertRaises(OSError) as caught:
                        await resources.close()
                self.assertIs(caught.exception, failure)
                self.assertEqual(len(resources._callbacks), 2)
                self.assert_leases_held(directory)
                saver._require_open()
                self.assertIsNone(saver._close_task)
            finally:
                with patch.object(saver, "close", original_close):
                    await resources.close()
            self.assertEqual(resources._callbacks, [])
            with DataDirectoryLease(directory):
                async with open_checkpoint_store(directory / "checkpoints.sqlite3"):
                    pass

    async def test_repeated_resource_close_cancellation_joins_original_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            resources = bootstrap._DesktopResources()
            lease = DataDirectoryLease(directory).__enter__()
            resources.callback(lease.close)
            entered, release = threading.Event(), threading.Event()
            calls = []

            def worker():
                calls.append(threading.get_ident())
                entered.set()
                if not release.wait(10):
                    raise TimeoutError("Original resource close was not released")

            async def close_worker():
                await asyncio.to_thread(worker)

            resources.push_async_callback(close_worker)
            task = asyncio.create_task(resources.close())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                original_task = resources._task
                for _ in range(3):
                    task.cancel()
                    await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertIs(resources._task, original_task)
                self.assertEqual(len(resources._callbacks), 2)
                with self.assertRaises(InstanceAlreadyRunning):
                    with DataDirectoryLease(directory):
                        self.fail("Directory lease preceded original worker retirement")
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(task), 5)
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
                await resources.close()
            self.assertEqual((len(calls), resources._callbacks), (1, []))
            with DataDirectoryLease(directory):
                pass

    async def test_original_execution_close_failure_retries_same_shutdown_identity(self):
        await shutdown_fixture.ExecutionShutdownTests.asyncSetUp(self)
        owner = self.f.build()
        lifecycle = shutdown_fixture.ExecutionShutdownTests.lifecycle(self, owner)
        lifecycle.reconcile()
        original_close = lifecycle._stop_local
        attempts = []
        failure = OSError("Original execution close failed")

        async def close():
            attempts.append("close")
            if len(attempts) == 1:
                raise failure
            return await original_close()

        with patch.object(lifecycle, "_stop_local", close):
            lifecycle.request_shutdown("same-original-exit")
            await lifecycle.wait_shutdown()
            failed_task = lifecycle._close_task
            self.assertIs(failed_task.exception(), failure)
            self.assertFalse(lifecycle.shutdown_evidence("same-original-exit").evidence_refs)
            self.assert_leases_held(self.f.root)
            self.f.saver._require_open()
            lifecycle.request_shutdown("same-original-exit")
            await lifecycle.wait_shutdown()

        evidence = lifecycle.shutdown_evidence("same-original-exit")
        self.assertIsNot(lifecycle._close_task, failed_task)
        self.assertEqual((len(attempts), self.final_closes), (2, 1))
        self.assertEqual(evidence.active_runs, ())
        self.assertTrue(evidence.evidence_refs)
        self.assertTrue(evidence.drain.checkpoint_flushed and evidence.drain.reservations_settled)
        self.assertEqual((self.f.http_requests, self.f.credential_reads), ([], []))

    async def test_original_execution_evidence_retry_does_not_repeat_completed_close(self):
        await shutdown_fixture.ExecutionShutdownTests.asyncSetUp(self)
        owner = self.f.build()
        lifecycle = shutdown_fixture.ExecutionShutdownTests.lifecycle(self, owner)
        lifecycle.reconcile()
        original_record = lifecycle._record_shutdown
        records = []

        def record(facts):
            records.append(facts)
            if len(records) == 1:
                with self.f.db.snapshot() as reader:
                    reader.execute("SELECT * FROM missing_shutdown_evidence_table").fetchall()
            return original_record(facts)

        with patch.object(lifecycle, "_record_shutdown", record):
            lifecycle.request_shutdown("same-original-exit")
            await lifecycle.wait_shutdown()
            failed_task = lifecycle._close_task
            self.assertTrue(self.f.saver._closed)
            self.assertFalse(lifecycle.shutdown_evidence("same-original-exit").evidence_refs)
            self.assertEqual(self.f.health.snapshot().status, "storage_fault")
            with self.assertRaises(InstanceAlreadyRunning):
                with DataDirectoryLease(self.f.root):
                    self.fail("Shutdown evidence is not yet durable")
            with patch.object(lifecycle, "_stop_local", side_effect=AssertionError("Original close already completed")):
                lifecycle.request_shutdown("same-original-exit")
                await lifecycle.wait_shutdown()

        evidence = lifecycle.shutdown_evidence("same-original-exit")
        self.assertIsNot(lifecycle._close_task, failed_task)
        self.assertEqual((self.final_closes, len(records)), (1, 2))
        self.assertIs(records[0], records[1])
        self.assertTrue(evidence.evidence_refs)
        self.assertEqual(evidence.active_runs, ())
        self.assertTrue(evidence.drain.checkpoint_flushed and evidence.drain.reservations_settled)
        self.assertEqual((self.f.http_requests, self.f.credential_reads), ([], []))


if __name__ == "__main__":
    unittest.main()
