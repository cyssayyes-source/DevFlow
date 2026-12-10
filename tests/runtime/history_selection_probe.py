"""Offline same-snapshot comparison; oversized cases are storage stress fixtures."""

import argparse
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter, process_time
import tracemalloc
from types import ModuleType
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite.database import _UnitOfWorkCursor
from devflow.runtime import sources
from devflow.runtime.ports.context import CapacityPolicy
from tests.runtime.support import RuntimeFixture, NOW
from tests.runtime.test_sources import Meter


class Fixture(RuntimeFixture, unittest.TestCase):
    def prepare(self, length):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.ids = tuple(f"history_{index:04}" for index in range(length))
        content = "Fixed offline history. " * 20
        with self.db.transaction() as tx:
            for identifier in self.ids:
                MessageRepository(self.db).create(tx, {
                    "id": identifier, "session_id": "first", "run_id": None, "role": "user", "status": "final",
                    "version": 1, "content": content, "content_hash": sha256(content.encode()).hexdigest(),
                    "content_offset": len(content), "created_at": NOW, "source_model_step_id": None,
                    "source_attempt_id": None, "source_input_entry_id": None, "based_input_seq": 0,
                    "context_revision": 0, "usage_class": "process", "superseded_reason": None})
            tx.commit()
        request = {"text": "Continue fixed history", "source_message_ids": list(self.ids[:100]),
            "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                       "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                       "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.service.prepare("first", request, binding=self.binding, catalog=self.catalog,
            graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
        self.run = self.service.create("first", request, idempotency_key="history-probe", prepared=prepared)
        self.identity = self.scheduler.schedule(self.run["id"])
        if length > 100:
            # Only this disposable fixture exceeds API and ordinal CHECK limits.
            with self.db.transaction() as tx:
                row = tx.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()
                document = loads(row[0])
                document["source_messages"] = self.service._sources(tx, "first", list(self.ids))
                raw = canonical_bytes(document)
                tx.execute("DROP TRIGGER immutable_run_input")
                tx.execute("UPDATE run_inputs SET source_message_ids=?,input_snapshot=?,input_hash=? WHERE run_id=?",
                           (json.dumps(self.ids), raw.decode(), sha256(raw).hexdigest(), self.run["id"]))
                tx.execute("PRAGMA ignore_check_constraints=ON")
                for ordinal, identifier in enumerate(self.ids[100:], 100):
                    tx.execute("INSERT INTO run_source_messages VALUES(?,?,?,1)", (self.run["id"], ordinal, identifier))
                tx.execute("PRAGMA ignore_check_constraints=OFF")
                tx.execute("CREATE TRIGGER immutable_run_input BEFORE UPDATE ON run_inputs "
                           "BEGIN SELECT RAISE(ABORT, 'Initial Run input is immutable'); END")
                tx.commit()
        with self.db.snapshot() as db:
            row = db.execute("SELECT input_snapshot,trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()
            self.snapshot = row[0].encode()
            self.trigger = row[1]
        self.specs = tuple((identifier, "historical_user") for identifier in self.ids)
        self.expected = tuple(item.source for item in sources.ContextSourceService(self.db, self.store, self.store).acquire_many(
            self.run["id"], self.specs, server_now=self.now))

    def operation(self, module, kind, serial):
        service = module.ContextSourceService(self.db, self.store, self.store)
        if kind == "current":
            with self.db.transaction() as tx:
                run = service._run(tx, self.run["id"])
                if hasattr(service, "_current_many"):
                    return service._current_many(tx, run, self.ids, self.now)
                return tuple(service._current(tx, run, key, self.now) for key in self.ids)
        if hasattr(service, "acquire_many"):
            acquired = service.acquire_many(self.run["id"], self.specs, server_now=self.now)
        else:
            acquired = tuple(service.acquire(self.run["id"], key, kind=kind_, server_now=self.now) for key, kind_ in self.specs)
        trigger = service.acquire(self.run["id"], self.trigger, kind="trigger", server_now=self.now)
        profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                   "config_version": 1, "adapter_version": "test", "capability_version": "test"}
        units = tuple(service.prepare_unit(item, unit_id=f"history_{i}", ordinal=i, server_now=self.now)
                      for i, item in enumerate(acquired))
        units += (service.prepare_unit(trigger, unit_id="trigger", ordinal=len(units), mandatory=True, server_now=self.now),)
        build_wall, build_cpu = perf_counter(), process_time()
        prepared = DeterministicContextBuilder(Meter()).build(assembly_id=f"probe_{serial:04}", role="actor",
            context={"run_id": self.run["id"], "workspace_id": "one", "execution_epoch": 1,
                     "based_input_seq": 0, "context_revision": 0}, model_profile=profile, units=units,
            sources=tuple(item.source for item in acquired) + (trigger.source,),
            exposure=freeze_tool_exposure(role="actor", catalog=self.catalog,
                profile_sha256=sha256(canonical_bytes(profile)).hexdigest(), entries=()),
            capacity=CapacityPolicy(1_000_000, 900_000, 1000, 0), server_now=self.now)
        build_seconds = {"wall": perf_counter() - build_wall, "cpu": process_time() - build_cpu}
        publication = service.prepare_context(self.run["id"], prepared)
        with self.db.transaction() as tx:
            service.register_context(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        basis = DecisionBasis(self.run["id"], 1, 0, 0, prepared.source_guard, module.EMPTY_EVIDENCE_DIGEST)
        with self.db.transaction() as tx:
            service.source_check(tx, basis, self.now)
        return tuple(item.source for item in acquired), prepared, units, (*acquired, trigger), build_seconds


def composition(prepared, units, sources, build_seconds):
    manifest = loads(prepared.manifest_bytes)
    units_by_id = {unit.unit_id: unit for unit in units}
    sources_by_id = {item.source.source_id: item for item in sources}
    totals = {}
    for entry in manifest["units"]:
        unit = units_by_id[entry["unit_id"]]
        source, = (sources_by_id[identifier] for identifier in unit.source_ids)
        total = totals.setdefault(source.kind, {"source_bytes": 0, "selected_bytes": 0, "omitted_bytes": 0})
        total["source_bytes"] += len(source.content)
        byte_field = "selected_bytes" if entry["selected"] else "omitted_bytes"
        total[byte_field] += len(canonical_bytes(list(unit.messages)))
    return {"build_seconds": build_seconds, "measurement": manifest["measurement"],
            "input_budget_tokens": manifest["input_budget_tokens"], "source_totals": totals,
            "input_sha256": prepared.input_sha256, "units": manifest["units"]}


def measure(fixture, module, kind, serial, diagnostic):
    counts = {"sql": 0, "snapshot_reads": 0, "snapshot_hashes": 0, "snapshot_decodes": 0,
              "snapshot_hash_bytes": 0, "snapshot_decode_bytes": 0, "source_hashes": 0, "source_json_decodes": 0}
    execute, hashing, decoding = _UnitOfWorkCursor.execute, module.sha256, module.loads

    def sql(cursor, query, *args, **kwargs):
        counts["sql"] += 1
        if "input_snapshot" in query and "run_inputs" in query:
            counts["snapshot_reads"] += 1
        return execute(cursor, query, *args, **kwargs)

    def digest(value):
        counts["source_hashes"] += 1
        if value == fixture.snapshot:
            counts["snapshot_hashes"] += 1
            counts["snapshot_hash_bytes"] += len(value)
        return hashing(value)

    def decode(value):
        counts["source_json_decodes"] += 1
        if value == fixture.snapshot or value == fixture.snapshot.decode():
            counts["snapshot_decodes"] += 1
            counts["snapshot_decode_bytes"] += len(fixture.snapshot)
        return decoding(value)

    with ExitStack() as stack:
        if diagnostic:
            stack.enter_context(patch.object(_UnitOfWorkCursor, "execute", sql))
            stack.enter_context(patch.object(module, "sha256", digest))
            stack.enter_context(patch.object(module, "loads", decode))
            tracemalloc.start()
        wall, cpu = perf_counter(), process_time()
        try:
            actual = fixture.operation(module, kind, serial)
            elapsed, used_cpu = perf_counter() - wall, process_time() - cpu
            peak = tracemalloc.get_traced_memory()[1] if diagnostic else None
        finally:
            if diagnostic:
                tracemalloc.stop()
    assertion = perf_counter()
    context = None
    if kind == "pipeline":
        actual, prepared, units, acquired, build_seconds = actual
        if diagnostic:
            context = composition(prepared, units, acquired, build_seconds)
    fixture.assertEqual(actual, fixture.expected)
    assertion = perf_counter() - assertion
    return {"wall": elapsed, "cpu": used_cpu, "assertion_wall": assertion,
            "diagnostic": diagnostic, "python_peak_bytes": peak, "counts": counts if diagnostic else None,
            "composition": context}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="3947ff9")
    parser.add_argument("--lengths", type=int, nargs="+", default=[16, 64, 100, 500, 1000])
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    raw = subprocess.run(["git", "show", options.baseline + ":backend/src/devflow/runtime/sources.py"],
                         check=True, capture_output=True).stdout
    baseline = ModuleType("devflow_history_baseline")
    sys.modules[baseline.__name__] = baseline
    exec(compile(raw, "baseline_sources.py", "exec"), baseline.__dict__)
    report = {"baseline": options.baseline, "baseline_source_sha256": sha256(raw).hexdigest(),
              "current_source_sha256": sha256(Path(sources.__file__).read_bytes()).hexdigest(),
              "notes": ["Same persisted snapshot and source versions for before/after within each length.",
                        "Over 100 is a disposable storage stress fixture, not a supported API or Agent request.",
                        "Pipeline covers acquire, build, artifact publish, context commit and source check; no model or network.",
                        "Uninstrumented time excludes assertions/setup; diagnostics separately include counters and tracemalloc.",
                        "Memory is peak traced Python allocation during diagnostics, not process RSS.",
                        "Source hash/JSON counters cover the source service module; SQL covers UnitOfWork execute, not raw PRAGMAs."],
              "cases": []}
    options.output.parent.mkdir(parents=True, exist_ok=True)
    serial = 0
    for length in options.lengths:
        fixture = Fixture()
        try:
            setup = perf_counter()
            fixture.prepare(length)
            case = {"length": length, "stress_only": length > 100, "setup_wall": perf_counter() - setup,
                    "snapshot_sha256": sha256(fixture.snapshot).hexdigest(), "snapshot_bytes": len(fixture.snapshot), "samples": []}
            report["cases"].append(case)
            for kind in (("current", "pipeline") if length <= 100 else ("current",)):
                for sample in range(options.samples + 1):
                    for name, module in ((("before", baseline), ("after", sources)) if sample % 2 == 0
                                         else (("after", sources), ("before", baseline))):
                        serial += 1
                        result = measure(fixture, module, kind, serial, diagnostic=sample == options.samples)
                        result.update(implementation=name, kind=kind, sample=sample + 1)
                        case["samples"].append(result)
                        options.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
                        print(json.dumps({"length": length, **{key: value for key, value in result.items()
                            if key != "composition"}}), flush=True)
        finally:
            fixture.doCleanups()


if __name__ == "__main__":
    main()
