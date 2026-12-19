from __future__ import annotations

import asyncio
import hashlib
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import patch

from referencing.exceptions import Unresolvable
from jsonschema import Draft202012Validator

from contracts.validation import ContractError
from devflow.tools.executor import ToolExecutor
from devflow.tools.hooks import BoundedTraceQueue, ProjectionIntegrityHook
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import SchemaCatalog, canonical_bytes, digest


class MemoryArtifacts:
    """Test-only immutable store; production must inject A's artifact capability."""

    def __init__(self):
        self.objects = {}

    def put(self, value):
        raw = canonical_bytes(value)
        sha = hashlib.sha256(raw).hexdigest()
        ref = {"artifact_id": "artifact_" + sha, "sha256": sha, "size_bytes": len(raw), "classification": "restricted_raw"}
        self.objects[ref["artifact_id"]] = raw
        return ref

    def read(self, ref, maximum):
        raw = self.objects[ref["artifact_id"]]
        if len(raw) > maximum:
            raise ContractError("Artifact limit exceeded")
        return raw


class Gate:
    def __init__(self, expected):
        self.expected = deepcopy(expected)
        self.consumed = False
        self.cancelled = False

    def claim(self, invocation):
        if invocation != self.expected or self.consumed or self.cancelled:
            return False
        self.consumed = True
        return True

    def stopped(self, invocation):
        return self.cancelled


