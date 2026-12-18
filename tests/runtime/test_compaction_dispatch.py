"""Explicit summary dispatch over actual graph/source receipts.

Attempt reservation is a SQL fixture; Gateway settlement and business adoption
are separate consumers. The single Provider send uses an offline HTTP transport.
"""

import asyncio
from copy import deepcopy
from dataclasses import replace
from importlib import import_module
import threading
import unittest
from unittest.mock import patch

import httpx

from contracts.model_attempt_v1 import CONTRACT_VERSION, validate_attempt_result
from contracts.validation import ContractError, loads
from devflow.agent.dispatch import graph_dispatch
from devflow.infrastructure.models.attempt_providers import AttemptLangChainTransport
from devflow.infrastructure.models.runtime_bindings import RunModelArtifacts
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.model_dispatch import CompactionModelDispatch, GenericModelDispatch, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.application.common.errors import StorageError
from devflow.runtime.models import ModelProtocol
from devflow.tools.validation import canonical_bytes
from tests.models.provider_fixtures import Credentials
from tests.runtime.test_attempt_dispatch import ObservedHttp
from tests.runtime import test_compaction_model as compaction_support
from tests.runtime.test_stopped_compaction import _StoppedCompactionFixture


def setUpModule():
    import_module("langchain_openai")


