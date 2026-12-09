"""Opt-in notification measurements across the original four-role success path."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.agent.prepare_responsiveness_probe import PreparationProbe, source_snapshot
from tests.models import test_logical_owner_success as support


METHODS = (
    "prepare_logical_model_step", "load_role_decision", "current_decision_basis",
    "plan_snapshot", "load_plan_proposal", "accept_plan", "acceptance_evidence",
    "accept_step", "completion_ready", "stage_completion",
)


class RoleResponsivenessProbe(unittest.IsolatedAsyncioTestCase):
    output = None
    profiling = False
    report = None

    async def asyncSetUp(self):
        self.case = support.DeepSeekLogicalOwnerSuccessTests()
        self.case.addCleanup, self.case.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.case.enterContext = self.enterContext
        await self.case.asyncSetUp()
        self.preparations = []

    async def measured(self, method, original, *args, **kwargs):
        invocation = len(self.preparations)
        completed_responses = len(self.case.f.requests)

        async def invoke(_identity, _request):
            return await original(*args, **kwargs)

        try:
            return await PreparationProbe.measured_prepare(self, invoke, None, SimpleNamespace(role=method))
        finally:
            # Keep the original B121 notification/retirement mechanism unchanged.
            if len(self.preparations) > invocation:
                sample = self.preparations[-1]
                sample["method"] = sample.pop("role")
                sample["callback_before_return"] = sample.pop("callback_before_prepare_return")
                sample["completed_fixture_responses_at_entry"] = completed_responses
                print(json.dumps(sample, allow_nan=False), flush=True)

    async def test_original_full_role_path(self):
        build = self.case.f.build

        def measured_build():
            owner = build()
            for method in METHODS:
                original = getattr(owner.runtime, method)

                async def wrapped(*args, _method=method, _original=original, **kwargs):
                    return await self.measured(_method, _original, *args, **kwargs)

                self.enterContext(patch.object(owner.runtime, method, new=wrapped))
            return owner

        with patch.object(self.case.f, "build", side_effect=measured_build):
            await self.case.test_last_logical_report_preserves_stream_originals_and_unique_terminal_result()
        type(self).report = {"samples": self.preparations, "physical_fixture_requests": 4,
            "original_http_closes": [1, 1, 1, 1], "terminal_status": "succeeded",
            "validation_status": "not_run", "workspace_claim_released": True,
            "public_control_latency_measured": False, "performance_acceptance": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", action="store_true", help="Loop-thread cProfile adds measurement overhead")
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=False)
    RoleResponsivenessProbe.output = options.output.resolve()
    RoleResponsivenessProbe.profiling = options.profile
    before = source_snapshot()
    support.setUpModule()
    case = RoleResponsivenessProbe("test_original_full_role_path")
    started = perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([case]))
    after = source_snapshot()
    report = {"format": "devflow.role-responsiveness-probe.v1", "source_before": before,
        "source_after": after, "source_binding_unchanged": before == after,
        "packages": {name: version(name) for name in ("langgraph", "langgraph-checkpoint-sqlite",
            "jsonschema", "langchain-openai", "langchain-deepseek")},
        "profiled": options.profile, "elapsed_seconds": perf_counter() - started,
        "tests_run": result.testsRun, "skipped": len(result.skipped),
        "functional_passed": result.wasSuccessful() and not result.skipped,
        "evidence": RoleResponsivenessProbe.report,
        "samples": getattr(case, "preparations", [])}
    (options.output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return 0 if report["functional_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
