"""Material is operation-local; authority and filesystem boundaries remain live."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import os
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from tests.runtime import test_sources_v2 as source_support
from tests.runtime import test_replay_sources as replay_support


class ContextMaterializationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.f = source_support.GenericSourceTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        self.prepared = f.build()
        self.dispatch = f.dispatches[self.prepared.assembly_sha256]

    def build(self, callback=None):
        f = self.f
        return f.sources.build_context(f.run["id"], dispatch=self.dispatch, response_refs=(),
                                      build=callback or (lambda tools, replay: self.prepared), server_now=f.now,
                                      clock=lambda: f.now)

    def test_publication_reuses_readonly_bytes_and_preserves_exact_measurement(self):
        f = self.f
        original = f.sources.prepare_context(f.run["id"], self.prepared, dispatch=self.dispatch)

        def build(tools, replay):
            self.assertTrue(tools)
            self.assertFalse(replay)
            with self.assertRaises(TypeError):
                tools["forged"] = b"not loaded"
            with self.assertRaises(TypeError):
                replay["forged"] = b"not loaded"
            return self.prepared

        with patch.object(f.sources, "load_model_material", side_effect=AssertionError("No second read")), \
                patch.object(f.sources, "load_tool_material", wraps=f.sources.load_tool_material) as material:
            current = self.build(build)
        self.assertEqual(material.call_count, 1)
        self.assertEqual(current.prepared, original.prepared)
        with f.db.transaction() as tx:
            f.sources.register_context(tx, f.identity, current, server_now=f.now)
            tx.commit()

    def test_publication_refreshes_server_time_after_build(self):
        now = self.f.now

        def build(tools, replay):
            nonlocal now
            now += timedelta(seconds=10)
            return self.prepared

        with patch.object(self.f.sources, "_guard", wraps=self.f.sources._guard) as guard:
            self.f.sources.build_context(self.f.run["id"], dispatch=self.dispatch, response_refs=(),
                build=build, server_now=self.f.now, clock=lambda: now)
        self.assertEqual(guard.call_count, 1)
        self.assertEqual(guard.call_args.args[4], self.f.now + timedelta(seconds=10))

    def test_source_expiring_during_build_rejects_before_publication(self):
        f = source_support.GenericSourceTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        expiry = f.now + timedelta(seconds=1)
        source = f.sources.acquire(f.run["id"], f.trigger_id, kind="trigger",
                                  expires_at=expiry.isoformat(), server_now=f.now)
        prepared = f.build(source=source)
        with patch.object(f.store, "publish_raw", side_effect=AssertionError("No expired publication")), \
                self.assertRaisesRegex(AdmissionDenied, "SOURCE_EXPIRED"):
            f.sources.build_context(f.run["id"], dispatch=f.dispatches[prepared.assembly_sha256],
                response_refs=(), build=lambda tools, replay: prepared, server_now=f.now, clock=lambda: expiry)

    def test_tool_revocation_during_build_rejects_before_publication(self):
        def revoke(tools, replay):
            self.f.revoke()
            return self.prepared

        with patch.object(self.f.store, "publish_raw", side_effect=AssertionError("No revoked publication")), \
                self.assertRaises(AdmissionDenied):
            self.build(revoke)

    def test_source_revocation_during_build_rejects_before_publication(self):
        f = self.f

        def revoke(tools, replay):
            with f.db.transaction() as tx:
                f.sources.invalidate(tx, run_id=f.run["id"], source_id=f.trigger_id, expected_validity_version=1,
                    status="stale", reason="withdrawn", actor="test", server_now=f.now)
                tx.commit()
            return self.prepared

        with patch.object(f.store, "publish_raw", side_effect=AssertionError("No revoked publication")), \
                self.assertRaisesRegex(AdmissionDenied, "SOURCE_INVALIDATED"):
            self.build(revoke)

    def test_next_operation_rereads_artifacts_and_rejects_tampering(self):
        self.build()
        reference = self.dispatch.document()["tool_exposure_ref"]
        path = self.f.root / "artifacts" / (reference["artifact_id"] + ".blob")
        raw = path.read_bytes()
        path.write_bytes(b"!" + raw[1:])
        with self.assertRaises(ArtifactIntegrityError):
            self.build()

    def test_changed_measurement_is_not_blessed_by_material_reuse(self):
        changed = replace(self.prepared, measurement=replace(self.prepared.measurement, request_bytes=1))
        with self.assertRaises((AdmissionDenied, ValueError)):
            self.build(lambda tools, replay: changed)


@unittest.skipUnless(os.name == "nt", "Actual Windows tool result fixture")
class ReplayMaterializationTests(unittest.IsolatedAsyncioTestCase):
    async def fixture(self):
        f = replay_support.OpenAIReplayTests()
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()
        await f.asyncSetUp()
        runtime = await f.completed()
        replay = runtime.sources.replay.acquire(runtime.identity, runtime.prepared_step.model_step_id, server_now=runtime.now)
        bundle = {"messages": list(replay.unit(unit_id="read", ordinal=0).messages)}
        return runtime, replay, bundle

    async def test_bundle_resolution_and_material_share_one_pre_io_traversal(self):
        f, replay, bundle = await self.fixture()
        service = f.sources.replay
        # Immutable document decoding is cached. Count the live SQL checks for
        # this response, including the fresh transaction after artifact I/O.
        with patch.object(service, "_load_stored", wraps=service._load_stored) as load, \
                patch.object(service, "_materialize_stored", wraps=service._materialize_stored) as decode:
            refs = service.bundle_sources(f.run["id"], bundle, server_now=f.now)
            original = service.material(f.run["id"], refs, server_now=f.now)
            before = sum(call.args[2] == replay.response_ref for call in load.call_args_list)
            load.reset_mock()
            current = service.material(f.run["id"], bundle=bundle, server_now=f.now)
        checks = [call.args[0] for call in load.call_args_list if call.args[2] == replay.response_ref]
        self.assertEqual(current, original)
        self.assertEqual((before, len(checks)), (3, 2))
        self.assertIsNot(checks[0], checks[1])
        decode.assert_not_called()
        self.assertEqual(len(f.http_calls), 1)

    async def test_split_forged_or_duplicate_groups_reject_before_content_io(self):
        f, replay, bundle = await self.fixture()
        forged = deepcopy(bundle)
        forged["messages"][1]["message"]["content"] = "invented result"
        for candidate in (forged, {"messages": bundle["messages"][:1]}, {"messages": bundle["messages"][1:]},
                          {"messages": bundle["messages"] * 2}):
            with self.subTest(candidate=candidate), patch.object(f.sources.replay, "_read", side_effect=AssertionError("No bad read")), \
                    self.assertRaises(AdmissionDenied):
                f.sources.replay.material(f.run["id"], bundle=candidate, server_now=f.now)

    async def test_revocation_during_artifact_read_is_rechecked(self):
        f, replay, bundle = await self.fixture()
        original = f.sources.replay._read
        revoked = False

        def read(*args):
            nonlocal revoked
            result = original(*args)
            if not revoked:
                revoked = True
                source = replay.sources[0]
                with f.db.transaction() as tx:
                    f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                        expected_validity_version=source.validity_version, status="stale", reason="withdrawn",
                        actor="test", server_now=f.now)
                    tx.commit()
            return result

        with patch.object(f.sources.replay, "_read", side_effect=read), self.assertRaisesRegex(AdmissionDenied, "SOURCE_INVALIDATED"):
            f.sources.replay.material(f.run["id"], bundle=bundle, server_now=f.now)