class CompactionDispatchTests(_StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    graph_version = COMPACTION_GRAPH_VERSION
    state_schema_version = COMPACTION_STATE_VERSION
    gateway_protocol = ModelProtocol.ATTEMPT_V1
    adapter_version = "langchain_attempt_v1"
    driver_factory = compaction_support.CompactionModelTests.driver_factory
    register_request = compaction_support.CompactionModelTests.register_request
    at_child = compaction_support.CompactionModelTests.at_child

    async def drain_gateway(self, gateway):
        # These unowned SQL attempts deliberately cannot prove retirement.
        gateway.stop_all()
        gateway.capture_idle()
        self.assertFalse(gateway._tasks)
        self.assertFalse(gateway._owned_attempts)

    async def asyncSetUp(self):
        await compaction_support.CompactionModelTests.asyncSetUp(self)
        _, self.compaction = await self.register_request()
        await self.at_child("request_once")
        self.offline = ObservedHttp(lambda: httpx.Response(200, json={"status": "completed",
            "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": "summary fixture"}]}],
            "usage": {"input_tokens": 13, "output_tokens": 7}}))
        self.credentials = Credentials()
        self.factories = []

        async def register(record):
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
                tx.commit()

        self.artifacts = RunModelArtifacts(self.identity.run_id, reader=self.store, writer=self.store, register=register)

        def artifact_factory(_):
            self.factories.append("artifacts")
            return self.artifacts

        def credential_factory(_):
            self.factories.append("credentials")
            return self.credentials

        def http_factory(_):
            self.factories.append("http")
            return self.offline

        arguments = dict(artifacts_factory=artifact_factory, credentials_factory=credential_factory,
                         http_transport_factory=http_factory)
        self.explicit = CompactionModelDispatch(self.sources, scheduler=self.scheduler, **arguments)
        self.default = GenericModelDispatch(self.sources, **arguments)

    def reserve_attempt_fixture(self, prepared):
        with self.db.transaction() as tx:
            row = tx.execute("SELECT * FROM model_steps WHERE id=?", (prepared.model_step_id,)).fetchone()
            step = loads(row["request"])
            step["expected_step_version"] = row["version"]
            request = {"contract_version": CONTRACT_VERSION, "step": step, "attempt_id": "compactor_attempt",
                "attempt_no": 101, "execution_epoch": self.identity.execution_epoch, "request_id": "compactor_request",
                "budget_reservation_id": "compactor_reservation", "credential_ref": self.binding.credential_ref}
            tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
                "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
                "VALUES(?,?,?,?,?,?,?,?,'reserved',?,?,?)",
                (request["attempt_id"], self.identity.run_id, prepared.model_step_id, 101,
                 self.identity.execution_epoch, self.scheduler.worker_id, request["request_id"],
                 canonical_bytes(request).decode(), row["input_bound"] + step["max_output_tokens"],
                 step["timeout_seconds"], self.now.isoformat()))
            tx.execute("UPDATE model_steps SET current_attempt_id=?,status='requesting',version=version+1 WHERE id=?",
                       (request["attempt_id"], prepared.model_step_id))
            tx.commit()
        self.attempt_request = request
        return request

    async def at_request(self, check):
        async def request_once(identity, step):
            self.assertEqual(identity, self.identity)
            request = self.reserve_attempt_fixture(step)
            await check(request)
            return ModelOutcome(step.model_step_id, "stale", request["attempt_id"], error_code="FIXTURE_UNSETTLED")

        with patch.object(self.runtime, "request_model_once", side_effect=request_once):
            await self.next_segment()

    async def test_explicit_original_send_uses_owned_attempt_provider_and_default_stays_closed(self):
        async def check(request):
            with patch.object(self.store, "read_internal", side_effect=AssertionError("default source I/O")):
                with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_DISPATCH_NOT_ENABLED"):
                    self.default.factory(request)
            self.assertEqual(self.factories, [])
            original = canonical_bytes(request)
            owned = self.explicit.factory(request)
            try:
                self.assertIs(type(owned.transport), AttemptLangChainTransport)
                self.assertIs(owned.http_transport.inner, self.offline)
                self.assertEqual(self.credentials.bindings, [])
                with patch.object(owned.provider, "project_request", wraps=owned.provider.project_request) as projector:
                    self.explicit.check(request, owned)
                    loop, notified = asyncio.get_running_loop(), threading.Event()
                    responsive = []

                    def measured(*args, **kwargs):
                        loop.call_soon_threadsafe(notified.set)
                        responsive.append(notified.wait(1))
                        return measure_dispatch(*args, **kwargs)

                    with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
                        result = await owned.request(request)
                    self.assertEqual(responsive, [True])
                    self.assertGreaterEqual(projector.call_count, 2)
                validate_attempt_result(result, request=request)
                self.assertEqual((result["status"], result["attempt_no"]), ("completed", 101))
                self.assertEqual(result["usage"]["input_tokens"] + result["usage"]["output_tokens"], 20)
                self.assertEqual(len(self.offline.requests[0].content), owned.measurement.request_bytes)
                self.assertEqual(canonical_bytes(request), original)
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
                    self.default.check(request, owned)
                with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_DISPATCH_NOT_ENABLED"):
                    owned.spec.require_sendable()
            finally:
                await owned.aclose()
                await owned.aclose()
            self.assertEqual((len(self.offline.requests), self.offline.closes), (1, 1))

        await self.at_request(check)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_DISPATCH_SEGMENT_REQUIRED"):
            self.sources.load_compaction_dispatch(self.attempt_request, scheduler=self.scheduler)
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT status,local_retirement_ref,result FROM model_attempts").fetchone()
            self.assertEqual(tuple(attempt), ("reserved", None, None))
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])

    async def test_mixed_request_and_durable_receipt_damage_reject_before_external_allocation(self):
        async def check(request):
            with graph_dispatch(replace(self.position, checkpoint_id="foreign_checkpoint")):
                with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_GRAPH_ORIGIN_REQUIRED"):
                    self.explicit.factory(request)
            for mutate in (lambda value: value.update(contract_version="model.v2", attempt_no=1),
                           lambda value: value.update(attempt_no=102),
                           lambda value: value["step"].update(expected_step_version=True),
                           lambda value: value["step"]["model_profile"].update(adapter_version="langchain_models_v1")):
                changed = deepcopy(request)
                mutate(changed)
                with self.assertRaises((AdmissionDenied, ContractError)):
                    self.explicit.factory(changed)
            for scope, key, code in (("logical_step:", self.compaction.summary_request.request_id, "LOGICAL_MODEL_RECEIPT_CORRUPT"),
                    ("compaction_selection:", self.compaction.original_request.request_id, "COMPACTION_MODEL_REQUEST_CORRUPT")):
                scope += self.identity.run_id
                with self.db.transaction() as tx:
                    original = tx.execute("SELECT request_hash FROM command_receipts WHERE scope=? AND idempotency_key=?",
                                          (scope, key)).fetchone()[0]
                    tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope=? AND idempotency_key=?",
                               ("0" * 64, scope, key))
                    tx.commit()
                try:
                    with patch.object(self.store, "read_internal", side_effect=AssertionError("damaged source I/O")):
                        with self.assertRaisesRegex(StorageError, code):
                            self.explicit.factory(request)
                finally:
                    with self.db.transaction() as tx:
                        tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope=? AND idempotency_key=?",
                                   (original, scope, key))
                        tx.commit()
            self.assertEqual((self.factories, self.credentials.bindings, self.offline.requests), ([], [], []))
            with self.db.transaction() as tx:
                trigger = tx.execute("SELECT sql FROM sqlite_master WHERE name='immutable_model_step_input'").fetchone()[0]
                basis = tx.execute("SELECT basis FROM model_steps WHERE id=?", (request["step"]["model_step_id"],)).fetchone()[0]
                tx.execute("DROP TRIGGER immutable_model_step_input")
                tx.execute("UPDATE model_steps SET basis='[]' WHERE id=?", (request["step"]["model_step_id"],))
                tx.commit()
            try:
                with self.assertRaisesRegex(StorageError, "COMPACTION_MODEL_PREPARATION_CORRUPT"):
                    self.explicit.factory(request)
            finally:
                with self.db.transaction() as tx:
                    tx.execute("UPDATE model_steps SET basis=? WHERE id=?", (basis, request["step"]["model_step_id"]))
                    tx.execute(trigger)
                    tx.commit()
            self.assertEqual(self.factories, [])
            owned = self.explicit.factory(request)
            await owned.aclose()

        await self.at_request(check)

    async def test_input_change_during_artifact_read_is_rechecked_before_factory_allocation(self):
        async def check(request):
            read = self.store.read_internal
            changed = False

            def change_input(reference, *, run_id):
                nonlocal changed
                content = read(reference, run_id=run_id)
                if reference.artifact_id == self.compaction.context_ref.artifact_id and not changed:
                    changed = True
                    self.runtime.inputs.guidance(self.identity.run_id, {"kind": "guidance", "text": "New source"},
                                                 idempotency_key="dispatch_source_change")
                return content

            with patch.object(self.store, "read_internal", side_effect=change_input):
                with self.assertRaises(AdmissionDenied):
                    self.explicit.factory(request)
            self.assertTrue(changed)
            self.assertEqual((self.factories, self.credentials.bindings, self.offline.requests), ([], [], []))
            self.assertEqual(self.health.snapshot().status, "healthy")

        await self.at_request(check)


if __name__ == "__main__":
    unittest.main()