class HarnessFixture:
    def __init__(self):
        self.artifacts = MemoryArtifacts()
        self.evidence = self.artifacts.put({"observed": True})
        self.availability_status = "enabled"
        schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:devflow:test:echo",
                  "type": "object", "additionalProperties": False, "required": ["text"],
                  "properties": {"text": {"type": "string", "maxLength": 32}}}
        schema_artifact = self.artifacts.put(schema)
        schema_ref = {"schema_id": schema["$id"], "sha256": schema_artifact["sha256"], "document_ref": schema_artifact}
        self.definition = {"tool_id": "native.echo", "version": 1,
            "origin": {"kind": "native", "handler_key": "echo", "implementation_digest": "a" * 64},
            "description_ref": self.evidence, "input_schema": schema_ref, "output_schema": schema_ref,
            "required_capabilities": ["test_echo"], "effect_profile_ref": self.evidence, "permission_profile_ref": self.evidence,
            "recovery_class": "read_only", "verifier_profile_ref": None, "execution_modes": ["controlled_local"],
            "cancellation": "cooperative", "limits": {"timeout_ms": 1000, "max_argument_bytes": 1024,
                "max_result_bytes": 1024, "max_artifact_bytes": 4096, "max_items": 10}}
        self.tool = self.ref(self.definition)
        self.registry = ToolRegistry(self.artifacts.read, self.availability)
        self.registry.register(self.tool)
        manifest = {"catalog_id": "catalog_test", "version": 1, "tools": [self.tool]}
        self.catalog = {"catalog_id": "catalog_test", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": self.artifacts.put(manifest)}
        args = {"text": "hello"}
        self.invocation = {"run_id": "run_test", "workspace_id": "workspace_test", "execution_epoch": 1,
            "call_id": "call_test", "tool": self.tool, "arguments_ref": self.artifacts.put(args), "arguments_hash": digest(args),
            "execution_policy_digest": "b" * 64, "execution_workspace_ref": self.evidence, "reservation_ref": self.evidence,
            "deadline_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(), "limits": deepcopy(self.definition["limits"])}
        self.gate = Gate(self.invocation)
        self.started = 0
        self.executor = ToolExecutor(self.registry, self.artifacts.read, self.gate,
            lambda invocation, reason, result: self.artifacts.put({"reason": reason}),
            execution_mode="controlled_local", capabilities=frozenset({"test_echo"}))

    def ref(self, definition):
        return {"tool_id": definition["tool_id"], "version": definition["version"],
                "definition_digest": digest(definition), "definition_ref": self.artifacts.put(definition)}

    def availability(self, tool):
        return {"tool": tool, "status": self.availability_status, "revision": 1, "evidence_ref": self.evidence}

    async def echo(self, invocation, arguments, control):
        control.check()
        self.started += 1
        return {"kind": "completed", "call_id": invocation["call_id"], "tool": invocation["tool"],
                "evidence_ref": self.evidence, "data_ref": self.artifacts.put(arguments),
                "outcome": "succeeded", "error_code": None, "truncated": False}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.f = HarnessFixture()

    def test_immutable_registration_and_version_conflict(self):
        f = self.f
        result = f.registry.register(f.tool)
        result["definition_digest"] = "d" * 64
        self.assertEqual(f.registry.definition(f.tool), f.definition)
        changed = deepcopy(f.definition)
        changed["cancellation"] = "unsupported"
        with self.assertRaisesRegex(ContractError, "cannot be replaced"):
            f.registry.register(f.ref(changed))

    def test_duplicate_artifact_returns_canonical_reference(self):
        f = self.f
        alias = deepcopy(f.tool)
        alias["definition_ref"]["artifact_id"] = "artifact_alias"
        f.artifacts.objects["artifact_alias"] = f.artifacts.objects[f.tool["definition_ref"]["artifact_id"]]
        canonical = f.registry.register(alias)
        self.assertEqual(canonical, f.tool)
        self.assertEqual(f.registry.definition(canonical), f.definition)

    def test_hash_mismatch_is_rejected(self):
        ref = deepcopy(self.f.tool)
        ref["definition_digest"] = "0" * 64
        with self.assertRaises(ContractError):
            self.f.registry.register(ref)

    def test_schema_mutation_is_rejected_even_after_cache_hit(self):
        f = self.f
        ref = f.definition["input_schema"]
        f.registry.schemas.compile(ref)
        f.artifacts.objects[ref["document_ref"]["artifact_id"]] = b"{}"
        with self.assertRaises(ContractError):
            f.registry.schemas.compile(ref)

    def test_compiler_caller_cannot_mutate_cached_schema(self):
        f = self.f
        ref = f.definition["input_schema"]
        f.registry.schemas.compile(ref).schema["properties"]["text"]["maxLength"] = 1000
        with self.assertRaises(ContractError):
            f.registry.schemas.validate(ref, {"text": "x" * 100}, 1024)

    def test_validation_reuses_compiler_but_reads_artifact_on_every_call(self):
        f = self.f
        reader = unittest.mock.Mock(wraps=f.artifacts.read)
        catalog = SchemaCatalog(reader)
        ref = f.definition["input_schema"]
        with patch("devflow.tools.validation.Draft202012Validator", wraps=Draft202012Validator) as compiler:
            for _ in range(4):
                catalog.validate(ref, {"text": "ok"}, 1024)
            self.assertEqual(compiler.call_count, 1)
            self.assertEqual(compiler.check_schema.call_count, 1)
        self.assertEqual(reader.call_count, 4)
        catalog.document(ref)["properties"]["text"]["maxLength"] = 1000
        with self.assertRaises(ContractError):
            catalog.validate(ref, {"text": "x" * 100}, 1024)
        f.artifacts.objects[ref["document_ref"]["artifact_id"]] = b"{}"
        with self.assertRaises(ContractError) as error:
            catalog.validate(ref, {"text": "ok"}, 1024)
        self.assertEqual(error.exception.code, "ARTIFACT_INTEGRITY_FAILED")

    def test_schema_update_uses_new_digest_and_lru_does_not_replace_old_versions(self):
        f = self.f
        catalog = SchemaCatalog(f.artifacts.read, cache_size=1)
        old = f.definition["input_schema"]
        changed = catalog.document(old)
        changed["properties"]["text"]["maxLength"] = 2
        artifact = f.artifacts.put(changed)
        new = {"schema_id": changed["$id"], "sha256": artifact["sha256"], "document_ref": artifact}
        with patch.object(catalog, "check_document", wraps=catalog.check_document) as check:
            with self.assertRaises(ContractError):
                catalog.validate(new, {"text": "long"}, 1024)
            catalog.validate(new, {"text": "ok"}, 1024)
            catalog.validate(old, {"text": "long"}, 1024)
            self.assertEqual(check.call_count, 2)
        with self.assertRaises(ContractError):
            catalog.validate({**old, "schema_id": "urn:wrong"}, {"text": "ok"}, 1024)
        with self.assertRaises(ContractError):
            catalog.validate(new, {"text": "ok", "extra": True}, 1024)
        self.assertEqual(len(catalog._cache), 1)

    def test_shared_schema_compilation_is_safe_across_threads(self):
        f = self.f
        catalog = SchemaCatalog(f.artifacts.read)
        with patch.object(catalog, "check_document", wraps=catalog.check_document) as check:
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _: catalog.validate(f.definition["input_schema"], {"text": "ok"}, 1024), range(12)))
            self.assertEqual(check.call_count, 1)

    def test_schema_subset_rejects_external_regex_and_unbounded_objects(self):
        for schema in ({"$ref": "https://example.invalid/schema"}, {"type": "string", "pattern": "(a+)+$", "maxLength": 32},
                       {"type": "array", "items": {"type": "integer"}}, {"type": "object"}):
            with self.subTest(schema=schema):
                schema["$id"] = "urn:test:rejected"
                ref = self.f.artifacts.put(schema)
                with self.assertRaises(ContractError):
                    SchemaCatalog(self.f.artifacts.read).compile({"schema_id": schema["$id"], "sha256": ref["sha256"], "document_ref": ref})

    def test_nested_references_rejected_regardless_of_parent_type(self):
        reference = {"$ref": "https://example.invalid/forbidden-schema"}
        for keyword, value in (("properties", {"hidden": reference}), ("items", reference),
                               ("additionalProperties", reference)):
            with self.subTest(keyword=keyword), patch("urllib.request.urlopen") as network:
                f = HarnessFixture()
                schema = {"$id": "urn:test:hidden-reference", "type": "string", "maxLength": 32, keyword: value}
                artifact = f.artifacts.put(schema)
                definition = deepcopy(f.definition)
                definition["tool_id"] = "native.hidden_ref"
                definition["input_schema"] = {"schema_id": schema["$id"], "sha256": artifact["sha256"], "document_ref": artifact}
                with self.assertRaises(ContractError) as raised:
                    f.registry.register(f.ref(definition))
                self.assertEqual(raised.exception.code, "TOOL_SCHEMA_UNSUPPORTED")
                network.assert_not_called()

    def test_nullable_types_keep_every_non_null_constraint(self):
        for kind, constraints, valid, invalid in (
            ("string", {"maxLength": 2}, "ok", "long"),
            ("integer", {"minimum": 1}, 1, 0),
            ("number", {"maximum": 2}, 1.5, 3),
            ("boolean", {}, False, 0),
            ("array", {"items": {"type": "integer"}, "maxItems": 1}, [1], [1, 2]),
            ("object", {"properties": {"x": {"type": "integer"}}, "required": ["x"],
                        "additionalProperties": False}, {"x": 1}, {"x": 1, "y": 2}),
        ):
            for types in ([kind, "null"], ["null", kind]):
                with self.subTest(types=types):
                    schema = {"$id": "urn:test:nullable", "type": types, **constraints}
                    artifact = self.f.artifacts.put(schema)
                    ref = {"schema_id": schema["$id"], "sha256": artifact["sha256"], "document_ref": artifact}
                    catalog = SchemaCatalog(self.f.artifacts.read)
                    for cached in (False, True):
                        with self.subTest(cached=cached):
                            catalog.validate(ref, None, 1024)
                            catalog.validate(ref, valid, 1024)
                            with self.assertRaises(ContractError):
                                catalog.validate(ref, invalid, 1024)

    def test_nullable_schemas_do_not_enable_unions_unbounded_values_or_references(self):
        rejected = [
            {"type": []}, {"type": ["null"]}, {"type": ["null", "null"]},
            {"type": ["string", "integer"], "maxLength": 2},
            {"type": ["string", "integer", "null"], "maxLength": 2},
            {"type": [{"type": "string"}, "null"]}, {"type": ["invalid", "null"]},
            {"type": ["string", "null"]}, {"type": ["array", "null"], "items": {"type": "integer"}},
            {"type": ["object", "null"]},
            {"type": ["string", "null"], "maxLength": 2, "oneOf": [{"type": "null"}]},
            {"type": ["object", "null"], "additionalProperties": False,
             "properties": {"hidden": {"$ref": "https://example.invalid/schema"}}},
        ]
        for schema in rejected:
            with self.subTest(schema=schema):
                schema = {"$id": "urn:test:bad-nullable", **schema}
                artifact = self.f.artifacts.put(schema)
                with self.assertRaises(ContractError) as raised:
                    SchemaCatalog(self.f.artifacts.read).compile({"schema_id": schema["$id"],
                        "sha256": artifact["sha256"], "document_ref": artifact})
                self.assertEqual(raised.exception.code, "TOOL_SCHEMA_UNSUPPORTED")

    def test_cold_and_cached_validators_cannot_retrieve_remote_schemas(self):
        f = self.f
        catalog = SchemaCatalog(f.artifacts.read)
        for cached in (False, True):
            with self.subTest(cached=cached), patch("urllib.request.urlopen") as network:
                validator = catalog.compile(f.definition["input_schema"])
                # Exercise the resolver independently of the subset check.
                validator.schema["properties"]["text"] = {"$ref": "https://example.invalid/forbidden-schema"}
                with self.assertRaises(Unresolvable):
                    list(validator.iter_errors({"text": "hello"}))
                network.assert_not_called()

    def test_catalog_membership_and_exposure_are_fixed(self):
        f = self.f
        exposure = {"catalog": f.catalog, "role": "actor", "profile_digest": "c" * 64,
                    "entries": [{"provider_name": "echo_1", "tool": f.tool, "provider_schema_ref": f.evidence}]}
        self.assertEqual(f.registry.resolve_exposure(exposure, "echo_1"), f.tool)
        with self.assertRaises(ContractError):
            f.registry.resolve_exposure(exposure, "new_name")
        exposure["role"] = "planner"
        self.assertEqual(f.registry.resolve_exposure(exposure, "echo_1"), f.tool)
        exposure["role"] = "reporter"
        with self.assertRaises(ContractError):
            f.registry.resolve_exposure(exposure, "echo_1")
        exposure["role"] = "actor"
        exposure["entries"].append(deepcopy(exposure["entries"][0]))
        with self.assertRaises(ContractError):
            f.registry.resolve_exposure(exposure, "echo_1")

    def test_disabled_definition_remains_readable(self):
        f = self.f
        f.availability_status = "disabled"
        self.assertEqual(f.registry.availability(f.tool)["status"], "disabled")
        self.assertEqual(f.registry.resolve(f.catalog, f.tool), f.definition)

    def test_json_complexity_and_nonfinite_are_rejected(self):
        for value in (float("nan"), "\ud800", [0] * 10001, (1, 2)):
            with self.assertRaises(ContractError):
                canonical_bytes(value)

    def test_aggregate_oversize_rejected_before_encoding(self):
        with patch("devflow.tools.validation.json.JSONEncoder.iterencode") as encode:
            with self.assertRaises(ContractError):
                canonical_bytes(["x" * 1024] * 100, 1024)
            encode.assert_not_called()


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = HarnessFixture()

    async def test_generic_handler_and_duplicate_reservation(self):
        f = self.f
        f.executor.register_handler("echo", "a" * 64, f.echo)
        result = await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(result["outcome"], "succeeded")
        with self.assertRaises(ContractError):
            await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(f.started, 1)

    async def test_tampered_arguments_or_reservation_never_execute(self):
        for field, value in (("arguments_hash", "0" * 64), ("call_id", "call_forged"), ("execution_epoch", 2)):
            f = HarnessFixture()
            f.executor.register_handler("echo", "a" * 64, f.echo)
            invocation = deepcopy(f.invocation)
            invocation[field] = value
            with self.assertRaises(ContractError):
                await f.executor.execute(f.catalog, invocation)
            self.assertEqual(f.started, 0)

    async def test_cancellation_before_dispatch_and_expiry(self):
        for cancelled in (True, False):
            f = HarnessFixture()
            f.executor.register_handler("echo", "a" * 64, f.echo)
            f.gate.cancelled = cancelled
            if not cancelled:
                f.invocation["deadline_at"] = "2000-01-01T00:00:00Z"
            with self.assertRaises(ContractError):
                await f.executor.execute(f.catalog, f.invocation)
            self.assertFalse(f.gate.consumed)
            self.assertEqual(f.started, 0)

    async def test_handler_failure_and_invalid_result_preserve_unknown(self):
        for failure in (True, False):
            f = HarnessFixture()
            async def handler(invocation, arguments, control):
                f.started += 1
                if failure:
                    raise RuntimeError("sensitive exception text")
                return {"kind": "completed"}
            f.executor.register_handler("echo", "a" * 64, handler)
            result = await f.executor.execute(f.catalog, f.invocation)
            self.assertEqual(result["kind"], "unknown")
            self.assertNotIn("sensitive", str(result))
            self.assertEqual(f.started, 1)
            with self.assertRaises(ContractError):
                await f.executor.execute(f.catalog, f.invocation)

    async def test_result_store_failure_propagates_without_retry(self):
        f = self.f
        async def handler(*args):
            f.started += 1
            raise OSError("disk failure")
        def fail_store(*args):
            raise OSError("artifact store unavailable")
        f.executor._record_unknown = fail_store
        f.executor.register_handler("echo", "a" * 64, handler)
        with self.assertRaises(OSError):
            await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(f.started, 1)

    async def test_deadline_cancels_and_awaits_handler_cleanup(self):
        f = self.f
        f.invocation["limits"]["timeout_ms"] = 10
        f.gate.expected = deepcopy(f.invocation)
        cleaned = False
        async def handler(*args):
            nonlocal cleaned
            try:
                await asyncio.Event().wait()
            finally:
                cleaned = True
        f.executor.register_handler("echo", "a" * 64, handler)
        result = await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(result["kind"], "unknown")
        self.assertTrue(cleaned)

    async def test_handler_cannot_suppress_deadline_into_success(self):
        f = self.f
        f.invocation["limits"]["timeout_ms"] = 10
        f.gate.expected = deepcopy(f.invocation)
        async def handler(invocation, arguments, control):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return {"kind": "completed", "call_id": invocation["call_id"], "tool": invocation["tool"],
                    "evidence_ref": f.evidence, "data_ref": f.artifacts.put(arguments),
                    "outcome": "succeeded", "error_code": None, "truncated": False}
        f.executor.register_handler("echo", "a" * 64, handler)
        result = await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(result["kind"], "unknown")

    async def test_verified_outcomes_survive_a_late_stop_signal(self):
        for outcome in ("cancelled", "failed", "succeeded"):
            with self.subTest(outcome=outcome):
                f = HarnessFixture()
                expected = None
                async def handler(invocation, arguments, control):
                    nonlocal expected
                    expected = await f.echo(invocation, arguments, control)
                    expected["outcome"] = outcome
                    expected["error_code"] = None if outcome == "succeeded" else "TOOL_CANCELLED"
                    f.gate.cancelled = True
                    return expected
                f.executor.register_handler("echo", "a" * 64, handler)
                result = await f.executor.execute(f.catalog, f.invocation)
                self.assertEqual(result, expected)
                self.assertEqual(f.started, 1)

    async def test_verified_cancelled_outcome_survives_deadline_cleanup(self):
        f = self.f
        f.invocation["limits"]["timeout_ms"] = 10
        f.gate.expected = deepcopy(f.invocation)
        async def handler(invocation, arguments, control):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return {"kind": "completed", "call_id": invocation["call_id"], "tool": invocation["tool"],
                    "evidence_ref": f.evidence, "data_ref": f.artifacts.put(arguments),
                    "outcome": "cancelled", "error_code": "TOOL_TIMEOUT", "truncated": False}
        f.executor.register_handler("echo", "a" * 64, handler)
        result = await f.executor.execute(f.catalog, f.invocation)
        self.assertEqual(result["kind"], "completed")
        self.assertEqual(result["outcome"], "cancelled")
        self.assertEqual(result["error_code"], "TOOL_TIMEOUT")

    async def test_cancelled_result_still_requires_valid_identity_and_evidence(self):
        for tamper in ("call_id", "evidence"):
            with self.subTest(tamper=tamper):
                f = HarnessFixture()
                async def handler(invocation, arguments, control):
                    result = await f.echo(invocation, arguments, control)
                    result.update(outcome="cancelled", error_code="TOOL_CANCELLED")
                    if tamper == "call_id":
                        result["call_id"] = "call_wrong"
                    else:
                        result["evidence_ref"] = {**result["evidence_ref"], "sha256": "0" * 64}
                    f.gate.cancelled = True
                    return result
                f.executor.register_handler("echo", "a" * 64, handler)
                result = await f.executor.execute(f.catalog, f.invocation)
                self.assertEqual(result["kind"], "unknown")


