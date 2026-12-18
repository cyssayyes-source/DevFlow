"""Adopted SDK responses and real Windows reads form one authorized replay unit."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.service import ConversationService
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite.database import _UnitOfWorkCursor
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy, SourceGuard
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.runtime.runs import RunService
from devflow.runtime.replay_sources import ReplaySourceService
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.runtime.test_role_candidates import RoleCandidateChecks
from tests.runtime import test_agent_sources as agent_source_support
from tests.integration.test_input_application import application_graph


def native_fixture(case, provider):
    # Composition avoids inheriting the unrelated SDK/role test methods.
    fixture_type = type("ReplaySDKFixture", (RoleCandidateChecks, unittest.IsolatedAsyncioTestCase), {})
    f = fixture_type("test_native_mapping_is_exact_durable_and_never_executes_tools")
    f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = case.addCleanup, case.addAsyncCleanup, case.enterAsyncContext
    f.setup_runtime()
    f.now = datetime.now(timezone.utc)
    f.http_calls, f.secret_reads, f.http_transports = [], [], []
    f.provider_id, f.streaming, f.read_file = provider, False, Mock()
    repository = tempfile.TemporaryDirectory()
    case.addCleanup(repository.cleanup)
    f.repo = Path(repository.name)
    (f.repo / "hello.txt").write_text("first\nneedle second\n", encoding="utf-8")
    f.arguments = {"path": "hello.txt", "start_line": 1, "max_lines": 20}
    def observe(path):
        return WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
    workspace = workspace_registration_service(f.db, observe_root=observe).create(name="actual", root=str(f.repo))
    session = ConversationService(f.db).create_session(workspace_id=workspace["id"], title="actual")
    f.native = NativeReadCatalog(f.db, f.store)
    installed = f.native.install(created_at=f.now.isoformat())
    f.catalog, f.tool, f.bindings = installed.snapshot, installed.tools["read_file"], installed.bindings
    with f.db.transaction() as tx:
        for tool in installed.tools.values():
            f.native.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                evidence_ref=f.catalog["manifest_ref"], occurred_at=f.now.isoformat())
        tx.commit()
    f.profile = {"provider_id": provider, "model_id": "offline", "config_version": 1,
        "adapter_version": "native-source-sdk-v1", "capability_version": "native-read-v1",
        "api_profile": "openai.responses.v1" if provider == "openai" else "deepseek.chat-completions.v1"}
    f.binding = ProviderBinding("replay-provider", 1, provider, f.profile["api_profile"],
                               "https://provider.test/v1", "offline-secret-ref")
    f.configurations = SqliteProviderConfigurations(f.db)
    f.configurations.register(f.binding, expected_version=None)
    f.service = RunService(f.db, f.native.metadata, observe_root=observe)
    creation = {"text": "Inspect workspace", "execution_mode": "controlled_local",
        "model": {key: f.profile[key] for key in ("provider_id", "model_id", "api_profile")},
        "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 100000,
            "max_output_tokens_per_attempt": 1000, "max_active_seconds": 120,
            "deadline_seconds": 600, "max_graph_steps": 100}}
    prepared = f.service.prepare(session["id"], creation, binding=f.binding, catalog=f.catalog,
        graph_version="replay-test-v1", state_schema_version=1, capabilities=frozenset({"workspace_read"}))
    f.run = f.service.create(session["id"], creation, idempotency_key="replay", prepared=prepared)
    f.identity = f.scheduler.schedule(f.run["id"])
    f.context = {"run_id": f.run["id"], "workspace_id": f.run["workspace_id"],
        "execution_epoch": f.identity.execution_epoch, "based_input_seq": 0, "context_revision": 0}
    f.sources = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
    f.model = ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile, thinking=provider == "deepseek")
    f.capacity = CapacityPolicy(30000, 29000, 1000, 0)
    f.estimate_policy = ByteEstimatePolicy(sha256(canonical_bytes(f.profile)).hexdigest(), "replay-test-v1", 1, 1024, 32, 64)
    f.resolver = PersistentCredentialResolver(f.configurations, secret_reader=lambda _: "offline-secret")
    f.credentials = BoundModelCredentials(f.binding, f.model, f.resolver)
    f.artifacts = RunModelArtifacts(f.run["id"], reader=f.store, writer=f.store, register=f.register_artifact)
    return f


class ReplayChecks:
    provider_id = "openai"

    def setUp(self):
        self.f = native_fixture(self, self.provider_id)

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    async def completed(self, *, execute=True):
        f = self.f
        self.outcome = await f.adopt()
        roles = f.role_service()
        self.decision = await roles.load_role_decision(f.identity, self.outcome)
        verifier = ToolCallVerifier(roles, f.sources.source_check)
        gateway = ReadOnlyToolGateway(f.scheduler, f.service, f.native.metadata, f.store,
            bindings=f.bindings, call_check=verifier)
        self.gateway = gateway
        self.addAsyncCleanup(gateway.drain)
        self.cycle = ToolCycleService(f.scheduler, roles, gateway, HumanWaitService(f.scheduler, f.store), f.store,
            verifier=verifier, display=ApprovalDisplayService(f.db, f.store, f.store,
                policy=ApprovalRedactionPolicy("replay-test-v1", 1)))
        self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
        if execute:
            call = await self.cycle.inspect_tool_call(f.identity, self.group, self.group.call_ids[0])
            observed = await self.cycle.execute_tool_once(f.identity, self.group, call)
            self.assertEqual(observed.kind, "known")
            await self.cycle.verify_tool_group(f.identity, self.group)
        return f

    async def test_full_group_has_exact_original_sources_and_restarts(self):
        f = await self.completed()
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        self.assertEqual(len(replay.sources), 2)
        unit = replay.unit(unit_id="original-read", ordinal=1)
        self.assertEqual([message["message"]["role"] for message in unit.messages], ["assistant", "tool"])
        self.assertIn("needle second", unit.messages[1]["message"]["content"])
        self.assertEqual(unit.messages[1]["message"]["tool_call_id"], f.provider_call_id)
        self.assertEqual(unit.messages[1]["message"]["tool_outcome"], "succeeded")
        with f.db.transaction() as tx:
            run = f.sources._run(tx, f.run["id"])
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_SPLIT"):
                f.sources.replay.expected(tx, run, [replay.response_ref], f.now)
            self.assertEqual(tuple(unit.messages), f.sources.replay.expected(tx, run, list(unit.source_ids), f.now))
            manifest = {"units": [{"selected": True, "source_ids": list(unit.source_ids),
                                  "unit_sha256": sha256(canonical_bytes(list(unit.messages))).hexdigest()}]}
            forged = deepcopy(list(unit.messages))
            forged[1]["message"]["content"] = "invented success"
            for messages in (forged, list(unit.messages)[:1], list(unit.messages)[1:]):
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_MISMATCH"):
                    list(f.sources.replay.partition_units(tx, run, manifest, {"messages": messages}, f.now))
            self.assertEqual(list(f.sources.replay.partition_units(tx, run,
                {"units": [{**manifest["units"][0], "selected": False}]}, {"messages": []}, f.now)), [])
            tx.commit()
        reopened = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        self.assertEqual(reopened.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now), replay)
        self.assertEqual(len(f.http_calls), 1)

    async def test_unexecuted_input_superseded_group_retains_reason(self):
        f = await self.completed(execute=False)
        InputService(f.scheduler, f.store).guidance(f.run["id"],
            {"kind": "guidance", "text": "Do not read that file"}, idempotency_key="withdraw-read")
        await self.cycle.close_tool_group(f.identity, self.group)
        await self.cycle.verify_tool_group(f.identity, self.group)
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        message = replay.unit(unit_id="not-executed", ordinal=1).messages[1]["message"]
        self.assertEqual(message["tool_outcome"], "not_executed")
        self.assertEqual(loads(message["content"])["facts"]["reason"], "superseded")
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_late_physical_result_preserves_nonadoption(self):
        f = await self.completed(execute=False)
        original = ReadOnlyTools.read_file
        def read(native, arguments):
            result = original(native, arguments)
            InputService(f.scheduler, f.store).guidance(f.run["id"],
                {"kind": "guidance", "text": "Reconsider the result"}, idempotency_key="during-read")
            return result
        call = await self.cycle.inspect_tool_call(f.identity, self.group, self.group.call_ids[0])
        with patch.object(ReadOnlyTools, "read_file", read):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, "stale")
        await self.cycle.verify_tool_group(f.identity, self.group)
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        message = replay.unit(unit_id="late", ordinal=1).messages[1]["message"]
        self.assertEqual(message["tool_outcome"], "succeeded")
        self.assertFalse(loads(message["content"])["facts"]["adopted"])

    async def test_original_group_projection_preserves_actual_read_facts(self):
        f = await self.completed()
        service = ReplaySourceService(f.sources)
        with f.db.transaction() as tx:
            binding = service._binding(tx, f.sources._run(tx, f.run["id"]), f.prepared_step.model_step_id, f.now)
        document = service._document(f.run["id"], binding)
        self.assertEqual(document["messages"][0], document["output"]["message"])
        tool = document["messages"][1]["message"]
        self.assertEqual((tool["role"], tool["tool_outcome"], tool["tool_call_id"]),
                         ("tool", "succeeded", f.provider_call_id))
        self.assertEqual(loads(tool["content"])["facts"]["data"]["data"]["lines"], ["first", "needle second"])
        self.assertEqual(len(f.http_calls), 1)

    async def test_existing_replay_keeps_full_result_above_the_new_inline_limit(self):
        f = self.f
        lines = [f"line {index} " + "x" * 1000 for index in range(20)]
        (f.repo / "hello.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        await self.completed()
        service = f.sources.replay
        build_document = service._document

        def legacy_document(run_id, binding):
            document = build_document(run_id, binding)
            self.assertEqual(loads(document["messages"][1]["message"]["content"])["facts"]["coverage"],
                             "result_data_excerpt")
            document["format"] = "devflow.model-replay.v1"
            document["messages"], document["data_refs"] = service._messages(
                binding, document["output"], document["data_contents"], replay_format=document["format"])
            return document

        with patch.object(service, "_document", side_effect=legacy_document):
            original = service.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        reopened = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        replay = reopened.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        self.assertEqual(replay, original)
        facts = loads(loads(replay.messages)[1]["message"]["content"])["facts"]
        self.assertEqual(facts["coverage"], "complete_result_data")
        self.assertEqual(facts["data"]["data"]["lines"], lines)

    async def test_one_current_source_check_loads_its_original_replay_once(self):
        f = await self.completed()
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        with f.db.transaction() as tx:
            run = f.sources._run(tx, f.run["id"])
            with patch.object(f.sources.replay, "_load_stored", wraps=f.sources.replay._load_stored) as load:
                actual = f.sources._current(tx, run, replay.response_ref, f.now)
            self.assertEqual(actual, replay.sources[0])
            self.assertEqual(sum(call.args[2] == replay.response_ref for call in load.call_args_list), 1)
            self.assertIsNone(f.sources.replay._traversal.get())

    async def test_registered_acquisition_reuses_materialization_and_rechecks_revocation(self):
        f = await self.completed()
        service = f.sources.replay
        acquired = service.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        with patch.object(service, "_materialize_stored", wraps=service._materialize_stored) as materialize, \
                patch.object(f.sources, "acquire", side_effect=AssertionError("Registered source reacquired")):
            self.assertEqual(service.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now), acquired)
            with f.db.transaction() as tx:
                f.sources.invalidate(tx, run_id=f.run["id"], source_id=acquired.sources[-1].source_id,
                    expected_validity_version=1, status="stale", reason="Replay revoked", actor="test", server_now=f.now)
                tx.commit()
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                service.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        materialize.assert_not_called()

    async def test_material_checks_each_document_once_per_read_boundary(self):
        f = await self.completed()
        service = f.sources.replay
        acquired = service.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        with patch.object(service, "_load_stored", wraps=service._load_stored) as load, \
                patch.object(service, "_materialize_stored", wraps=service._materialize_stored) as materialize:
            result = service.material(f.run["id"], (acquired.response_ref,), server_now=f.now)
        self.assertTrue(result.artifacts)
        reads = [call for call in load.call_args_list if call.args[2] == acquired.response_ref]
        self.assertEqual(len(reads), 2)
        self.assertIsNot(reads[0].args[0], reads[1].args[0])
        materialize.assert_not_called()
        self.assertIsNone(service._traversal.get())

    async def test_unknown_or_incomplete_groups_never_become_replay(self):
        f = await self.completed(execute=False)
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_INCOMPLETE"):
            f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        call = await self.cycle.inspect_tool_call(f.identity, self.group, self.group.call_ids[0])
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("lost result")):
            observed = await self.cycle.execute_tool_once(f.identity, self.group, call)
        self.assertEqual(observed.kind, "unknown")
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_INCOMPLETE"):
            f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_replay_sources").fetchone()[0], 0)

    async def test_original_source_revocation_rejects_acquired_replay_without_poisoning(self):
        f = await self.completed()
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        source = f.basis.sources.sources[0]
        with f.db.transaction() as tx:
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                expected_validity_version=source.validity_version, status="stale", reason="revoked", actor="test", server_now=f.now)
            tx.commit()
        with f.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                f.sources._current(tx, f.sources._run(tx, f.run["id"]), replay.response_ref, f.now)
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            f.sources.replay.material(f.run["id"], (replay.response_ref,), server_now=f.now)
        self.assertEqual(len(f.http_calls), 1)


@unittest.skipUnless(os.name == "nt", "Actual Windows read required")
class OpenAIReplayTests(ReplayChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Actual Windows read required")
class DeepSeekReplayTests(ReplayChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


@unittest.skipUnless(os.name == "nt", "Actual Windows read required")
class ReplayValidationScopeTests(unittest.IsolatedAsyncioTestCase):
    completed = ReplayChecks.completed

    def setUp(self):
        self.f = native_fixture(self, "openai")

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    async def replay(self):
        f = await self.completed()
        return f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)

    async def test_guard_checks_complete_group_once_and_still_checks_each_source(self):
        replay = await self.replay()
        f = self.f
        sources = tuple(sorted(replay.sources, key=lambda source: source.source_id))
        guard = SourceGuard("original-read", sha256(canonical_bytes(f.context)).hexdigest(),
            sha256(canonical_bytes([asdict(source) for source in sources])).hexdigest(), "0" * 64, sources)
        with f.db.transaction() as tx:
            run = f.sources._run(tx, f.run["id"])
            with patch.object(f.sources.replay, "_load_stored", wraps=f.sources.replay._load_stored) as load:
                f.sources._guard(tx, run, f.context, guard, f.now)
            self.assertEqual(sum(call.args[2] in {source.source_id for source in replay.sources}
                                 for call in load.call_args_list), 1)
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=replay.sources[1].source_id,
                expected_validity_version=1, status="stale", reason="Result withdrawn", actor="test", server_now=f.now)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                f.sources._guard(tx, run, f.context, guard, f.now)
            self.assertIsNone(f.sources.replay._traversal.get())

    async def test_same_scope_rechecks_corrupt_write_rollback_and_source_revocation(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        with f.db.transaction() as tx, service.verification(tx, self.f.now):
            run = f.sources._run(tx, f.run["id"])
            original = service._stored(tx, run, replay.response_ref, f.now)
            tx.execute("SAVEPOINT probe")
            # Simulate damaged storage beyond the normal immutable-write guard.
            tx.execute("DROP TRIGGER immutable_model_replay")
            tx.execute("UPDATE model_replay_sources SET binding_hash=? WHERE response_ref=?", ("0" * 64, replay.response_ref))
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_BINDING_MISMATCH"):
                service._stored(tx, run, replay.response_ref, f.now)
            tx.execute("ROLLBACK TO probe")
            self.assertEqual(service._stored(tx, run, replay.response_ref, f.now), original)
            tx.execute("RELEASE probe")
            original_load = service._load_stored
            def write_during_load(*args):
                document = original_load(*args)
                tx.execute("UPDATE runs SET version=version WHERE id=?", (f.run["id"],))
                return document
            with patch.object(service, "_load_stored", side_effect=write_during_load):
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_VALIDATION_CHANGED"):
                    service._stored(tx, run, replay.response_ref, f.now + timedelta(microseconds=1))
            source = f.basis.sources.sources[0]
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                expected_validity_version=source.validity_version, status="stale", reason="Ancestor withdrawn",
                actor="test", server_now=f.now)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                f.sources._current(tx, run, replay.response_ref, f.now)
        self.assertIsNone(service._traversal.get())

    async def test_time_and_transaction_change_require_original_validation(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        with patch.object(service, "_load_stored", wraps=service._load_stored) as load:
            with f.db.transaction() as tx, service.verification(tx, f.now):
                run = f.sources._run(tx, f.run["id"])
                service._stored(tx, run, replay.response_ref, f.now)
                service._stored(tx, run, replay.response_ref, None)
                self.assertEqual(sum(call.args[2] == replay.response_ref for call in load.call_args_list), 1)
                service._stored(tx, run, replay.response_ref, f.now + timedelta(microseconds=1))
                self.assertEqual(sum(call.args[2] == replay.response_ref for call in load.call_args_list), 2)
            with f.db.transaction() as other:
                other_run = f.sources._run(other, f.run["id"])
                service._stored(other, other_run, replay.response_ref, f.now)
            self.assertEqual(sum(call.args[2] == replay.response_ref for call in load.call_args_list), 3)
        with f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_model_replay")
            tx.execute("UPDATE model_replay_sources SET binding_hash=? WHERE response_ref=?", ("0" * 64, replay.response_ref))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_BINDING_MISMATCH"):
            service.material(f.run["id"], (replay.response_ref,), server_now=f.now)
        self.assertIsNone(service._traversal.get())

    async def test_schema_change_requires_original_validation(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        with f.db.transaction() as tx, service.verification(tx, f.now):
            run = f.sources._run(tx, f.run["id"])
            with patch.object(service, "_load_stored", wraps=service._load_stored) as load:
                original = service._stored(tx, run, replay.response_ref, f.now)
                tx.execute("DROP TRIGGER immutable_model_replay")
                self.assertEqual(service._stored(tx, run, replay.response_ref, f.now), original)
                self.assertEqual(sum(call.args[2] == replay.response_ref for call in load.call_args_list), 2)
        self.assertIsNone(service._traversal.get())

    async def test_replay_reference_index_skips_absent_rows_only_within_one_unchanged_scope(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        original_execute = _UnitOfWorkCursor.execute
        reference_queries = 0

        def count_reference_queries(cursor, statement, *args, **kwargs):
            nonlocal reference_queries
            if statement.startswith("SELECT response_ref,result_ref FROM model_replay_sources"):
                reference_queries += 1
            return original_execute(cursor, statement, *args, **kwargs)

        with patch.object(_UnitOfWorkCursor, "execute", count_reference_queries), \
                patch.object(service, "_load_stored", wraps=service._load_stored) as load:
            with f.db.transaction() as tx, service.verification(tx, f.now):
                run = f.sources._run(tx, f.run["id"])
                self.assertIsNotNone(service.fact(tx, run, replay.response_ref, f.now))
                for index in range(32):
                    self.assertIsNone(service.fact(tx, run, f"ordinary_{index:02}", f.now))
            self.assertEqual((reference_queries, load.call_count), (1, 1))

            with f.db.transaction() as tx, service.verification(tx, f.now):
                run = f.sources._run(tx, f.run["id"])
                self.assertIsNone(service.fact(tx, run, "ordinary_other", f.now))
            self.assertEqual(reference_queries, 2)

            with f.db.transaction() as tx:
                with service.verification(tx, f.now):
                    run = f.sources._run(tx, f.run["id"])
                    self.assertIsNone(service.fact(tx, run, "ordinary_before_write", f.now))
                tx.execute("UPDATE runs SET version=version WHERE id=?", (f.run["id"],))
                with service.verification(tx, f.now):
                    run = f.sources._run(tx, f.run["id"])
                    self.assertIsNone(service.fact(tx, run, "ordinary_after_write", f.now))
            self.assertEqual(reference_queries, 4)

    async def test_materialized_document_reuses_bytes_but_rechecks_revoked_ancestor(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        service.release_run(f.run["id"])
        with patch.object(service, "_materialize_stored", wraps=service._materialize_stored) as materialize:
            for index in range(2):
                with f.db.transaction() as tx:
                    run = f.sources._run(tx, f.run["id"])
                    document = service._stored(tx, run, replay.response_ref, f.now)
                    self.assertIsNotNone(document)
                    if index == 0:
                        assert document is not None
                        document["source_ids"].clear()
            self.assertEqual(materialize.call_count, 1)
            with f.db.transaction() as tx:
                run = f.sources._run(tx, f.run["id"])
                cached = service._stored(tx, run, replay.response_ref, f.now)
                self.assertIsNotNone(cached)
                assert cached is not None
                self.assertIn(replay.response_ref, cached["source_ids"])

            source = f.basis.sources.sources[0]
            with f.db.transaction() as tx:
                f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                    expected_validity_version=source.validity_version, status="stale",
                    reason="Ancestor withdrawn", actor="test", server_now=f.now)
                tx.commit()
            with f.db.transaction() as tx:
                run = f.sources._run(tx, f.run["id"])
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                    f.sources._current(tx, run, replay.response_ref, f.now)
            self.assertEqual(materialize.call_count, 1)

    async def test_materialization_cache_misses_changed_bytes_and_clears_on_run_release(self):
        replay = await self.replay()
        f, service = self.f, self.f.sources.replay
        service.release_run(f.run["id"])
        with f.db.transaction() as tx:
            run = f.sources._run(tx, f.run["id"])
            service._stored(tx, run, replay.response_ref, f.now)

        with f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_model_replay")
            tx.execute("UPDATE model_replay_sources SET document=document||' ' WHERE response_ref=?",
                       (replay.response_ref,))
            tx.commit()
        with patch.object(service, "_materialize_stored", wraps=service._materialize_stored) as materialize:
            with f.db.transaction() as tx:
                run = f.sources._run(tx, f.run["id"])
                service._stored(tx, run, replay.response_ref, f.now)
            self.assertEqual(materialize.call_count, 1)
            service.release_run(f.run["id"])
            with f.db.transaction() as tx:
                run = f.sources._run(tx, f.run["id"])
                service._stored(tx, run, replay.response_ref, f.now)
            self.assertEqual(materialize.call_count, 2)


@unittest.skipUnless(os.name == "nt", "Actual Windows catalog required")
class AssemblyValidationScopeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = native_fixture(self, "openai")

    async def asyncSetUp(self):
        await self.f.asyncSetUp()
        await self.f.prepare_request()

    async def test_reuse_isolated_results_and_complete_basis_mode_time_transaction_keys(self):
        f = self.f
        service = f.sources
        with patch.object(service, "_load_assembly", wraps=service._load_assembly) as load:
            with f.db.transaction() as tx, service.replay.verification(tx, f.now):
                first = service._assembly_facts(tx, f.basis, f.now)
                expected = deepcopy(first)
                first[1]["context"]["run_id"] = "tampered"
                self.assertEqual(service._assembly_facts(tx, f.basis, f.now), expected)
                self.assertEqual(load.call_count, 1)
                service.replay_source_check(tx, f.basis, f.now)
                self.assertEqual(load.call_count, 1)
                for forged, error in (
                    (replace(f.basis, context_revision=1), "CONTEXT_BASIS_SUPERSEDED"),
                    (replace(f.basis, sources=replace(f.basis.sources, manifest_sha256="0" * 64)),
                     "CONTEXT_GUARD_MISMATCH"),
                ):
                    with self.assertRaisesRegex(AdmissionDenied, error):
                        service._assembly_facts(tx, forged, f.now)
                service._assembly_facts(tx, f.basis, f.now + timedelta(microseconds=1))
                self.assertEqual(load.call_count, 4)
            with f.db.transaction() as tx:
                service._assembly_facts(tx, f.basis, f.now)
            self.assertEqual(load.call_count, 5)
        self.assertIsNone(service.replay._traversal.get())

    async def test_historical_success_never_grants_current_execution_authority(self):
        f, service = self.f, self.f.sources
        with f.db.transaction() as tx, service.replay.verification(tx, f.now):
            with patch.object(service, "_load_assembly", wraps=service._load_assembly) as load:
                service.replay_source_check(tx, f.basis, f.now)
                service._assembly_facts(tx, f.basis, f.now)
                self.assertEqual(load.call_count, 2)
            tx.execute("DELETE FROM workspace_claims WHERE run_id=?", (f.run["id"],))
            service.replay_source_check(tx, f.basis, f.now)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_WORKSPACE_CLAIM_REQUIRED"):
                service._assembly_facts(tx, f.basis, f.now)
        self.assertIsNone(service.replay._traversal.get())

    async def test_success_inside_savepoint_cannot_survive_rollback(self):
        f = self.f
        with f.db.transaction() as tx:
            tx.execute("UPDATE sessions SET archived_at=? WHERE id=?", (f.now.isoformat(), f.run["session_id"]))
            tx.execute("SAVEPOINT temporarily_available")
            tx.execute("UPDATE sessions SET archived_at=NULL WHERE id=?", (f.run["session_id"],))
            with f.sources.replay.verification(tx, f.now):
                f.sources._assembly_facts(tx, f.basis, f.now)
                before = tx.validation_revision()
                tx.execute("ROLLBACK TO temporarily_available")
                self.assertEqual(before[1:], tx.validation_revision()[1:])
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_RUN_UNAVAILABLE"):
                    f.sources._assembly_facts(tx, f.basis, f.now)

    async def test_source_provider_and_tool_revocation_invalidate_reuse(self):
        f = self.f
        source = f.basis.sources.sources[0]
        with f.db.transaction() as tx, f.sources.replay.verification(tx, f.now):
            for kind in ("source", "provider", "tool"):
                with self.subTest(kind=kind):
                    tx.execute("SAVEPOINT revoke")
                    f.sources._assembly_facts(tx, f.basis, f.now)
                    if kind == "source":
                        f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                            expected_validity_version=source.validity_version, status="stale",
                            reason="withdrawn", actor="test", server_now=f.now)
                        error = "CONTEXT_SOURCE_INVALIDATED"
                    elif kind == "provider":
                        tx.execute("UPDATE provider_configuration_heads SET revoked_at=? WHERE config_id=?",
                            (f.now.isoformat(), f.binding.config_id))
                        error = "PROVIDER_BINDING_REVOKED"
                    else:
                        f.native.metadata.set_availability(tx, f.tool, expected_revision=2, status="disabled",
                            evidence_ref=f.catalog["manifest_ref"], occurred_at=f.now.isoformat())
                        error = "CONTEXT_TOOL_AVAILABILITY_CHANGED"
                    with self.assertRaisesRegex(AdmissionDenied, error):
                        f.sources._assembly_facts(tx, f.basis, f.now)
                    with self.assertRaisesRegex(AdmissionDenied, error):
                        f.sources.replay_source_check(tx, f.basis, f.now)
                    tx.execute("ROLLBACK TO revoke")
                    tx.execute("RELEASE revoke")
                    f.sources._assembly_facts(tx, f.basis, f.now)

    async def test_write_during_validation_and_recursive_assembly_are_rejected(self):
        f = self.f
        original = f.sources._load_assembly
        with f.db.transaction() as tx, f.sources.replay.verification(tx, f.now):
            def write(*args, **kwargs):
                result = original(*args, **kwargs)
                tx.execute("UPDATE runs SET version=version WHERE id=?", (f.run["id"],))
                return result
            with patch.object(f.sources, "_load_assembly", side_effect=write):
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_VALIDATION_CHANGED"):
                    f.sources._assembly_facts(tx, f.basis, f.now)
            with patch.object(f.sources, "_load_assembly", side_effect=f.sources._verified_assembly):
                with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_LINEAGE_INVALID"):
                    f.sources._assembly_facts(tx, f.basis, f.now)
            f.sources._assembly_facts(tx, f.basis, f.now)
        self.assertIsNone(f.sources.replay._traversal.get())


class AgentHistoricalReplayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.f = agent_source_support.AgentSourceTests("test_four_actual_roles_keep_original_plan_and_current_evidence")
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    async def test_applied_input_keeps_history_but_original_ancestor_remains_revocable(self):
        f = self.f
        _, plan = await f.plan()
        actor = await f.adopt_role("actor", {"kind": "step_candidate", "rationale": "Prior explanation",
            "evidence_ids": []}, "explain")
        original = f.sources.replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now)
        inputs, human = InputService(f.scheduler, f.store), HumanWaitService(f.scheduler, f.store)
        inputs.guidance(f.run["id"], {"kind": "guidance", "text": "Reconsider the earlier answer"},
                        idempotency_key="replay-history-guidance")
        async with open_checkpoint_store(f.root / "history-input.sqlite3") as saver:
            coordinator = GraphCoordinator(f.scheduler, lambda identity: DurableGraphAdapter(
                application_graph(saver, human, inputs), saver, identity), human=human, inputs=inputs)
            origin = await coordinator.start(f.identity, "history-input-start", {"identity": asdict(f.identity),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            batch = inputs.prepare_application(f.identity, origin)
            await coordinator.apply_inputs(origin, "history-input-apply", batch)
        reopened = AgentSourceService(f.scheduler, f.store,
            skill_sources=skill_registry(f.scheduler.database), catalog=f.native.metadata)
        with f.db.transaction() as tx:
            run = reopened._run(tx, f.run["id"])
            self.assertEqual((run["applied_input_seq"], run["context_revision"]), (1, 1))
            with reopened.replay.verification(tx, f.now):
                reopened.replay_source_check(tx, actor.source.basis, f.now)
                with self.assertRaises(AdmissionDenied):
                    reopened.ledger_source_check(tx, actor.source.basis, f.now)
            tx.commit()
        self.assertEqual(reopened.replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now), original)
        self.assertTrue(reopened.replay.material(f.run["id"], (original.response_ref,), server_now=f.now).artifacts)
        with f.db.transaction() as tx:
            ancestor_id = tx.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                (plan.basis.sources.assembly_id,)).fetchone()[0]
            ancestor = next(source for source in plan.basis.sources.sources if source.source_id == ancestor_id)
            self.assertNotIn(ancestor_id, {source.source_id for source in actor.source.basis.sources.sources})
            reopened.invalidate(tx, run_id=f.run["id"], source_id=ancestor_id,
                expected_validity_version=ancestor.validity_version, status="stale", reason="Original plan source revoked",
                actor="runtime", server_now=f.now)
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            reopened.replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now)
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            reopened.replay.material(f.run["id"], (original.response_ref,), server_now=f.now)
        self.assertEqual(len(f.http_calls), 2)
