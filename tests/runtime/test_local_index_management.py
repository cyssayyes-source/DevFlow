"""Private persisted settings and pinned provisioning; all HTTP is local fixtures."""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import tempfile
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.private_directory import create_private_directory
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.local_index_download import DownloadResponse, LocalIndexDownloader, _safe_url
from devflow.runtime.local_index_management import LocalIndexManagement, LocalIndexReceiptReader
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.common.errors import StorageError
from devflow.tools.executor import ExecutionControl
from devflow.tools.local_embeddings import model_manifest
from devflow.tools.validation import canonical_bytes, digest
from tests.runtime import test_local_index_service as fixtures


class FixtureTransport:
    def __init__(self, content):
        self.content = content
        self.calls = []
        self.wrong_size = False
        self.no_size = False

    @contextmanager
    def __call__(self, url, timeout):
        self.calls.append((url, timeout))
        name = url.rsplit("/", 1)[1].split("?", 1)[0]
        raw = self.content[name]
        yield DownloadResponse(BytesIO(raw), None if self.no_size else len(raw) + int(self.wrong_size))


class DownloadPolicyTests(unittest.TestCase):
    def test_download_url_policy_rejects_nonpinned_origins_credentials_and_ports(self):
        for url in ("http://huggingface.co/file", "https://example.com/file", "https://127.0.0.1/file",
                "https://user@huggingface.co/file", "https://huggingface.co:444/file"):
            with self.subTest(url=url):
                with self.assertRaises(ContractError):
                    _safe_url(url)


