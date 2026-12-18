"""Real SDK adoption and immutable mapping through the actual Windows Gateway."""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ToolCallState
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.ports.context import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.model import ModelBinding
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.context.meter import ByteEstimatePolicy
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.validation import canonical_bytes
from tests.integration.test_readonly_gateway import GatewayFixture
from tests.runtime import test_role_candidates as role_tests
from tests.models.generic_fixtures import tool_response


class ToolCycleFixture:
    patch_tool = False

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setUp(self):
        # Reuse the real SDK/checkpoint harness, replacing its setup with a real
        # registered Windows workspace. Its trusted role context remains explicit.
        self.fixture = role_tests.OpenAIRoleCandidateTests('test_native_mapping_is_exact_durable_and_never_executes_tools')
        f = self.fixture
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        if self.patch_tool:
            from tests.integration.test_patch_gateway import PatchFixture
            PatchFixture.setup_patch(f, production_catalog=True)
            f.arguments = PatchFixture.arguments(f)
            f.bindings = ()
        else:
            GatewayFixture.setup_gateway(f)
            f.tool = f.tools['read_file']
            f.arguments = {'path': 'hello.txt', 'start_line': 1, 'max_lines': 20}
        f.root, f.native, f.service = f.data, f.manager, f.runs
        f.now = datetime.now(timezone.utc)
        f.http_calls, f.secret_reads, f.http_transports = [], [], []
        f.streaming = False
        async def response(request):
            f.http_calls.append(request)
            self.assertEqual((request.method, request.url.host, request.url.path),
                             ('POST', 'example.invalid', '/v1/responses'))
            return httpx.Response(200, json=tool_response('openai', name=f.provider_name,
                arguments=f.arguments, call_id=f.provider_call_id))
        f.http_handler = response
        f.catalog = f.runs.configuration(f.run['id'])['catalog']
        f.profile = {'provider_id': 'openai', 'model_id': 'offline', 'config_version': 1,
            'adapter_version': 'native-source-sdk-v1', 'capability_version': 'native-read-v1',
            'api_profile': 'openai.responses.v1'}
        f.binding = ProviderBinding(**f.runs.configuration(f.run['id'])['provider_binding'])
        f.context = {'run_id': f.run['id'], 'workspace_id': f.run['workspace_id'],
                     'execution_epoch': f.identity.execution_epoch, 'context_revision': 0, 'based_input_seq': 0}
        f.sources = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        f.model = ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile)
        f.capacity = CapacityPolicy(20000, 19000, 1000, 0)
        f.estimate_policy = ByteEstimatePolicy(sha256(canonical_bytes(f.profile)).hexdigest(),
                                              'native-source-sdk-v1', 1, 1024, 32, 64)
        f.resolver = PersistentCredentialResolver(SqliteProviderConfigurations(f.db), secret_reader=lambda _: 'offline-secret')
        f.credentials = BoundModelCredentials(f.binding, f.model, f.resolver)
        f.artifacts = RunModelArtifacts(f.run['id'], reader=f.store, writer=f.store, register=f.register_artifact)

    async def setup_cycle(self):
        f = self.fixture
        outcome = await f.adopt()
        self.roles = f.role_service()
        self.decision = await self.roles.load_role_decision(f.identity, outcome)
        self.bind_cycle()
        self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
        self.call_id = self.group.call_ids[0]
        return await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)

    def bind_cycle(self):
        f = self.fixture
        self.verifier = ToolCallVerifier(self.roles, f.sources.source_check)
        self.gateway = ReadOnlyToolGateway(f.scheduler, f.runs, f.manager.metadata, f.store,
            bindings=f.bindings, call_check=self.verifier, patch=f.journal if self.patch_tool else None)
        self.human = HumanWaitService(f.scheduler, f.store)
        self.display = ApprovalDisplayService(f.db, f.store, f.store,
            policy=ApprovalRedactionPolicy('test-v1', 1))
        self.cycle = ToolCycleService(f.scheduler, self.roles, self.gateway, self.human, f.store,
            verifier=self.verifier, display=self.display, patch=f.journal if self.patch_tool else None)

    def revoke(self):
        f = self.fixture
        source = f.basis.sources.sources[0]
        with f.db.transaction() as tx:
            f.sources.invalidate(tx, run_id=f.run['id'], source_id=source.source_id,
                expected_validity_version=source.validity_version, status='stale', reason='test revoke',
                actor='test', server_now=f.now)
            tx.commit()


