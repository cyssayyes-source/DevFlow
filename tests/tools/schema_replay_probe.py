"""Replay identical tool payloads against a local Git baseline and current code."""

import argparse
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter
from types import ModuleType
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.tools import validation
from tests.agent.validation_audit_probe import distribution
from tests.tools.test_harness import HarnessFixture


async def measure(module, fixture, cases):
    catalog = module.SchemaCatalog(fixture.artifacts.read)
    reference = fixture.definition["input_schema"]
    constructor, checks = module.Draft202012Validator, module.Draft202012Validator.check_schema
    compile_count, check_count = 0, 0

    def compile_schema(*args, **kwargs):
        nonlocal compile_count
        compile_count += 1
        return constructor(*args, **kwargs)

    def check_schema(*args, **kwargs):
        nonlocal check_count
        check_count += 1
        return checks(*args, **kwargs)

    compile_schema.check_schema = check_schema
    samples, lag, outcomes = [], [], []

    async def heartbeat():
        while True:
            started = perf_counter()
            await asyncio.sleep(.001)
            lag.append(max(0., perf_counter() - started - .001))

    monitor = asyncio.create_task(heartbeat())
    await asyncio.sleep(0)
    start = perf_counter()
    try:
        with patch.object(module, "Draft202012Validator", compile_schema):
            for _ in range(100):
                for payload in cases:
                    value = deepcopy(payload)
                    begin = perf_counter()
                    try:
                        catalog.validate(reference, value, 1024)
                    except ContractError as error:
                        outcomes.append(error.code)
                    else:
                        outcomes.append("accepted")
                    samples.append(perf_counter() - begin)
                await asyncio.sleep(0)
        await asyncio.sleep(.002)
    finally:
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass
    return {"calls": distribution(samples), "wall_seconds": perf_counter() - start,
            "loop_lag": distribution(lag), "root_validator_builds": compile_count,
            "schema_checks": check_count, "outcomes": outcomes}


async def run(options):
    source = subprocess.run(["git", "show", options.baseline + ":backend/src/devflow/tools/validation.py"],
                            check=True, capture_output=True).stdout
    baseline = ModuleType("baseline_tool_validation")
    exec(compile(source, "baseline_tool_validation.py", "exec"), baseline.__dict__)
    fixture = HarnessFixture()
    cases = [{"text": "ok"}, {"text": ""}, {"text": "x" * 32}, {"text": "x" * 33},
             {"text": True}, {"text": 1}, {"text": None}, {}, {"text": "ok", "extra": 1}]
    results = []
    for sample in range(3):
        for name, module in (("before", baseline), ("after", validation)):
            result = await measure(module, fixture, cases)
            results.append({"sample": sample + 1, "implementation": name, **result})
    expected = ["accepted"] * 3 + ["TOOL_SCHEMA_VALIDATION_FAILED"] * 6
    assert all(result["outcomes"] == expected * 100 for result in results)
    for result in results:
        result.pop("outcomes")
    report = {"baseline": options.baseline, "baseline_source_sha256": sha256(source).hexdigest(),
              "fixture_sha256": sha256(validation.canonical_bytes(cases)).hexdigest(),
              "schema_sha256": fixture.definition["input_schema"]["sha256"],
              "outcomes_match": True, "samples": results,
              "note": "Per-call nearest-rank percentiles; no network, disk IO, or dispatch; not product acceptance."}
    options.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
