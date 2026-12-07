"""Pinned Ripgrep observations through the existing supervised process boundary."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
from importlib.resources import files
from pathlib import Path
import stat
import threading
from typing import Any, Literal
import uuid

from jsonschema import Draft202012Validator

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import validate_relative_path
from devflow.runtime.ports.execution import (
    ExecutionError, ExecutionOutput, ExecutionReservation, ExecutionSpec,
    ExecutionWorkspace, ProcessObservation,
)
from devflow.runtime.ports.workspace import WorkspaceError

from .directory_search import DirectorySearchTools
from .executor import ExecutionControl
from .native_types import Checkpoint, NativeObservation
from .process import ForegroundProcessTool, ProcessFacts, _spec_digest
from .validation import canonical_bytes


RG_PROFILE = "ripgrep-15.2.0-rust-utf8-explicit-files-v1"
_MAX_FILES = 128
_MAX_FILE_BYTES = 1048576
_MAX_TOTAL_BYTES = 16 * 1048576
_MAX_LINE_BYTES = 65536
_MAX_LINES_PER_FILE = 50000
_MAX_TOTAL_LINES = 200000


def grep_schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    document = loads(files("devflow.tools").joinpath("grep-v1.json").read_bytes())
    return deepcopy(document["input"]), deepcopy(document["output"])


@dataclass(frozen=True)
class RipgrepProfile:
    executable: str
    executable_sha256: str
    version: str = "15.2.0"

    def verify(self) -> None:
        executable = Path(self.executable)
        if self.version != "15.2.0" or not executable.is_absolute() or executable.name.lower() != "rg.exe":
            raise ExecutionError("RIPGREP_PROFILE_MISMATCH")
        try:
            info = executable.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                    or not 1 <= info.st_size <= 64 * 1048576):
                raise ExecutionError("RIPGREP_PROFILE_MISMATCH")
            with executable.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha != self.executable_sha256:
                raise ExecutionError("RIPGREP_PROFILE_MISMATCH")
        except OSError as exc:
            raise ExecutionError("RIPGREP_PROFILE_MISMATCH") from exc


@dataclass(frozen=True)
class PreparedGrep:
    spec: ExecutionSpec
    manifest: bytes


@dataclass(frozen=True)
class GrepResult:
    observation: NativeObservation
    process: ProcessFacts | None


@dataclass(frozen=True)
class GrepInputRef:
    owner_id: str
    run_id: str
    workspace_id: str
    run_epoch: int
    call_id: str
    reservation_id: str
    spec_digest: str
    manifest_sha256: str


@dataclass(frozen=True)
class GrepInputState:
    reference: GrepInputRef
    state: Literal["preparing", "executing", "retained", "released"]
    input_bytes: int
    observation: ProcessObservation | None
    output: ExecutionOutput | None
    error_code: str | None


@dataclass
class _OwnedInputs:
    reference: GrepInputRef
    spec: ExecutionSpec
    process: ForegroundProcessTool
    input_bytes: int
    locks: ExitStack = field(default_factory=ExitStack)
    operation: threading.Lock = field(default_factory=threading.Lock)
    state: Literal["preparing", "executing", "retained", "released"] = "preparing"
    observation: ProcessObservation | None = None
    output: ExecutionOutput | None = None
    error_code: str | None = None


class GrepInputOwner:
    """Original runtime owner retains guards through unknown process outcomes.

    No destructor or force-release path closes unknown inputs. Runtime must keep
    this owner alive until every retained record is verified stopped and retired.
    Cleanup performs one backend stop/inspect/collect attempt; it does not poll.
    """

    def __init__(self, *, max_records: int = 16, max_input_bytes: int = 64 * 1048576) -> None:
        if (type(max_records) is not int or not 1 <= max_records <= 64
                or type(max_input_bytes) is not int or not 1 <= max_input_bytes <= 256 * 1048576):
            raise ValueError("Grep input owner requires bounded capacity")
        self._maximum_records = max_records
        self._maximum_bytes = max_input_bytes
        self._records: dict[str, _OwnedInputs] = {}
        self._lock = threading.RLock()

    def _record(self, reference: GrepInputRef) -> _OwnedInputs:
        record = self._records.get(reference.owner_id)
        if record is None or record.reference != reference:
            raise ExecutionError("GREP_INPUT_OWNER_MISMATCH")
        return record

    def _begin(self, prepared: PreparedGrep, process: ForegroundProcessTool, input_bytes: int) -> _OwnedInputs:
        spec = prepared.spec
        reference = GrepInputRef(uuid.uuid4().hex, spec.run_id, spec.workspace_id, spec.run_epoch,
            spec.call_id, spec.reservation_id, _spec_digest(spec), hashlib.sha256(prepared.manifest).hexdigest())
        record = _OwnedInputs(reference, spec, process, input_bytes)
        record.operation.acquire()
        with self._lock:
            if (len(self._records) >= self._maximum_records
                    or sum(item.input_bytes for item in self._records.values()
                           if item.state != "released") + input_bytes > self._maximum_bytes):
                raise ExecutionError("GREP_INPUT_OWNER_LIMIT")
            if any(item.reference.reservation_id == spec.reservation_id for item in self._records.values()):
                raise ExecutionError("GREP_INPUT_OWNER_CONFLICT")
            self._records[reference.owner_id] = record
        return record

    def _executing(self, record: _OwnedInputs) -> None:
        with self._lock:
            record.state = "executing"

    def _finish(self, record: _OwnedInputs, facts: ProcessFacts | None, *, dispatched: bool) -> GrepInputRef | None:
        with self._lock:
            if facts is not None and facts.observation is not None:
                try:
                    verified = record.process._observation(facts.observation, None, record.spec)
                    record.observation = verified
                except ExecutionError:
                    verified = None
            else:
                verified = None
            if not dispatched or (facts is not None and facts.outcome in {"succeeded", "failed", "cancelled"}
                                  and verified is not None
                                  and ForegroundProcessTool._verified(verified, verified.identity)):
                record.locks.close()
                del self._records[record.reference.owner_id]
                return None
            record.state = "retained"
            record.error_code = facts.error_code if facts is not None else "GREP_EXECUTION_UNVERIFIED"
            return record.reference

    @staticmethod
    def _state(record: _OwnedInputs) -> GrepInputState:
        return GrepInputState(record.reference, record.state, record.input_bytes,
                              record.observation, record.output, record.error_code)

    def query(self, reference: GrepInputRef) -> GrepInputState:
        """Read only the original owned record, without PID or backend discovery."""
        with self._lock:
            return self._state(self._record(reference))

    def pending(self) -> tuple[GrepInputState, ...]:
        with self._lock:
            return tuple(self._state(record) for record in self._records.values())

    def stop_once(self, reference: GrepInputRef) -> GrepInputState:
        """One cleanup attempt, without polling; C caps its stop wait at 10s."""
        with self._lock:
            record = self._record(reference)
            if not record.operation.acquire(blocking=False):
                raise ExecutionError("GREP_INPUT_OWNER_BUSY")
        try:
            if record.state == "released":
                return self.query(reference)
            observed = record.observation
            try:
                candidate = (record.process.backend.stop(observed.identity) if observed is not None
                             else record.process.backend.stop_reservation(record.spec.reservation_id))
                if candidate is None:
                    raise ExecutionError("EXECUTION_STOP_UNVERIFIED")
                candidate = record.process._observation(candidate,
                    observed.identity if observed is not None else None, record.spec)
                with self._lock:
                    record.observation = candidate
                if not ForegroundProcessTool._verified(candidate, candidate.identity):
                    raise ExecutionError("EXECUTION_STOP_UNVERIFIED")
                output = record.process._collect(candidate.identity, record.spec)
                with self._lock:
                    record.output = output
                    record.locks.close()
                    record.state = "released"
                    record.error_code = None
            except Exception as exc:
                with self._lock:
                    record.error_code = getattr(exc, "code", "EXECUTION_STOP_UNVERIFIED")
            return self.query(reference)
        finally:
            record.operation.release()

    def retire(self, reference: GrepInputRef) -> None:
        """After runtime persists late evidence, retire only a released record."""
        with self._lock:
            record = self._record(reference)
            if record.state != "released" or not record.operation.acquire(blocking=False):
                raise ExecutionError("GREP_INPUTS_RETAINED")
            try:
                del self._records[reference.owner_id]
            finally:
                record.operation.release()


class GrepExecutionError(ExecutionError):
    """Runtime must retain these original process facts before mapping failure."""

    def __init__(self, code: str, facts: ProcessFacts, *, retained_inputs: GrepInputRef | None = None) -> None:
        super().__init__(code)
        self.facts = facts
        self.retained_inputs = retained_inputs


class GrepSearchTool:
    """Preflight is authorized reading; execute requires a committed exact spec.

    Explicit files are held read-only against writes and path replacement during
    rg. This is bounded to 128 files/16 MiB; no traversal or ignore discovery is
    delegated to the child process. Raw output remains in ProcessFacts for A.
    """

    def __init__(self, directory: DirectorySearchTools, process: ForegroundProcessTool,
                 profile: RipgrepProfile, *, input_owner: GrepInputOwner) -> None:
        self.directory = directory
        self.process = process
        self.profile = profile
        self.input_owner = input_owner

    def _arguments(self, arguments: dict[str, Any]) -> None:
        canonical_bytes(arguments, 16384)
        schema, _ = grep_schemas()
        if next(Draft202012Validator(schema).iter_errors(arguments), None) is not None:
            raise ContractError("Invalid grep arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
        if any(type(arguments[key]) is not int for key in
               ("context_lines", "max_matches", "timeout_seconds", "max_output_bytes")):
            raise ContractError("Grep bounds must be integers", "TOOL_SCHEMA_VALIDATION_FAILED")
        validate_relative_path(arguments["scope"], directory=True)
        if "\x00" in arguments["pattern"] or "\n" in arguments["pattern"] or "\r" in arguments["pattern"]:
            raise WorkspaceError("GREP_PATTERN_UNSUPPORTED", "Multiline and NUL patterns are unsupported.")

    def _inventory(self, scope: str) -> tuple[list[str], dict[str, int]]:
        if scope == ".":
            kind = "directory"
        else:
            if not (self.directory._allowed(scope, "list") or self.directory._allowed(scope, "read")):
                raise WorkspaceError("FILE_ACCESS_DENIED", "The invocation does not authorize this scope.")
            kind = self.directory._kind(self.directory.workspace.stat(scope))
        if kind == "file":
            return [scope], {"excluded_entries": 0, "unsupported_entries": 0}
        if kind != "directory":
            raise WorkspaceError("FILE_TYPE_UNSUPPORTED", "Grep scope must be a regular file or directory.")
        entries, _, coverage = self.directory.inventory(scope, 64)
        if coverage["depth_limited_directories"]:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep inventory exceeds the depth limit.")
        selected = []
        excluded = coverage["excluded_entries"]
        unsupported = 0
        for entry in entries:
            if entry["kind"] == "file":
                if self.directory._allowed(entry["path"], "read"):
                    selected.append(entry["path"])
                else:
                    excluded += 1
            elif entry["kind"] in {"link", "unsupported"}:
                unsupported += 1
        if len(selected) > _MAX_FILES:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep inventory exceeds the file limit.")
        return selected, {"excluded_entries": excluded, "unsupported_entries": unsupported}

    def _content(self, path: str, content: bytes) -> dict[str, Any]:
        if len(content) > _MAX_FILE_BYTES:
            raise WorkspaceError("FILE_TOO_LARGE", "Grep file exceeds the byte limit.")
        if b"\x00" in content:
            raise WorkspaceError("ENCODING_UNSUPPORTED", "Grep accepts only UTF-8 text.")
        if content.count(b"\n") > _MAX_LINES_PER_FILE:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep file exceeds the line-count limit.")
        try:
            text = content.decode("utf-8-sig", errors="strict")
        except UnicodeError as exc:
            raise WorkspaceError("ENCODING_UNSUPPORTED", "Grep accepts only UTF-8 text.") from exc
        if any(len(line) > _MAX_LINE_BYTES for line in content.split(b"\n")):
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep line exceeds the byte limit.")
        parts = text.split("\n")
        lines = [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
        return {"path": path, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content), "lines": lines}

    def _argv(self, arguments: dict[str, Any], paths: list[str]) -> tuple[str, ...]:
        flags = ("--json", "--no-config", "--no-ignore", "--hidden", "--no-follow", "--no-mmap",
                 "--engine", "default", "--encoding", "utf-8", "--color", "never", "--threads", "1",
                 "--regex-size-limit", "1M", "--dfa-size-limit", "1M", "--sort", "path",
                 "--context", str(arguments["context_lines"]),
                 "--case-sensitive" if arguments["case_sensitive"] else "--ignore-case")
        literal = ("--fixed-strings",) if arguments["mode"] == "literal" else ()
        return (self.profile.executable, *flags, *literal, "--", arguments["pattern"],
                *("./" + path for path in paths))

    def prepare(self, arguments: dict[str, Any], workspace: ExecutionWorkspace, *,
                call_id: str, reservation_id: str) -> PreparedGrep:
        self._arguments(arguments)
        arguments = loads(canonical_bytes(arguments, 16384))
        if Path(workspace.root) != self.directory.workspace.root:
            raise ExecutionError("EXECUTION_BINDING_MISMATCH")
        self.profile.verify()
        paths, coverage = self._inventory(arguments["scope"])
        observed = []
        total = 0
        total_lines = 0
        for path in paths:
            self.directory._allowed(path, "read", required=True)
            file = self.directory.workspace.inspect_file(path)
            if file.content is None:
                raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Grep inventory changed before preparation.")
            item = self._content(path, file.content)
            total += item["size"]
            total_lines += len(item["lines"])
            if total > _MAX_TOTAL_BYTES or total_lines > _MAX_TOTAL_LINES:
                raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep inventory exceeds the total content limit.")
            observed.append({key: item[key] for key in ("path", "sha256", "size")})
        spec = ExecutionSpec(workspace.run_id, workspace.workspace_id, workspace.run_epoch,
            call_id, reservation_id, workspace.execution_workspace_ref, workspace.execution_policy_digest,
            self._argv(arguments, paths), ".", arguments["timeout_seconds"], arguments["max_output_bytes"])
        if sum(len(value) for value in spec.argv) > 30000:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep command exceeds the controlled execution argv limit.")
        manifest = canonical_bytes({"arguments": arguments, "files": observed, "coverage": coverage,
                                    "profile": asdict(self.profile)}, 65536)
        return PreparedGrep(spec, manifest)

    def _parse(self, facts: ProcessFacts, sources: dict[str, dict[str, Any]],
               arguments: dict[str, Any], coverage: dict[str, int], check: Checkpoint) -> NativeObservation:
        observation = facts.observation
        if (observation is None or not ForegroundProcessTool._verified(observation, observation.identity)
                or facts.truncated or facts.stderr or observation.stop_reason is not None
                or observation.exit_code not in {0, 1}
                or facts.outcome not in {"succeeded", "failed"}
                or facts.error_code not in {None, "PROCESS_EXIT_NONZERO"}):
            raise GrepExecutionError(facts.error_code or "GREP_SCAN_FAILED", facts)
        matches: list[dict[str, Any]] = []
        summary = False
        actual_matches = 0
        try:
            for raw in facts.stdout.splitlines():
                check()
                event = loads(raw)
                if type(event) is not dict or set(event) != {"type", "data"} or summary:
                    raise ValueError("event")
                kind = event["type"]
                data = event["data"]
                if kind == "summary":
                    summary = True
                    continue
                if kind not in {"begin", "end", "match", "context"} or type(data) is not dict:
                    raise ValueError("event type")
                path_data = data["path"]
                if type(path_data) is not dict or set(path_data) != {"text"}:
                    raise ValueError("path")
                path = path_data["text"].replace("\\", "/")
                if not path.startswith("./") or path[2:] not in sources:
                    raise ValueError("file binding")
                path = path[2:]
                if kind in {"begin", "end"}:
                    continue
                line = data["line_number"]
                text_data = data["lines"]
                if (type(line) is not int or line < 1 or type(text_data) is not dict
                        or set(text_data) != {"text"} or type(text_data["text"]) is not str):
                    raise ValueError("line")
                source_lines = sources[path]["lines"]
                if line > len(source_lines) or source_lines[line - 1] != text_data["text"]:
                    raise ValueError("original line binding")
                if kind == "match":
                    actual_matches += 1
                if kind == "match" and len(matches) < arguments["max_matches"]:
                    context = arguments["context_lines"]
                    def visible(value: str) -> str:
                        return value.removesuffix("\n").removesuffix("\r")
                    matches.append({"path": path, "line": line, "text": text_data["text"].removesuffix("\n").removesuffix("\r"),
                                    "sha256": sources[path]["sha256"],
                                    "before": [visible(value) for value in source_lines[max(0, line - context - 1):line - 1]],
                                    "after": [visible(value) for value in source_lines[line:line + context]]})
            if not summary or (observation.exit_code == 1) != (actual_matches == 0):
                raise ValueError("exit/match binding")
        except ContractError as exc:
            reason = exc.code if exc.code in {"TOOL_TIMEOUT", "TOOL_CANCELLED"} else "GREP_OUTPUT_INVALID"
            raise GrepExecutionError(reason, facts) from exc
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise GrepExecutionError("GREP_OUTPUT_INVALID", facts) from exc
        except ExecutionError as exc:
            raise GrepExecutionError(exc.code, facts) from exc
        incomplete = actual_matches > len(matches)
        incomplete = incomplete or bool(coverage["excluded_entries"] or coverage["unsupported_entries"])
        result = NativeObservation({"matches": matches, "scope": arguments["scope"],
            "coverage": {**coverage, "files_searched": len(sources), "incomplete": incomplete}},
            {"profile": RG_PROFILE, "executable_sha256": self.profile.executable_sha256,
             "root_identity": asdict(self.directory.workspace.root_identity), "atomic_snapshot": False,
             "spec_digest": facts.spec_digest, "process": asdict(observation),
             "stdout_sha256": hashlib.sha256(facts.stdout).hexdigest(),
             "stderr_sha256": hashlib.sha256(facts.stderr).hexdigest()}, incomplete)
        _, schema = grep_schemas()
        if next(Draft202012Validator(schema).iter_errors(result.data), None) is not None:
            raise GrepExecutionError("TOOL_RESULT_LIMIT", facts)
        canonical_bytes(result.data, 1048576)
        return result

    def _run(self, prepared: PreparedGrep, reservation: ExecutionReservation,
             checkpoint: Checkpoint, cancelled: threading.Event) -> GrepResult:
        input_owner = self.input_owner
        process = self.process
        def check() -> None:
            if cancelled.is_set():
                raise ExecutionError("TOOL_CANCELLED")
            checkpoint()
        check()
        if reservation.spec_digest != _spec_digest(prepared.spec):
            raise ExecutionError("RESERVATION_MISMATCH")
        self.profile.verify()
        if type(prepared.manifest) is not bytes or len(prepared.manifest) > 65536:
            raise ExecutionError("GREP_PREPARATION_MISMATCH")
        manifest = loads(prepared.manifest)
        if (type(manifest) is not dict or set(manifest) != {"arguments", "files", "coverage", "profile"}
                or manifest["profile"] != asdict(self.profile) or type(manifest["files"]) is not list
                or len(manifest["files"]) > _MAX_FILES):
            raise ExecutionError("GREP_PREPARATION_MISMATCH")
        for item in manifest["files"]:
            if (type(item) is not dict or set(item) != {"path", "sha256", "size"}
                    or type(item["path"]) is not str or not 1 <= len(item["path"]) <= 1024
                    or type(item["sha256"]) is not str or len(item["sha256"]) != 64
                    or any(char not in "0123456789abcdef" for char in item["sha256"])
                    or type(item["size"]) is not int or not 0 <= item["size"] <= _MAX_FILE_BYTES):
                raise ExecutionError("GREP_PREPARATION_MISMATCH")
        arguments = manifest["arguments"]
        self._arguments(arguments)
        paths, coverage = self._inventory(arguments["scope"])
        if (paths != [item["path"] for item in manifest["files"]] or coverage != manifest["coverage"]
                or prepared.spec.argv != self._argv(arguments, paths) or prepared.spec.cwd != "."
                or prepared.spec.timeout_seconds != arguments["timeout_seconds"]
                or prepared.spec.max_output_bytes != arguments["max_output_bytes"]
                or prepared.spec.environment_profile_ref != "minimal.v1"):
            raise ExecutionError("GREP_PREPARATION_MISMATCH")
        if not paths:
            return GrepResult(NativeObservation({"matches": [], "scope": arguments["scope"],
                "coverage": {**coverage, "files_searched": 0,
                             "incomplete": bool(coverage["excluded_entries"] or coverage["unsupported_entries"])}},
                {"profile": RG_PROFILE, "process_started": False,
                 "root_identity": asdict(self.directory.workspace.root_identity), "atomic_snapshot": False},
                bool(coverage["excluded_entries"] or coverage["unsupported_entries"])), None)
        record = input_owner._begin(prepared, process, sum(item["size"] for item in manifest["files"]))
        sources = {}
        total_bytes = total_lines = 0
        facts: ProcessFacts | None = None
        result: GrepResult | None = None
        error: BaseException | None = None
        dispatched = False
        try:
            for expected in manifest["files"]:
                check()
                path = expected["path"]
                self.directory._allowed(path, "read", required=True)
                content = record.locks.enter_context(self.directory.workspace.locked_file(path))
                item = self._content(path, content)
                total_bytes += item["size"]
                total_lines += len(item["lines"])
                if total_bytes > _MAX_TOTAL_BYTES or total_lines > _MAX_TOTAL_LINES:
                    raise WorkspaceError("TOOL_SCAN_LIMIT", "Grep inventory exceeds the total content limit.")
                if {key: item[key] for key in ("path", "sha256", "size")} != expected:
                    raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Grep file changed before execution.")
                sources[path] = item
            check()
            input_owner._executing(record)
            dispatched = True
            facts = process._run(prepared.spec, reservation, check, cancelled)
            result = GrepResult(self._parse(facts, sources, arguments, coverage, check), facts)
        except BaseException as exc:
            error = exc
        try:
            retained = input_owner._finish(record, facts, dispatched=dispatched)
        finally:
            record.operation.release()
        if error is not None and not isinstance(error, Exception):
            raise error
        if retained is not None:
            if facts is None:
                facts = ProcessFacts("unknown", None, b"", b"", False, "GREP_EXECUTION_UNVERIFIED",
                    _spec_digest(prepared.spec), datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
            raise GrepExecutionError(getattr(error, "code", "GREP_EXECUTION_UNVERIFIED"), facts,
                                     retained_inputs=retained) from error
        if error is not None:
            raise error
        if result is None:
            raise ExecutionError("GREP_EXECUTION_UNVERIFIED")
        return result

    async def execute(self, prepared: PreparedGrep, reservation: ExecutionReservation,
                      control: ExecutionControl) -> GrepResult:
        control.check()
        cancelled = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(self._run, prepared, reservation, control.check, cancelled))
        while True:
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                cancelled.set()
                if worker.done():
                    return worker.result()