@unittest.skipUnless(os.name == "nt", "Persists settings in a Windows private directory")
class LocalIndexManagementTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.db))
        self.service = LocalIndexService(self.db, self.store)
        self.manifest = deepcopy(model_manifest())
        self.content = {name: ("local-fixture:" + name).encode() for name in self.manifest["files"]}
        self.manifest["files"] = {name: [len(raw), sha256(raw).hexdigest()] for name, raw in self.content.items()}
        self.patching = patch("devflow.runtime.local_index_download.model_manifest", return_value=self.manifest)
        self.patching.start()
        self.addCleanup(self.patching.stop)
        self.engine_manifest = patch("devflow.tools.local_embeddings.model_manifest", return_value=self.manifest)
        self.engine_manifest.start()
        self.addCleanup(self.engine_manifest.stop)
        self.transport = FixtureTransport(self.content)
        self.directory = self.root / "local-index"
        self.held = 0

        def held():
            self.held += 1

        self.require_held = held
        self.downloader = LocalIndexDownloader(self.directory, require_held=held, transport=self.transport)
        self.management = LocalIndexManagement(self.service, self.directory,
            require_held=held, downloader=self.downloader)
        self.control = ExecutionControl(monotonic() + 30, lambda: False)

    def final(self):
        return self.directory / ("model-" + self.manifest["revision"])

    def stages(self):
        return list(self.directory.glob("download-*"))

    async def test_default_off_and_unconfirmed_never_open_network_or_create_settings(self):
        status = self.management.status()
        self.assertEqual((status["enabled"], status["model_ready"], status["model_selected"]), (False, False, False))
        with self.assertRaises(ContractError) as error:
            await self.management.download(confirmed=False, control=self.control)
        self.assertEqual(error.exception.code, "INDEX_DOWNLOAD_CONFIRMATION_REQUIRED")
        self.assertEqual(self.transport.calls, [])
        self.assertFalse((self.directory / "settings.json").exists())

    async def test_exact_pinned_download_atomic_publish_progress_and_offline_reopen(self):
        status = await self.management.download(confirmed=True, control=self.control, expected_revision=0)
        self.assertFalse(status["enabled"])
        self.assertFalse(status["model_ready"])
        self.assertTrue(status["model_selected"])
        self.assertEqual((status["download"]["phase"], status["download"]["received_bytes"]),
            ("ready", sum(len(raw) for raw in self.content.values())))
        self.assertEqual(len(self.transport.calls), 6)
        for url, timeout in self.transport.calls:
            self.assertTrue(url.startswith("https://huggingface.co/" + self.manifest["repository"]
                + "/resolve/" + self.manifest["revision"] + "/"))
            self.assertLessEqual(timeout, 10)
        self.assertEqual(self.stages(), [])
        self.assertEqual({name: (self.final() / name).read_bytes() for name in self.content}, self.content)
        persisted = loads((self.directory / "settings.json").read_bytes())
        self.assertEqual(persisted["model_path"], str(self.final()))
        self.assertNotIn(str(self.directory), str(status))
        with patch.object(self.downloader, "download", side_effect=AssertionError("No startup download")):
            recovered = LocalIndexManagement(LocalIndexService(self.db, self.store), self.directory,
                require_held=self.require_held, downloader=self.downloader)
        self.assertEqual((recovered.status()["enabled"], recovered.status()["model_selected"]), (False, True))
        self.assertEqual(len(self.transport.calls), 6)

    async def test_existing_verified_model_retry_is_offline_and_never_overwrites_files(self):
        await self.management.download(confirmed=True, control=self.control)
        before = {name: (self.final() / name).stat().st_mtime_ns for name in self.content}
        await self.management.download(confirmed=True, control=self.control)
        self.assertEqual(len(self.transport.calls), 6)
        self.assertEqual({name: (self.final() / name).stat().st_mtime_ns for name in self.content}, before)

    async def test_digest_size_or_oversize_failure_has_no_partial_model_or_selection(self):
        first = next(iter(self.content))
        for mode in ("digest", "header-size", "oversize"):
            with self.subTest(mode=mode):
                original = self.content[first]
                self.content[first] = (b"X" * len(original) if mode == "digest" else
                    original + b"X" if mode == "oversize" else original)
                self.transport.wrong_size = mode == "header-size"
                self.transport.no_size = mode == "oversize"
                with self.assertRaises(ContractError):
                    await self.management.download(confirmed=True, control=self.control)
                self.content[first] = original
                self.assertEqual(self.stages(), [])
                self.assertFalse(self.final().exists())
                self.assertFalse(self.management.status()["model_selected"])
                self.assertEqual(self.management.status()["download"]["phase"], "failed")

    async def test_cancel_joins_original_blocked_reader_and_removes_only_own_stage(self):
        entered, release = Event(), Event()
        content = self.content

        class Blocked(BytesIO):
            def read(self, size=-1):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Original HTTP fixture was not released")
                return super().read(size)

        @contextmanager
        def blocked(url, timeout):
            name = url.rsplit("/", 1)[1].split("?", 1)[0]
            yield DownloadResponse(Blocked(content[name]), len(content[name]))

        self.downloader._transport = blocked
        task = asyncio.create_task(self.management.download(confirmed=True, control=self.control))
        async with asyncio.timeout(5):
            while not entered.is_set():
                await asyncio.sleep(.01)
        task.cancel()
        await asyncio.sleep(.02)
        self.assertFalse(task.done())
        with self.assertRaises(AdmissionDenied):
            self.management.set_enabled(True)
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.stages(), [])
        self.assertFalse(self.final().exists())
        self.assertEqual(self.management.status()["download"]["phase"], "cancelled")
        self.assertFalse(self.management.status()["model_selected"])

    async def test_existing_foreign_data_is_not_overwritten_or_removed(self):
        create_private_directory(self.final())
        marker = self.final() / "existing-user-data.txt"
        marker.write_bytes(b"preserve")
        with self.assertRaises((ContractError, OSError)):
            await self.management.download(confirmed=True, control=self.control)
        self.assertEqual(marker.read_bytes(), b"preserve")
        self.assertEqual(self.transport.calls, [])

    async def test_native_selection_is_verified_persisted_without_enabling_or_network(self):
        await self.management.download(confirmed=True, control=self.control)
        selected = self.management.select_model(str(self.final() / "model_optimized.onnx"),
            control=self.control, expected_revision=1)
        self.assertFalse(selected["enabled"])
        self.assertEqual(len(self.transport.calls), 6)
        before = (self.directory / "settings.json").read_bytes()
        for path in ("relative/model", "https://example.invalid/model", str(self.final() / "config.json")):
            with self.subTest(path=path):
                with self.assertRaises((ContractError, OSError)):
                    self.management.select_model(path, control=self.control)
        self.assertEqual((self.directory / "settings.json").read_bytes(), before)

    def test_enable_intent_is_persisted_but_not_model_or_run_authorization(self):
        status = self.management.set_enabled(True, expected_revision=0)
        self.assertEqual((status["enabled"], status["model_ready"]), (True, False))
        self.assertEqual(status["model_error_code"], "INDEX_MODEL_NOT_READY")
        with self.assertRaises(AdmissionDenied):
            self.management.set_enabled(False, expected_revision=0)
        with self.db.snapshot() as reader:
            for table in ("runs", "workspace_claims", "tool_calls", "model_attempts"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(self.transport.calls, [])

    def test_original_crash_stage_cleanup_is_offline_and_does_not_touch_unknown_content(self):
        stage = self.directory / ("download-" + "a" * 32)
        create_private_directory(stage)
        (stage / "config.json").write_bytes(b"incomplete")
        self.downloader.recover()
        self.assertFalse(stage.exists())
        foreign = self.directory / "ordinary-user-data"
        foreign.mkdir()
        (foreign / "keep.txt").write_bytes(b"preserve")
        self.downloader.recover()
        self.assertTrue((foreign / "keep.txt").exists())
        self.assertEqual(self.transport.calls, [])

    def test_failed_atomic_settings_replace_preserves_original_committed_setting(self):
        self.management.set_enabled(True, expected_revision=0)
        before = (self.directory / "settings.json").read_bytes()
        with patch("devflow.runtime.local_index_management.os.replace", side_effect=OSError("fixture replace failure")):
            with self.assertRaises(OSError):
                self.management.set_enabled(False, expected_revision=1)
        self.assertEqual((self.directory / "settings.json").read_bytes(), before)
        self.assertTrue(self.management.status()["enabled"])
        self.assertEqual(list(self.directory.glob("settings-*.tmp")), [])

    def test_corrupt_persisted_settings_fail_closed(self):
        (self.directory / "settings.json").write_bytes(b'{"enabled":true,"enabled":false}')
        with self.assertRaises(StorageError):
            LocalIndexManagement(LocalIndexService(self.db, self.store), self.directory,
                require_held=self.require_held, downloader=self.downloader)


class LocalIndexReceiptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        original = fixtures.LocalIndexServiceTests("test_default_disabled_never_touches_model_or_sources")
        original.addCleanup = self.addCleanup
        original.setUp()
        self.original = original

    async def receipt(self, *, adopted=True, registered=True):
        original = self.original
        original.configure()
        prepared = await original.prepare()
        with original.db.snapshot() as reader:
            tool = loads(reader.execute("SELECT tool_ref FROM tool_definitions ORDER BY tool_id LIMIT 1").fetchone()[0])
        request = {"operation": "observe", "observation_profile": "local-index-build-v1",
            "tool": tool, "call_id": prepared.record.call_id, "identity": asdict(original.identity),
            "arguments": {"scope": ".", "paths": ["one.py", "two.py"], "max_files": 2}}
        data = original.store.publish_raw(original.identity.run_id,
            canonical_bytes({"data": {"index": asdict(prepared.record)}, "error_code": None}))
        source = original.store.publish_raw(original.identity.run_id, b"original-receipt-source-fixture")
        result = {"kind": "completed", "outcome": "succeeded", "call_id": prepared.record.call_id,
            "tool": tool, "data_ref": asdict(data.reference)}
        registry = SqliteArtifactRegistry(original.db)
        with original.db.transaction() as tx:
            if registered:
                original.service.register(tx, prepared, recheck=lambda current: None, created_at=fixtures.NOW)
            registry.register(tx, data, kind="tool_data", created_at=fixtures.NOW)
            registry.register(tx, source, kind="fixture_source", created_at=fixtures.NOW)
            # Terminal source fixture only. Gateway prepare/reserve/claim remains
            # root's assembly test, not an authority claim of this reader test.
            tx.execute("INSERT INTO tool_calls (id,run_id,execution_epoch,worker_id,request_hash,request,tool_id,tool_version,"
                "tool_ref,operation,based_input_seq,context_revision,arguments_artifact_id,source_artifact_id,"
                "status,result,adopted,created_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?,'observe',0,0,?,?,'succeeded',?,?,?,?)",
                (prepared.record.call_id, original.identity.run_id, original.identity.execution_epoch, "worker-fixture",
                    digest(request), canonical_bytes(request).decode(), tool["tool_id"], tool["version"], canonical_bytes(tool).decode(),
                    source.reference.artifact_id, source.reference.artifact_id, canonical_bytes(result).decode(),
                    int(adopted), fixtures.NOW, fixtures.NOW))
            tx.commit()
        return LocalIndexReceiptReader(original.db, original.service, tool), prepared.record

    async def test_only_original_adopted_registered_receipt_is_lazily_consumed(self):
        reader, expected = await self.receipt()
        checked = []
        provider = reader.context_provider(lambda identity: self.original.index_workspace,
            authorize=lambda identity: checked.append(identity))
        with patch.object(reader, "latest", side_effect=AssertionError("No index read for context/symbols")):
            context = provider(self.original.identity)
        self.assertIsNone(context.record)
        self.assertEqual(context.current_record(), expected)
        self.assertEqual(checked, [self.original.identity] * 3)

    async def test_nonadopted_receipt_is_not_an_index_selector(self):
        reader, _ = await self.receipt(adopted=False)
        self.assertIsNone(reader.latest(self.original.identity, self.original.index_workspace, authorize=lambda: None))

    async def test_foreign_workspace_or_missing_registered_artifacts_refuse(self):
        reader, _ = await self.receipt(registered=False)
        with self.assertRaises(ArtifactAccessDenied):
            reader.latest(self.original.identity, self.original.index_workspace, authorize=lambda: None)

    async def test_original_workspace_manifest_mismatch_is_a_storage_fault(self):
        reader, _ = await self.receipt()
        foreign = replace(self.original.index_workspace, execution_workspace_sha256="9" * 64)
        with self.assertRaises(StorageError):
            reader.latest(self.original.identity, foreign, authorize=lambda: None)


def actual_suite():
    """Existing verified local files only; never invoke a download transport."""
    class ActualLocalModelManagementTests(LocalIndexManagementTests):
        async def test_native_model_choice_enable_disable_and_offline_restore(self):
            self.patching.stop()
            self.engine_manifest.stop()
            selected = self.management.select_model(os.environ["DEVFLOW_TEST_MODEL_PATH"], control=self.control)
            self.assertEqual((selected["enabled"], selected["model_ready"], selected["model_selected"]), (False, False, True))
            enabled = self.management.set_enabled(True, expected_revision=1)
            self.assertTrue(enabled["model_ready"])
            restored = LocalIndexManagement(LocalIndexService(self.db, self.store), self.directory,
                require_held=self.require_held, downloader=self.downloader)
            self.assertTrue(restored.status()["model_ready"])
            self.assertFalse(restored.set_enabled(False, expected_revision=2)["model_ready"])
            self.assertEqual(self.transport.calls, [])
    return unittest.TestSuite([ActualLocalModelManagementTests("test_native_model_choice_enable_disable_and_offline_restore")])
