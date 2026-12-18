import asyncio
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionError, ExecutionReservation
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.directory_search import DirectorySearchTools
from devflow.tools.executor import ExecutionControl
from devflow.tools.grep import GrepExecutionError, GrepInputOwner, GrepSearchTool, RipgrepProfile, grep_schemas
from devflow.tools.process import ForegroundProcessTool
from devflow.tools.validation import SchemaCatalog, canonical_bytes


@unittest.skipUnless(os.name == "nt", "Real Windows supervised Ripgrep")
class GrepTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        executable = shutil.which("rg")
        if executable is None:
            self.fail("Ripgrep 15.2.0 is required for the real platform acceptance test")
        self.profile = RipgrepProfile(executable, hashlib.sha256(Path(executable).read_bytes()).hexdigest())
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation)
        self.addCleanup(self.backend.close)
        self.execution_workspace = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
            root=self.temp.name, execution_policy_digest="a" * 64)
        self.workspace = WindowsWorkspace(self.root)
        self.denied = set()
        self.directory = DirectorySearchTools(self.workspace,
            access_guard=lambda path, operation: (path, operation) not in self.denied, checkpoint=lambda: None)
        self.input_owner = GrepInputOwner()
        self.tool = GrepSearchTool(self.directory, ForegroundProcessTool(self.backend), self.profile,
                                  input_owner=self.input_owner)
        self.addCleanup(self.cleanup_inputs)
        self.sequence = 0

    def cleanup_inputs(self):
        for state in self.input_owner.pending():
            stopped = self.input_owner.stop_once(state.reference)
            self.assertEqual(stopped.state, "released")
            self.input_owner.retire(state.reference)

    async def unknown_result(self):
        self.write("file.txt", b"hit\n")
        original = self.tool.process._run
        def unknown(*args):
            facts = original(*args)
            return replace(facts, outcome="unknown", error_code="EXECUTION_STOP_UNVERIFIED",
                observation=replace(facts.observation, state="unknown", tree_stopped=False,
                    writers_drained=False, exit_code=None, active_processes=None))
        with patch.object(self.tool.process, "_run", side_effect=unknown):
            with self.assertRaises(GrepExecutionError) as raised:
                await self.execute()
        self.assertIsNotNone(raised.exception.retained_inputs)
        return raised.exception

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def arguments(self, **changes):
        return {"scope": ".", "pattern": "hit", "mode": "literal", "case_sensitive": True,
            "context_lines": 0, "max_matches": 10, "timeout_seconds": 10, "max_output_bytes": 1048576, **changes}

    def prepare(self, arguments):
        self.sequence += 1
        prepared = self.tool.prepare(arguments, self.execution_workspace,
            call_id=f"call{self.sequence}", reservation_id=f"reservation{self.sequence}")
        spec = prepared.spec
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[spec.reservation_id] = reservation
        return prepared, reservation

    async def execute(self, arguments=None):
        prepared, reservation = self.prepare(arguments or self.arguments())
        return await self.tool.execute(prepared, reservation, ExecutionControl(time.monotonic() + 30, lambda: False))

    def validate(self, observation):
        schema = grep_schemas()[1]
        body = canonical_bytes(schema)
        sha = hashlib.sha256(body).hexdigest()
        reference = {"schema_id": schema["$id"], "sha256": sha, "document_ref": {
            "artifact_id": "schema", "classification": "restricted_raw", "sha256": sha, "size_bytes": len(body)}}
        SchemaCatalog(lambda ref, maximum: body).validate(reference, observation.data, 1048576)

    async def test_real_literal_option_pattern_unicode_and_original_hash(self):
        original = "before\r\n--pre=touch-marker\r\n\u4e2d\u6587\r\n".encode()
        self.write("-option.txt", original)
        args = self.arguments(pattern="--pre=touch-marker", context_lines=1)
        result = await self.execute(args)
        self.validate(result.observation)
        self.assertEqual(result.observation.data["matches"], [{"path": "-option.txt", "line": 2,
            "text": "--pre=touch-marker", "before": ["before"], "after": ["\u4e2d\u6587"],
            "sha256": hashlib.sha256(original).hexdigest()}])
        self.assertFalse(result.observation.truncated)
        self.assertEqual(result.process.observation.exit_code, 0)
        self.assertTrue(result.process.observation.tree_stopped)
        self.assertTrue(result.process.observation.writers_drained)
        self.assertFalse((self.root / "touch-marker").exists())

    async def test_regex_case_context_limit_and_no_match_exit_one(self):
        self.write("file.txt", b"first\nHit1\nlast\nhit2\n")
        result = await self.execute(self.arguments(pattern="hit[0-9]", mode="regex", case_sensitive=False,
                                                  context_lines=1, max_matches=1))
        self.validate(result.observation)
        self.assertEqual(len(result.observation.data["matches"]), 1)
        self.assertEqual(result.observation.data["matches"][0]["line"], 2)
        self.assertEqual(result.observation.data["matches"][0]["before"], ["first"])
        self.assertTrue(result.observation.truncated)
        missing = await self.execute(self.arguments(pattern="not-present"))
        self.assertEqual(missing.observation.data["matches"], [])
        self.assertFalse(missing.observation.truncated)
        self.assertEqual(missing.process.observation.exit_code, 1)

    async def test_invalid_regex_is_failure_with_original_stopped_evidence(self):
        self.write("file.txt", b"hit\n")
        with self.assertRaises(GrepExecutionError) as raised:
            await self.execute(self.arguments(pattern="[", mode="regex"))
        self.assertEqual(raised.exception.facts.observation.exit_code, 2)
        self.assertTrue(raised.exception.facts.stderr)
        self.assertTrue(raised.exception.facts.observation.tree_stopped)

    async def test_denied_files_not_read_or_supplied_to_rg(self):
        self.write("public.txt", b"hit\n")
        self.write("private.txt", b"secret hit\n")
        self.denied.add(("private.txt", "read"))
        prepared, reservation = self.prepare(self.arguments())
        self.assertNotIn("./private.txt", prepared.spec.argv)
        with patch.object(self.workspace, "locked_file", wraps=self.workspace.locked_file) as locked:
            result = await self.tool.execute(prepared, reservation, ExecutionControl(time.monotonic() + 30, lambda: False))
        locked.assert_called_once_with("public.txt")
        self.assertEqual(result.observation.data["coverage"]["excluded_entries"], 1)
        self.assertEqual(result.observation.data["coverage"]["files_searched"], 1)
        self.assertTrue(result.observation.truncated)
        self.assertNotIn("secret", str(result.observation))

    async def test_changed_bytes_and_modified_spec_rejected_before_start(self):
        self.write("file.txt", b"hit\n")
        prepared, reservation = self.prepare(self.arguments())
        self.write("file.txt", b"changed hit\n")
        with patch.object(self.backend, "start", wraps=self.backend.start) as start:
            with self.assertRaises(WorkspaceError):
                await self.tool.execute(prepared, reservation, ExecutionControl(time.monotonic() + 30, lambda: False))
        start.assert_not_called()
        modified = replace(prepared, spec=replace(prepared.spec, argv=(prepared.spec.argv[0], "--pre", "bad")))
        with self.assertRaises(ExecutionError) as raised:
            await self.tool.execute(modified, reservation, ExecutionControl(time.monotonic() + 30, lambda: False))
        self.assertEqual(raised.exception.code, "RESERVATION_MISMATCH")

    async def test_files_locked_against_concurrent_write_for_actual_process(self):
        self.write("file.txt", b"hit\n")
        original = self.backend.start
        refused = []
        def start(spec, reservation):
            try:
                (self.root / "file.txt").write_bytes(b"outside mutation")
            except PermissionError:
                refused.append(True)
            return original(spec, reservation)
        with patch.object(self.backend, "start", side_effect=start):
            result = await self.execute()
        self.assertEqual(refused, [True])
        self.assertEqual(result.observation.data["matches"][0]["text"], "hit")
        self.assertEqual((self.root / "file.txt").read_bytes(), b"hit\n")

    async def test_output_flood_is_not_a_partial_success(self):
        self.write("file.txt", b"hit\n" * 10000)
        with self.assertRaises(GrepExecutionError) as raised:
            await self.execute(self.arguments(max_output_bytes=4096))
        self.assertTrue(raised.exception.facts.truncated)
        self.assertTrue(raised.exception.facts.observation.tree_stopped)
        self.assertTrue(raised.exception.facts.observation.writers_drained)

    async def test_cancel_drains_original_process_before_return(self):
        self.write("file.txt", b"hit\n" * 100)
        prepared, reservation = self.prepare(self.arguments())
        original = self.backend.start
        started = asyncio.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        loop = asyncio.get_running_loop()
        def start(spec, reserved):
            identity = original(spec, reserved)
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise RuntimeError("Test release timed out")
            return identity
        with patch.object(self.backend, "start", side_effect=start):
            task = asyncio.create_task(self.tool.execute(prepared, reservation,
                ExecutionControl(time.monotonic() + 30, lambda: False)))
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
                await asyncio.sleep(0.02)
            finally:
                release.set()
            with self.assertRaises(GrepExecutionError) as raised:
                await asyncio.wait_for(task, 10)
        self.assertEqual(raised.exception.code, "TOOL_CANCELLED")
        self.assertTrue(raised.exception.facts.observation.tree_stopped)
        self.assertTrue(raised.exception.facts.observation.writers_drained)

    async def test_encoding_line_limits_and_profile_tampering_fail_before_dispatch(self):
        for content in (b"a\x00b", b"\xffbad", b"a" * 65537):
            self.write("file.txt", content)
            with self.assertRaises(WorkspaceError):
                self.prepare(self.arguments())
        self.write("file.txt", b"hit\n")
        invalid = GrepSearchTool(self.directory, ForegroundProcessTool(self.backend),
            replace(self.profile, executable_sha256="0" * 64), input_owner=self.input_owner)
        with self.assertRaises(ExecutionError) as raised:
            invalid.prepare(self.arguments(), self.execution_workspace, call_id="call", reservation_id="reservation")
        self.assertEqual(raised.exception.code, "RIPGREP_PROFILE_MISMATCH")

    async def test_empty_scope_is_honest_no_process_observation(self):
        with patch.object(self.backend, "start", wraps=self.backend.start) as start:
            result = await self.execute()
        start.assert_not_called()
        self.assertIsNone(result.process)
        self.assertEqual(result.observation.data["matches"], [])
        self.assertFalse(result.observation.truncated)
        self.validate(result.observation)

    def test_integral_float_bounds_are_rejected_before_inventory_or_dispatch(self):
        arguments = self.arguments()
        with patch.object(self.workspace, "scandir", wraps=self.workspace.scandir) as scan:
            for key in ("context_lines", "max_matches", "timeout_seconds", "max_output_bytes"):
                with self.subTest(key=key), self.assertRaises(ContractError) as rejected:
                    self.prepare({**arguments, key: float(arguments[key])})
                self.assertEqual(rejected.exception.code, "TOOL_SCHEMA_VALIDATION_FAILED")
        scan.assert_not_called()

    async def test_structured_output_rejects_foreign_file_wrong_line_and_missing_summary(self):
        self.write("file.txt", b"hit\n")
        result = await self.execute()
        sources = {"file.txt": self.tool._content("file.txt", b"hit\n")}
        events = [json.loads(line) for line in result.process.stdout.splitlines()]
        invalid = []
        wrong_path = json.loads(json.dumps(events))
        next(event for event in wrong_path if event["type"] == "match")["data"]["path"]["text"] = "./foreign.txt"
        invalid.append(wrong_path)
        wrong_line = json.loads(json.dumps(events))
        next(event for event in wrong_line if event["type"] == "match")["data"]["lines"]["text"] = "fabricated\n"
        invalid.append(wrong_line)
        invalid.append([event for event in events if event["type"] != "summary"])
        invalid.append([*events, events[-1]])
        for forged in invalid:
            facts = replace(result.process, stdout=b"\n".join(json.dumps(event).encode() for event in forged))
            with self.subTest(forged=forged), self.assertRaises(GrepExecutionError) as raised:
                self.tool._parse(facts, sources, self.arguments(),
                    {"excluded_entries": 0, "unsupported_entries": 0}, lambda: None)
            self.assertEqual(raised.exception.code, "GREP_OUTPUT_INVALID")

    async def test_deadline_during_original_start_keeps_real_stop_facts(self):
        self.write("file.txt", b"hit\n")
        prepared, reservation = self.prepare(self.arguments())
        original = self.backend.start
        started = asyncio.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        loop = asyncio.get_running_loop()
        def start(spec, reserved):
            identity = original(spec, reserved)
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise RuntimeError("Test release timed out")
            return identity
        with patch.object(self.backend, "start", side_effect=start):
            control = ExecutionControl(time.monotonic() + 0.2, lambda: False)
            task = asyncio.create_task(self.tool.execute(prepared, reservation, control))
            try:
                await asyncio.wait_for(started.wait(), 5)
                await asyncio.sleep(max(0, control.deadline - time.monotonic()) + 0.01)
            finally:
                release.set()
            with self.assertRaises(GrepExecutionError) as raised:
                await asyncio.wait_for(task, 10)
        self.assertEqual(raised.exception.code, "TOOL_TIMEOUT")
        self.assertTrue(raised.exception.facts.observation.tree_stopped)
        self.assertTrue(raised.exception.facts.observation.writers_drained)

    async def test_unknown_retains_guards_until_original_backend_verifies_stop_and_collect(self):
        error = await self.unknown_result()
        reference = error.retained_inputs
        self.assertEqual(self.input_owner.query(reference).state, "retained")
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"forbidden replacement")
        with self.assertRaises(ExecutionError):
            self.input_owner.query(replace(reference, run_id="foreign"))
        with self.assertRaises(ExecutionError):
            self.input_owner.retire(reference)
        with patch.object(self.backend, "stop", side_effect=ExecutionError("INJECTED_STOP_FAILURE")):
            state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "retained")
        self.assertEqual(state.error_code, "INJECTED_STOP_FAILURE")
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"still forbidden")
        with patch.object(self.backend, "collect", side_effect=ExecutionError("INJECTED_COLLECT_FAILURE")):
            state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "retained")
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"still retained after collection failure")
        state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "released")
        self.assertTrue(state.observation.tree_stopped)
        self.assertTrue(state.observation.writers_drained)
        self.assertEqual(state.output.stdout, error.facts.stdout)
        with patch.object(self.backend, "stop", wraps=self.backend.stop) as stop:
            self.assertEqual(self.input_owner.stop_once(reference), state)
        stop.assert_not_called()
        (self.root / "file.txt").write_bytes(b"allowed after verified original stop")
        self.input_owner.retire(reference)
        self.assertEqual(self.input_owner.pending(), ())

    async def test_foreign_or_undrained_cleanup_evidence_cannot_release_inputs(self):
        error = await self.unknown_result()
        reference = error.retained_inputs
        original = self.backend.stop(error.facts.observation.identity)
        invalid = [replace(original, writers_drained=False),
                   replace(original, identity=replace(original.identity, call_id="foreign"))]
        for observed in invalid:
            with patch.object(self.backend, "stop", return_value=observed):
                state = self.input_owner.stop_once(reference)
            self.assertEqual(state.state, "retained")
            with self.assertRaises(PermissionError):
                (self.root / "file.txt").write_bytes(b"forbidden")

    async def test_original_collection_failure_retains_guards_despite_verified_stop(self):
        self.write("file.txt", b"hit\n")
        with patch.object(self.backend, "collect", side_effect=ExecutionError("INJECTED_COLLECT_FAILURE")):
            with self.assertRaises(GrepExecutionError) as raised:
                await self.execute()
        facts = raised.exception.facts
        self.assertEqual(facts.outcome, "unknown")
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)
        reference = raised.exception.retained_inputs
        self.assertIsNotNone(reference)
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"original collection is unresolved")
        state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "released")
        self.assertIn(b'"type":"match"', state.output.stdout)
        self.input_owner.retire(reference)

    async def test_unknown_owner_capacity_prevents_another_process_start(self):
        self.input_owner = GrepInputOwner(max_records=1)
        self.tool.input_owner = self.input_owner
        error = await self.unknown_result()
        with patch.object(self.backend, "start", wraps=self.backend.start) as start:
            with self.assertRaises(ExecutionError) as raised:
                await self.execute()
        self.assertEqual(raised.exception.code, "GREP_INPUT_OWNER_LIMIT")
        start.assert_not_called()
        self.assertEqual(len(self.input_owner.pending()), 1)
        self.assertEqual(self.input_owner.query(error.retained_inputs).state, "retained")

    async def test_exception_after_original_dispatch_retains_inputs_and_uses_stop_reservation(self):
        self.write("file.txt", b"hit\n")
        original = self.tool.process._run
        def fail_after_dispatch(*args):
            original(*args)
            raise ExecutionError("INJECTED_AFTER_DISPATCH")
        with patch.object(self.tool.process, "_run", side_effect=fail_after_dispatch):
            with self.assertRaises(GrepExecutionError) as raised:
                await self.execute()
        reference = raised.exception.retained_inputs
        self.assertIsNotNone(reference)
        self.assertIsNone(raised.exception.facts.observation)
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"forbidden")
        with patch.object(self.backend, "stop_reservation", return_value=None):
            state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "retained")
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"absence is not stop evidence")
        state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "released")
        self.assertTrue(state.output.observation.writers_drained)
        self.input_owner.retire(reference)

    async def test_active_owner_cleanup_is_bounded_and_cannot_close_inputs(self):
        self.write("file.txt", b"hit\n")
        original = self.backend.start
        def start(spec, reservation):
            state, = self.input_owner.pending()
            self.assertEqual(state.state, "executing")
            began = time.monotonic()
            with self.assertRaises(ExecutionError) as raised:
                self.input_owner.stop_once(state.reference)
            self.assertLess(time.monotonic() - began, 0.5)
            self.assertEqual(raised.exception.code, "GREP_INPUT_OWNER_BUSY")
            with self.assertRaises(PermissionError):
                (self.root / "file.txt").write_bytes(b"forbidden")
            return original(spec, reservation)
        with patch.object(self.backend, "start", side_effect=start):
            await self.execute()
        self.assertEqual(self.input_owner.pending(), ())

    async def test_cancelled_unknown_worker_retains_original_inputs_for_late_cleanup(self):
        self.write("file.txt", b"hit\n")
        prepared, reservation = self.prepare(self.arguments())
        process_run = self.tool.process._run
        backend_start = self.backend.start
        started = asyncio.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        loop = asyncio.get_running_loop()
        def start(spec, reserved):
            identity = backend_start(spec, reserved)
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise RuntimeError("Test release timed out")
            return identity
        def unknown(*args):
            facts = process_run(*args)
            return replace(facts, outcome="unknown", error_code="EXECUTION_STOP_UNVERIFIED",
                observation=replace(facts.observation, state="unknown", tree_stopped=False,
                    writers_drained=False, exit_code=None, active_processes=None))
        with patch.object(self.backend, "start", side_effect=start), patch.object(self.tool.process, "_run", side_effect=unknown):
            task = asyncio.create_task(self.tool.execute(prepared, reservation,
                ExecutionControl(time.monotonic() + 30, lambda: False)))
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
                await asyncio.sleep(0.02)
            finally:
                release.set()
            with self.assertRaises(GrepExecutionError) as raised:
                await asyncio.wait_for(task, 10)
        reference = raised.exception.retained_inputs
        self.assertEqual(self.input_owner.query(reference).state, "retained")
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"cancel did not prove stop")
        state = self.input_owner.stop_once(reference)
        self.assertEqual(state.state, "released")
        self.assertTrue(state.output.observation.tree_stopped)
        self.assertTrue(state.output.observation.writers_drained)
        self.input_owner.retire(reference)

    async def test_callback_cannot_move_unknown_guards_to_another_input_owner(self):
        self.write("file.txt", b"hit\n")
        original_owner = self.input_owner
        original_run = self.tool.process._run
        replacement_owner = GrepInputOwner()
        def unknown(*args):
            facts = original_run(*args)
            self.tool.input_owner = replacement_owner
            return replace(facts, outcome="unknown", error_code="EXECUTION_STOP_UNVERIFIED",
                observation=replace(facts.observation, state="unknown", tree_stopped=False,
                    writers_drained=False, exit_code=None, active_processes=None))
        with patch.object(self.tool.process, "_run", side_effect=unknown):
            with self.assertRaises(GrepExecutionError) as raised:
                await self.execute()
        reference = raised.exception.retained_inputs
        self.assertEqual(original_owner.query(reference).state, "retained")
        self.assertEqual(replacement_owner.pending(), ())
        with self.assertRaises(PermissionError):
            (self.root / "file.txt").write_bytes(b"still owned by original owner")
        self.assertEqual(original_owner.stop_once(reference).state, "released")
        original_owner.retire(reference)