@unittest.skipUnless(os.name == 'nt', 'Actual Windows workspace required')
class ToolCycleTests(ToolCycleFixture, unittest.IsolatedAsyncioTestCase):
    async def test_actual_mapped_read_and_execute_node_reentry_reuse(self):
        call = await self.setup_cycle()
        f = self.fixture
        self.assertEqual(call.kind, 'execute')
        result = await self.cycle.execute_tool_once(f.identity, self.group, call)
        self.assertEqual(result.kind, 'known')
        receipt = await self.cycle.verify_tool_group(f.identity, self.group)
        with patch.object(self.gateway, 'prepare', side_effect=AssertionError('must reuse original result')):
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call), result)
            self.assertEqual(await self.cycle.verify_tool_group(f.identity, self.group), receipt)
        record = self.gateway.result(f.identity, self.call_id)
        self.assertEqual((record.status, record.adopted), ('succeeded', True))
        content = loads(f.store.read_internal(ArtifactRef(**record.result['data_ref']), run_id=f.run['id']))
        self.assertEqual(content['data']['lines'], ['first', 'needle second'])
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM tool_group_results').fetchone()[0], 1)
        self.assertEqual(len(f.http_calls), 1)

    async def test_revoked_before_reservation_never_executes_and_closes_mapping(self):
        call = await self.setup_cycle()
        f = self.fixture
        self.revoke()
        with patch.object(ReadOnlyTools, 'read_file', side_effect=AssertionError('revoked source cannot execute')):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, 'stale')
        self.assertEqual((await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)).kind, 'stale')
        await self.cycle.close_tool_group(f.identity, self.group)
        await self.cycle.verify_tool_group(f.identity, self.group)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM tool_group_closures').fetchone()[0], 1)

    async def test_revoke_between_prepare_and_reservation_returns_stale_without_execution(self):
        call = await self.setup_cycle()
        f = self.fixture
        original = self.gateway.prepare
        def prepare(*args, **kwargs):
            prepared = original(*args, **kwargs)
            self.revoke()
            return prepared
        with patch.object(self.gateway, 'prepare', prepare), patch.object(
                ReadOnlyTools, 'read_file', side_effect=AssertionError('no physical dispatch')):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, 'stale')
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 0)
        await self.cycle.close_tool_group(f.identity, self.group)

    async def test_source_only_revocation_after_reserved_read_retains_physical_result(self):
        call = await self.setup_cycle()
        f = self.fixture
        original = ReadOnlyTools.read_file
        def read(native, arguments):
            result = original(native, arguments)
            self.revoke()
            return result
        with patch.object(ReadOnlyTools, 'read_file', read):
            result = await self.cycle.execute_tool_once(f.identity, self.group, call)
        self.assertEqual(result.kind, 'stale')
        physical = self.gateway.result(f.identity, self.call_id)
        self.assertEqual((physical.status, physical.adopted), ('succeeded', False))
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute('SELECT received_input_seq,applied_input_seq FROM runs').fetchone()), (0, 0))
        with patch.object(self.gateway, 'prepare', side_effect=AssertionError('no replay')):
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call), result)

    async def test_gateway_transaction_rejects_substituted_arguments_and_late_revoke(self):
        await self.setup_cycle()
        f = self.fixture
        with f.db.transaction() as tx:
            mapping = self.cycle._mapping(tx, f.identity, self.group, self.call_id)
        prepared = await self.cycle._prepare(f.identity, mapping)
        doc = self.gateway._document(prepared)
        doc['request']['arguments']['path'] = 'different.txt'
        with f.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, 'TOOL_ORIGINAL_MAPPING_MISMATCH'):
                self.verifier(tx, doc, False)
        self.revoke()
        with patch.object(ReadOnlyTools, 'read_file', side_effect=AssertionError('no physical start')):
            with self.assertRaises(AdmissionDenied):
                await self.gateway.execute(prepared)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 0)

    async def test_reserved_guidance_finishes_once_and_rejects_adoption(self):
        call = await self.setup_cycle()
        f = self.fixture
        original = ReadOnlyTools.read_file
        visits = []
        def read(native, arguments):
            visits.append(arguments)
            value = original(native, arguments)
            InputService(f.scheduler, f.store).guidance(f.run['id'],
                {'kind': 'guidance', 'text': 'Reconsider results'}, idempotency_key='during-read')
            return value
        with patch.object(ReadOnlyTools, 'read_file', read):
            result = await self.cycle.execute_tool_once(f.identity, self.group, call)
        self.assertEqual(result.kind, 'stale')
        self.assertEqual(len(visits), 1)
        known = self.gateway.result(f.identity, self.call_id)
        self.assertEqual((known.status, known.adopted), ('succeeded', False))
        with patch.object(self.gateway, 'prepare', side_effect=AssertionError('cannot replay')):
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call), result)
        await self.cycle.close_tool_group(f.identity, self.group)
        await self.cycle.verify_tool_group(f.identity, self.group)

    async def test_unknown_execution_is_not_replayed_or_verified(self):
        call = await self.setup_cycle()
        f = self.fixture
        with patch.object(ReadOnlyTools, 'read_file', side_effect=RuntimeError('lost result')):
            result = await self.cycle.execute_tool_once(f.identity, self.group, call)
        self.assertEqual(result.kind, 'unknown')
        with patch.object(self.gateway, 'prepare', side_effect=AssertionError('unknown cannot replay')):
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call), result)
        with self.assertRaisesRegex(AdmissionDenied, 'TOOL_GROUP_RESULT_INCOMPLETE'):
            await self.cycle.verify_tool_group(f.identity, self.group)


if __name__ == '__main__':
    unittest.main()