class HookTests(unittest.IsolatedAsyncioTestCase):
    async def test_trace_queue_retains_the_checked_bytes_when_caller_changes_event(self):
        for mutation in ("raw_reference", "oversized_id"):
            with self.subTest(mutation=mutation):
                f = HarnessFixture()
                projection = {**f.evidence, "classification": "redacted_projection"}
                trace = {"event_id": "event_test", "trace_id": "trace_test", "span_id": "span_test",
                         "run_id": "run_test", "call_id": "call_test", "tool": f.tool,
                         "catalog_digest": f.catalog["catalog_digest"], "stage": "finished",
                         "occurred_at": datetime.now(timezone.utc).isoformat(), "duration_ms": 1,
                         "projection_ref": projection}
                expected = deepcopy(trace)
                queue = BoundedTraceQueue(capacity=1, max_event_bytes=4096)
                captured, changed = Event(), Event()

                def capture_bytes(value, maximum):
                    result = canonical_bytes(value, maximum)
                    captured.set()
                    if not changed.wait(5):
                        raise AssertionError("Caller mutation barrier was not released")
                    return result

                with patch("devflow.tools.hooks.canonical_bytes", side_effect=capture_bytes), ThreadPoolExecutor(max_workers=1) as worker:
                    offered = worker.submit(queue.offer, trace)
                    try:
                        self.assertTrue(captured.wait(5))
                        if mutation == "raw_reference":
                            trace["projection_ref"]["classification"] = "restricted_raw"
                        else:
                            trace["event_id"] = "e" * 32768
                    finally:
                        changed.set()
                    self.assertTrue(offered.result(timeout=5))
                self.assertEqual(queue.take(), expected)
                self.assertEqual(queue.dropped, 0)
                self.assertIsNone(queue.take())

    async def test_hook_only_accepts_verified_projection(self):
        f = HarnessFixture()
        projection = deepcopy(f.evidence)
        projection["classification"] = "redacted_projection"
        view = {"run_id": "run_test", "call_id": "call_test", "tool": f.tool,
                "arguments_projection_ref": projection, "execution_policy_digest": "b" * 64}
        hook = ProjectionIntegrityHook(f.artifacts.read)
        self.assertEqual(await hook.before_call(view), {"kind": "continue"})
        await hook.after_call(view, projection)
        with self.assertRaises(ContractError):
            await hook.after_call(view, f.evidence)
        view["arguments_projection_ref"] = f.evidence
        with self.assertRaises(ContractError):
            await hook.before_call(view)

    async def test_trace_overflow_and_raw_reference_are_dropped(self):
        f = HarnessFixture()
        projection = deepcopy(f.evidence)
        projection["classification"] = "redacted_projection"
        trace = {"event_id": "event_test", "trace_id": "trace_test", "span_id": "span_test",
                 "run_id": "run_test", "call_id": "call_test", "tool": f.tool,
                 "catalog_digest": f.catalog["catalog_digest"], "stage": "finished",
                 "occurred_at": datetime.now(timezone.utc).isoformat(), "duration_ms": 1,
                 "projection_ref": projection}
        queue = BoundedTraceQueue(capacity=1)
        self.assertTrue(queue.offer(trace))
        self.assertFalse(queue.offer(trace))
        self.assertEqual(queue.take(), trace)
        trace["projection_ref"] = f.evidence
        self.assertFalse(queue.offer(trace))
        self.assertEqual(queue.dropped, 2)
        self.assertIsNone(queue.take())


if __name__ == "__main__":
    unittest.main()
