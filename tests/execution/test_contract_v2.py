from copy import deepcopy
from dataclasses import asdict, fields, replace
import socket
import json
import unittest
from unittest.mock import patch

from contracts.execution_v2 import (
    execution_from_json, execution_from_wire, execution_spec_digest, execution_to_json,
    execution_to_wire, validate_execution_binding, validate_execution_fact, validate_file_write_binding,
)
from contracts.validation import ContractError, SCHEMA_ROOT, read_json
from devflow.infrastructure.execution.windows import execution_spec_digest as backend_spec_digest
from devflow.runtime.ports.workspace import FileObservation, FileWriteResult
from tests.execution.contract_fixtures import execution_facts


class ExecutionContractTests(unittest.TestCase):
    def setUp(self):
        self.facts = execution_facts()

    def test_all_port_dataclasses_roundtrip_losslessly(self):
        schema = read_json(SCHEMA_ROOT / "tools-v2" / "execution.schema.json")
        for kind, fact in self.facts.items():
            with self.subTest(kind=kind):
                wire = execution_to_wire(kind, fact)
                self.assertEqual(set(schema["$defs"][kind]["required"]), {field.name for field in fields(fact)})
                self.assertEqual(execution_from_wire(kind, wire), asdict(fact))
                self.assertEqual(execution_from_json(kind, execution_to_json(kind, fact)), asdict(fact))
        identity = execution_to_wire("ProcessIdentity", self.facts["ProcessIdentity"])
        self.assertEqual(identity["creation_time_100ns"], "134000000000000001")

    def test_json_fixtures_are_offline_and_reject_invalid_values(self):
        directory = SCHEMA_ROOT.parent / "fixtures" / "tools-v2"
        with patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")):
            for case in read_json(directory / "valid.json")["execution"]:
                validate_execution_fact(case["kind"], case["value"])
            for case in read_json(directory / "invalid.json")["execution"]:
                with self.subTest(case=case), self.assertRaises(ContractError):
                    validate_execution_fact(case["kind"], case["value"])

    def test_exact_reservation_and_process_binding(self):
        workspace, spec, reservation, identity = [execution_to_wire(kind, self.facts[kind]) for kind in
            ("ExecutionWorkspace", "ExecutionSpec", "ExecutionReservation", "ProcessIdentity")]
        validate_execution_binding(workspace, spec, reservation, identity=identity, backend_id="windows-job.v1")
        for target, field, value in ((spec, "run_epoch", 5), (spec, "cwd", "src"),
                                      (reservation, "call_id", "other"), (identity, "run_id", "other"),
                                      (identity, "reservation_id", "other"), (identity, "backend_id", "other")):
            with self.subTest(field=field):
                copies = deepcopy([workspace, spec, reservation, identity])
                copies[[id(workspace), id(spec), id(reservation), id(identity)].index(id(target))][field] = value
                with self.assertRaises(ContractError):
                    validate_execution_binding(*copies[:3], identity=copies[3], backend_id="windows-job.v1")

    def test_digest_matches_existing_adapter_for_unicode_arguments(self):
        for timeout in (30, 30.0, 0.125):
            spec = replace(self.facts["ExecutionSpec"], timeout_seconds=timeout, argv=(r"C:\python.exe", "\u4e2d\u6587"))
            self.assertEqual(execution_spec_digest(spec), backend_spec_digest(spec))

    def test_integer_fields_reject_float_and_boolean_at_every_codec_boundary(self):
        def integers(value, prefix=()):
            if isinstance(value, dict):
                for name, item in value.items():
                    if type(item) is int and name != "timeout_seconds":
                        yield prefix + (name,), item
                    else:
                        yield from integers(item, prefix + (name,))
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    yield from integers(item, prefix + (index,))

        for kind, fact in self.facts.items():
            wire = execution_to_wire(kind, fact)
            for path, number in integers(wire):
                for invalid in (float(number), bool(number)):
                    altered = deepcopy(wire)
                    target = altered
                    for key in path[:-1]:
                        target = target[key]
                    target[path[-1]] = invalid
                    with self.subTest(kind=kind, path=path, value=invalid):
                        with self.assertRaises(ContractError):
                            execution_from_wire(kind, altered)
                        with self.assertRaises(ContractError):
                            execution_from_json(kind, json.dumps(altered))
        for change in ({"run_epoch": 1.0}, {"max_output_bytes": 1024.0}):
            altered = replace(self.facts["ExecutionSpec"], **change)
            with self.subTest(change=change), self.assertRaises(ContractError):
                execution_to_wire("ExecutionSpec", altered)
            with self.assertRaises(ContractError):
                execution_spec_digest(altered)
        spec = replace(self.facts["ExecutionSpec"], timeout_seconds=0.125)
        self.assertEqual(execution_from_json("ExecutionSpec", execution_to_json("ExecutionSpec", spec))["timeout_seconds"], 0.125)

    def test_invalid_epoch_command_and_relative_aliases_rejected(self):
        for change in ({"run_epoch": 0}, {"run_epoch": True}, {"timeout_seconds": float("nan")},
                       {"argv": ("",)}, {"argv": ("x", "a" * 30000)}, {"max_output_bytes": 1048577}):
            with self.subTest(change=change), self.assertRaises(ContractError):
                execution_to_wire("ExecutionSpec", replace(self.facts["ExecutionSpec"], **change))
        for path in ("../x", "/x", "C:/x", "x\\y", "x//y", "x/./y", "x.", "x ", "CON.txt", "COM\u00b9.txt"):
            with self.subTest(path=path), self.assertRaises(ContractError):
                execution_to_wire("ExecutionSpec", replace(self.facts["ExecutionSpec"], cwd=path))

    def test_unverified_stop_cannot_be_promoted_to_stopped_or_collected(self):
        observation = self.facts["ProcessObservation"]
        unknown = replace(observation, state="unknown", tree_stopped=False, writers_drained=False,
                          exit_code=None, active_processes=None)
        validate_execution_fact("ProcessObservation", execution_to_wire("ProcessObservation", unknown))
        partial = replace(observation, state="unknown")
        execution_to_wire("ProcessObservation", partial)
        for change in ({"tree_stopped": False}, {"writers_drained": False}, {"exit_code": None}, {"active_processes": 1}):
            with self.subTest(change=change), self.assertRaises(ContractError):
                execution_to_wire("ProcessObservation", replace(observation, **change))
        with self.assertRaises(ContractError):
            execution_to_wire("ExecutionOutput", replace(self.facts["ExecutionOutput"], observation=unknown))
        with self.assertRaises(ContractError):
            execution_to_wire("ProcessObservation", replace(observation, state="running"))

    def test_raw_byte_evidence_and_absence_are_distinct(self):
        original = self.facts["FileObservation"]
        wire = execution_to_wire("FileObservation", original)
        for altered in ("!!!!", "aGk", "aGk=", "YR=="):
            with self.subTest(altered=altered), self.assertRaises(ContractError):
                validate_execution_fact("FileObservation", {**wire, "content": altered})
        absent = replace(original.snapshot, exists=False, identity=None, sha256=None, size=0)
        execution_to_wire("FileObservation", FileObservation(absent, None))
        with self.assertRaises(ContractError):
            execution_to_wire("FileObservation", FileObservation(absent, b""))
        with self.assertRaises(ContractError):
            execution_to_wire("FileSnapshot", replace(absent, path="."))

    def test_file_write_result_must_match_scope_and_expected_after_image(self):
        plan = execution_to_wire("FileWritePlan", self.facts["FileWritePlan"])
        result = execution_to_wire("FileWriteResult", self.facts["FileWriteResult"])
        validate_file_write_binding(plan, result)
        for field, value in (("path", "other.txt"), ("sha256", "0" * 64), ("size", 1)):
            changed = deepcopy(result)
            changed["observation"][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_file_write_binding(plan, changed)
        with self.assertRaises(ContractError):
            execution_to_wire("FileWriteResult", FileWriteResult("unknown", None, None))
        conflict = deepcopy(result)
        conflict.update(status="not_applied", error_code="FILE_PRECONDITION_CHANGED")
        conflict["observation"]["parent_identity"]["file_id"] = "99"
        validate_file_write_binding(plan, conflict)

    def test_unknown_fields_mixed_versions_and_json_ambiguity_rejected(self):
        wire = execution_to_wire("ProcessIdentity", self.facts["ProcessIdentity"])
        for changed in ({**wire, "creation_time_100ns": int(wire["creation_time_100ns"])},
                        {**wire, "approved": True}, {**wire, "run_epoch": 0}):
            with self.assertRaises(ContractError):
                validate_execution_fact("ProcessIdentity", changed)
        with self.assertRaises(ContractError):
            execution_from_json("FileIdentity", '{"volume":"1","volume":"2","file_id":"1"}')
        with self.assertRaises(ContractError):
            execution_to_wire("UnknownFact", {})


if __name__ == "__main__":
    unittest.main()
