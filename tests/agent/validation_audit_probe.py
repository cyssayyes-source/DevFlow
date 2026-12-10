"""Opt-in boundary attribution on the unchanged offline four-role consumer.

Run with python -m tests.agent.validation_audit_probe --output <new-directory>.
Only fixture data is exercised; reports contain hashes and timings, not payloads.
"""

import asyncio
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import wraps
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
from threading import local
from time import perf_counter, process_time
from unittest.mock import patch

from contracts import validation
from devflow.tools.validation import SchemaCatalog
from tests.agent import role_responsiveness_probe as probe


def distribution(values):
    ordered = sorted(values)
    return {"count": len(ordered), "total_seconds": sum(ordered),
            **{name: ordered[max(0, math.ceil(len(ordered) * fraction) - 1)] if ordered else None
               for name, fraction in (("p50", .50), ("p95", .95), ("p99", .99), ("max", 1))}}


def main():
    output = Path(sys.argv[sys.argv.index("--output") + 1])
    samples, callers, documents = defaultdict(list), Counter(), Counter()
    loop_lag, catalog_samples = [], []
    state = local()
    original = validation.validate
    compile_method = "_compiled" if hasattr(SchemaCatalog, "_compiled") else "compile"
    original_compile = getattr(SchemaCatalog, compile_method)
    original_check = SchemaCatalog.check_document
    catalog_checks = 0

    @wraps(original)
    def measured(reference, instance, definition=None, *, version=1):
        name = f"{version}:{reference}" + (f"#{definition}" if definition else "")
        frames, frame = [], sys._getframe(1)
        while frame is not None and len(frames) < 8:
            filename = frame.f_code.co_filename.replace("\\", "/")
            if "/devflow/" in filename:
                frames.append(filename.split("/devflow/", 1)[1] + ":" + frame.f_code.co_name)
            frame = frame.f_back
        callers[(name, " <- ".join(frames))] += 1
        if definition == "ModelOutput":
            digest = sha256(json.dumps(instance, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            documents[digest] += 1
        depth = getattr(state, "depth", 0)
        state.depth = depth + 1
        started = perf_counter()
        try:
            return original(reference, instance, definition, version=version)
        finally:
            samples[(name, depth)].append(perf_counter() - started)
            state.depth = depth

    def compile_schema(self, reference):
        started = perf_counter()
        try:
            return original_compile(self, reference)
        finally:
            catalog_samples.append(perf_counter() - started)

    def check_schema(self, schema):
        nonlocal catalog_checks
        catalog_checks += 1
        return original_check(self, schema)

    original_test = probe.RoleResponsivenessProbe.test_original_full_role_path

    async def heartbeat():
        while True:
            started = perf_counter()
            await asyncio.sleep(.01)
            loop_lag.append(max(0., perf_counter() - started - .01))

    async def observed_test(self):
        task = asyncio.create_task(heartbeat())
        await asyncio.sleep(0)
        try:
            await original_test(self)
        finally:
            await asyncio.sleep(0)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    before_cache = validation.validator.cache_info()._asdict()
    started, cpu = perf_counter(), process_time()
    with ExitStack() as stack:
        for name, module in tuple(sys.modules.items()):
            if module is not None and (name.startswith("devflow.") or name.startswith("contracts.")):
                for attr, value in tuple(vars(module).items()):
                    if value is original:
                        stack.enter_context(patch.object(module, attr, measured))
        stack.enter_context(patch.object(SchemaCatalog, compile_method, compile_schema))
        stack.enter_context(patch.object(SchemaCatalog, "check_document", check_schema))
        stack.enter_context(patch.object(probe.RoleResponsivenessProbe, "test_original_full_role_path", observed_test))
        result = probe.main()
    report = {"format": "devflow.validation-audit.v1", "exit_code": result,
        "wall_seconds": perf_counter() - started, "cpu_seconds": process_time() - cpu,
        "counting": "contracts.validate entry calls; jsonschema recursive descent is excluded",
        "percentiles": "nearest-rank per-call and heartbeat samples, not end-to-end percentiles",
        "schema_calls": [{"schema": name, "entry_depth": depth, **distribution(values)}
                         for (name, depth), values in sorted(samples.items())],
        "callers": [{"schema": key[0], "stack": key[1], "calls": count}
                    for key, count in callers.most_common()],
        "model_output_documents": dict(documents),
        "validator_cache_before": before_cache,
        "validator_cache_after": validation.validator.cache_info()._asdict(),
        "probe_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "tool_compile_method": compile_method,
        "tool_compile": distribution(catalog_samples), "tool_schema_checks": catalog_checks,
        "loop_lag": distribution(loop_lag)}
    (output / "validation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("exit_code", "wall_seconds", "cpu_seconds", "loop_lag",
                                                "validator_cache_after", "model_output_documents")}))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
