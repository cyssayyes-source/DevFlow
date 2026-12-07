"""Overflow never substitutes for complete replay and projected JSON validation."""

from dataclasses import replace
import json
import unittest
from unittest.mock import Mock

from contracts.validation import loads
from devflow.context.builder import (
    ContextError, DeterministicContextBuilder, ValidatedRequestOverflow,
)
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.projected_request import projected_request_bytes
from devflow.runtime.ports.context import CapacityPolicy, ContextUnit, SourceVersion
from tests.context.test_builder_v2 import NOW, build_arguments
from tests.context.test_meter import exposure as legacy_exposure, meter as legacy_meter
from tests.context.test_meter_v2 import meter as generic_meter
from tests.models.generic_fixtures import make_generic_provider
from tests.models.provider_fixtures import make_provider, wrapper


class RequestOverflowTests(unittest.IsolatedAsyncioTestCase):
    def test_complete_request_count_matches_wire_encoding_without_retained_bytes(self):
        body = {"input": ["\u4e2d\u6587\U0001f680", "quotes: \"\\\n", True, None, -7, 1e-12],
                "padding": "x" * (8 * 1024 * 1024 + 1)}
        expected = len(json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        self.assertEqual(projected_request_bytes(body), expected)

    async def test_both_meters_validate_late_json_and_history_before_certifying_overflow(self):
        padding = "x" * (8 * 1024 * 1024 + 1)
        nested = None
        for _ in range(65):
            nested = [nested]
        cyclic = []
        cyclic.append(cyclic)
        for generic in (False, True):
            values = await (make_generic_provider("deepseek") if generic else make_provider("deepseek"))
            adapter, request, artifacts = values[:3]
            self.addAsyncCleanup(adapter.aclose)
            bundle = loads(await artifacts.read(request["step"]["input_ref"]))
            if generic:
                args = build_arguments(request, bundle, values[-1])
                request_meter = generic_meter(adapter, request, artifacts)
                builder = GenericContextBuilder(request_meter, tool_exposure_ref=request["step"]["tool_exposure_ref"])
            else:
                source = SourceVersion("source_goal", bundle["context"]["workspace_id"], 1, 1, "a" * 64)
                args = {
                    "assembly_id": "assembly_legacy", "context": bundle["context"],
                    "model_profile": bundle["model_profile"], "role": "actor",
                    "units": (ContextUnit("goal", 0, tuple(bundle["messages"]), (source.source_id,), True, 100),),
                    "sources": (source,), "exposure": legacy_exposure(bundle["model_profile"]),
                    "capacity": CapacityPolicy(32768, 24000, 4096, 1024), "server_now": NOW,
                }
                request_meter = legacy_meter(adapter, request, artifacts)
                builder = DeterministicContextBuilder(request_meter)
            baseline = builder.build(**args)
            goal = args["units"][0]
            optional = ContextUnit("optional", 1, (wrapper(content="expand this optional unit"),), goal.source_ids, False, 0)
            args["units"] = (goal, optional)
            original = adapter.project_request

            def projected(document, **kwargs):
                body = original(document, **kwargs)
                if any(item["message"]["content"] == "expand this optional unit" for item in document["messages"]):
                    body["padding"] = padding
                    if changed == "no_history":
                        body.pop("messages")
                    elif changed != "valid":
                        body["late_value"] = changed
                return body

            adapter.project_request = projected
            for changed in ("valid", float("inf"), "\ud800", nested, cyclic, {1: "one", "1": "duplicate"}):
                with self.subTest(generic=generic, change=type(changed).__name__):
                    if changed == "valid":
                        oversized = {**bundle, "messages": list(optional.messages)}
                        with self.assertRaises(ValidatedRequestOverflow) as raised:
                            request_meter.measure(oversized, args["exposure"])
                        self.assertGreater(raised.exception.measurement.request_bytes, len(padding))
                        result = builder.build(**args)
                        self.assertEqual(result.input_bytes, baseline.input_bytes)
                        self.assertEqual(result.measurement, baseline.measurement)
                        self.assertEqual(loads(result.manifest_bytes)["units"][1]["reason"], "capacity")
                    else:
                        with self.assertRaises(ContextError) as raised:
                            builder.build(**args)
                        self.assertEqual(raised.exception.code, "CONTEXT_INVALID")
                        self.assertNotIsInstance(raised.exception, ValidatedRequestOverflow)
            changed = "no_history"
            with self.assertRaises(ContextError) as raised:
                builder.build(**args)
            self.assertEqual(raised.exception.code, "CONTEXT_CAPABILITY_UNAVAILABLE")

    async def test_uncertified_capacity_error_or_foreign_overflow_measurement_is_not_omitted(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        self.addAsyncCleanup(adapter.aclose)
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        args = build_arguments(request, bundle, fixture)
        request_meter = generic_meter(adapter, request, artifacts)
        measurement = request_meter.measure(bundle, args["exposure"])
        goal = args["units"][0]
        args["units"] += (ContextUnit("optional", 1, (wrapper(content="optional"),), goal.source_ids, False, 0),)
        for error, code in (
            (ContextError("CONTEXT_LIMIT_EXCEEDED", "Capacity is not proof of valid replay"), "CONTEXT_LIMIT_EXCEEDED"),
            (ValidatedRequestOverflow(replace(measurement, profile_sha256="0" * 64)), "CONTEXT_CAPABILITY_UNAVAILABLE"),
            (ValidatedRequestOverflow(replace(measurement, request_bytes=-1)), "CONTEXT_CAPABILITY_UNAVAILABLE"),
        ):
            def measure(document, snapshot):
                if any(item["message"]["content"] == "optional" for item in document["messages"]):
                    raise error
                return measurement

            builder = GenericContextBuilder(Mock(measure=measure), tool_exposure_ref=request["step"]["tool_exposure_ref"])
            with self.subTest(code=code), self.assertRaises(ContextError) as raised:
                builder.build(**args)
            self.assertEqual(raised.exception.code, code)


if __name__ == "__main__":
    unittest.main()
