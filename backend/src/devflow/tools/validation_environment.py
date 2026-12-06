"""Bounded facts about this Python process and selected installed distributions."""

from dataclasses import asdict
import base64
import csv
from email import policy
from email.parser import BytesParser
import hashlib
import importlib.metadata as metadata
import io
import os
from pathlib import Path, PurePosixPath
import re
import site
import stat
import sys
import sysconfig
from typing import Any

from contracts.validation import loads
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.workspace.windows import WindowsWorkspace, validate_relative_path
from devflow.runtime.ports.backend_process import BackendProcessError, BackendProcessIdentity
from devflow.runtime.ports.validation_facts import (
    CANONICAL_VERSION, SELECTION_VERSION, EnvironmentFacts, EnvironmentSelection,
    EvidenceDocument, ValidationFactsError, ValidationLimits,
)
from devflow.runtime.ports.workspace import WorkspaceError
from .validation_documents import canonical_document, read_document


_PROFILE = "python-environment.v1"
_NAMES = frozenset({
    "PYTHONHASHSEED", "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE",
    "PYTHONNOUSERSITE", "PYTHONSAFEPATH", "PYTHONOPTIMIZE", "PYTHONWARNINGS",
    "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "LANG", "LC_ALL", "TZ",
    "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
})
_LIMITATIONS = (
    "current_process_only", "selected_distributions_only", "record_declared_files_only",
    "startup_native_and_cached_code_not_attested", "controlled_local_not_isolation",
)
_REASONS = frozenset({
    "PROCESS_IDENTITY_UNVERIFIED", "ENVIRONMENT_VALUE_UNVERIFIED", "FILE_UNVERIFIED",
    "FILE_CHANGED_DURING_CAPTURE", "FILE_BYTE_LIMIT", "TOTAL_BYTE_LIMIT", "ENTRY_LIMIT",
    "IMPORT_PATH_UNVERIFIED", "DISTRIBUTION_METADATA_INVALID", "DISTRIBUTION_DUPLICATE",
    "DISTRIBUTION_MISSING", "DISTRIBUTION_RECORD_MISSING", "DISTRIBUTION_RECORD_INVALID",
    "DISTRIBUTION_RECORD_MISMATCH", "DISTRIBUTION_EDITABLE", "DISTRIBUTION_PATH_UNVERIFIED",
    "DISTRIBUTION_UNRECORDED_METADATA", "DISTRIBUTION_METADATA_CHANGED", "TOOL_ORIGIN_UNVERIFIED", "TOOL_FILES_UNVERIFIED",
    "RUNTIME_VALUE_UNVERIFIED", "ENVIRONMENT_CHANGED",
})
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_DIST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?\Z")
_CONFIG = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
_SECRET = re.compile(r"secret|password|token|api.?key|authorization|credential|cookie", re.I)


def _normal_name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _string(value: Any, maximum: int = 4096, *, empty: bool = False) -> str:
    if type(value) is not str or len(value) > maximum or (not value and not empty) or "\0" in value:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    return value


def _object(value: Any, keys: set[str]) -> dict[str, Any]:
    if type(value) is not dict or set(value) != keys:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    return value


def _array(value: Any, maximum: int) -> list[Any]:
    if type(value) is not list or len(value) > maximum:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    return value


def _integer(value: Any, maximum: int = 2**64 - 1) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    return value


def _reasons(value: Any) -> list[str]:
    result = [_string(item, 64) for item in _array(value, len(_REASONS))]
    if result != sorted(set(result)) or not set(result) <= _REASONS:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    return result


def _validate_selection(selection: EnvironmentSelection, limits: ValidationLimits) -> None:
    if selection.version != SELECTION_VERSION:
        raise ValidationFactsError("ENVIRONMENT_SELECTION_VERSION")
    if (type(selection.distributions) is not tuple or len(selection.distributions) > limits.max_distributions
            or any(type(name) is not str or _DIST.fullmatch(name) is None for name in selection.distributions)
            or len({_normal_name(name) for name in selection.distributions}) != len(selection.distributions)):
        raise ValidationFactsError("ENVIRONMENT_DISTRIBUTION_SELECTION")
    if (type(selection.environment_names) is not tuple or len(selection.environment_names) > len(_NAMES)
            or any(type(name) is not str or name not in _NAMES for name in selection.environment_names)
            or len(set(selection.environment_names)) != len(selection.environment_names)):
        raise ValidationFactsError("ENVIRONMENT_NAME_NOT_ALLOWLISTED")
    if type(selection.configuration) is not tuple or len(selection.configuration) > 64:
        raise ValidationFactsError("ENVIRONMENT_CONFIGURATION_INVALID")
    names = set()
    for pair in selection.configuration:
        if (type(pair) is not tuple or len(pair) != 2 or type(pair[0]) is not str
                or _CONFIG.fullmatch(pair[0]) is None or _SECRET.search(pair[0])
                or pair[0] in names):
            raise ValidationFactsError("ENVIRONMENT_CONFIGURATION_INVALID")
        _string(pair[1], 1024, empty=True)
        names.add(pair[0])


def _selection_document(selection: EnvironmentSelection) -> dict[str, Any]:
    return {"version": selection.version, "distributions": list(selection.distributions),
            "environment_names": list(selection.environment_names),
            "configuration": [list(pair) for pair in selection.configuration]}


def _read_selection(value: Any, limits: ValidationLimits) -> EnvironmentSelection:
    value = _object(value, {"version", "distributions", "environment_names", "configuration"})
    pairs = _array(value["configuration"], 64)
    for pair in pairs:
        if type(pair) is not list or len(pair) != 2:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    selection = EnvironmentSelection(tuple(_array(value["distributions"], limits.max_distributions)),
                                     tuple(_array(value["environment_names"], len(_NAMES))),
                                     tuple((pair[0], pair[1]) for pair in pairs), value["version"])
    _validate_selection(selection, limits)
    return selection


class _Capture:
    def __init__(self, limits: ValidationLimits) -> None:
        self.limits = limits
        self.total_bytes = 0
        self.entries = 0
        self.reasons: set[str] = set()

    def entry(self) -> None:
        self.entries += 1
        if self.entries > self.limits.max_entries:
            raise ValidationFactsError("ENTRY_LIMIT")

    def read(self, path: Path) -> tuple[bytes, dict[str, Any]]:
        self.entry()
        path = Path(os.path.abspath(path))
        try:
            info = path.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ValidationFactsError("FILE_UNVERIFIED")
            if info.st_size > self.limits.max_file_bytes:
                raise ValidationFactsError("FILE_BYTE_LIMIT")
            if self.total_bytes + info.st_size > self.limits.max_total_bytes:
                raise ValidationFactsError("TOTAL_BYTE_LIMIT")
            remaining = self.limits.max_total_bytes - self.total_bytes
            if remaining < 1:
                raise ValidationFactsError("TOTAL_BYTE_LIMIT")
            workspace = WindowsWorkspace(path.parent, max_file_bytes=min(self.limits.max_file_bytes, remaining))
            observation = workspace.inspect_file(path.name)
            if observation.content is None:
                raise ValidationFactsError("FILE_UNVERIFIED")
            after = path.stat(follow_symlinks=False)
            before_key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            after_key = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if before_key != after_key or len(observation.content) != info.st_size:
                self.reasons.add("FILE_CHANGED_DURING_CAPTURE")
            self.total_bytes += len(observation.content)
            return observation.content, {"path": str(path), "sha256": observation.snapshot.sha256,
                                         "size_bytes": len(observation.content)}
        except (OSError, WorkspaceError) as exc:
            raise ValidationFactsError("FILE_UNVERIFIED") from exc

    def optional_file(self, path: Path) -> dict[str, Any]:
        try:
            return self.read(path)[1]
        except ValidationFactsError as exc:
            self.reasons.add(exc.code)
            return {"path": str(path), "sha256": None, "size_bytes": None}

    def inventory(self) -> tuple[list[dict[str, Any]], bool]:
        result: list[dict[str, Any]] = []
        roots: set[str] = set()
        complete = True
        if len(sys.path) > min(256, self.limits.max_entries):
            self.reasons.add("IMPORT_PATH_UNVERIFIED")
            complete = False
        for item in sys.path[:min(256, self.limits.max_entries)]:
            if type(item) is not str or len(item) > 4096:
                self.reasons.add("IMPORT_PATH_UNVERIFIED")
                complete = False
                continue
            root = Path(os.path.abspath(item or os.curdir))
            key = os.path.normcase(str(root))
            if key in roots:
                continue
            roots.add(key)
            if not root.exists():
                continue
            try:
                with WindowsWorkspace(root).directory() as directory:
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            self.entry()
                            if not entry.name.endswith((".dist-info", ".egg-info", ".egg-link")):
                                continue
                            if not entry.name.endswith(".dist-info"):
                                self.reasons.add("DISTRIBUTION_EDITABLE")
                                complete = False
                                continue
                            location = directory / entry.name
                            try:
                                raw, fact = self.read(location / "METADATA")
                                parsed = BytesParser(policy=policy.compat32).parsebytes(raw, headersonly=True)
                                names, versions = parsed.get_all("Name", []), parsed.get_all("Version", [])
                                if (len(names) != 1 or len(versions) != 1 or type(names[0]) is not str
                                        or _DIST.fullmatch(names[0]) is None):
                                    raise ValidationFactsError("DISTRIBUTION_METADATA_INVALID")
                                version = _string(versions[0], 256)
                                result.append({"name": names[0], "version": version,
                                               "metadata_directory": str(location), "metadata": fact})
                            except (ValidationFactsError, UnicodeError):
                                self.reasons.add("DISTRIBUTION_METADATA_INVALID")
                                complete = False
            except (OSError, WorkspaceError, ValidationFactsError) as exc:
                self.reasons.add(exc.code if isinstance(exc, ValidationFactsError) else "IMPORT_PATH_UNVERIFIED")
                complete = False
                if self.entries > self.limits.max_entries:
                    break
        return sorted(result, key=lambda item: (str(item["name"]).lower(), str(item["metadata_directory"]))), complete

    def distribution(self, requested: str, matches: list[dict[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {"requested": requested, "name": None, "version": None,
                                  "metadata_directory": None, "status": "unknown", "files": [],
                                  "uncertainty_reasons": []}
        reasons: set[str] = set()
        if len(matches) != 1:
            reasons.add("DISTRIBUTION_MISSING" if not matches else "DISTRIBUTION_DUPLICATE")
            result["status"] = "missing" if not matches else "unknown"
        else:
            found = matches[0]
            result.update({key: found[key] for key in ("name", "version", "metadata_directory")})
            directory = Path(found["metadata_directory"])
            install = metadata.Distribution.at(directory)
            try:
                record, _ = self.read(directory / "RECORD")
            except ValidationFactsError as exc:
                reasons.update({"DISTRIBUTION_RECORD_MISSING", exc.code})
            else:
                records: list[tuple[str, str, str]] = []
                names: set[str] = set()
                try:
                    reader = csv.reader(io.StringIO(record.decode("utf-8", errors="strict"), newline=""), strict=True)
                    for row in reader:
                        if len(records) >= self.limits.max_entries or len(row) != 3:
                            raise ValidationFactsError("DISTRIBUTION_RECORD_INVALID")
                        relative, expected_hash, expected_size = row
                        validate_relative_path(relative)
                        if PurePosixPath(relative).is_absolute() or relative.casefold() in names:
                            raise ValidationFactsError("DISTRIBUTION_RECORD_INVALID")
                        if (len(expected_hash) > 128 or len(expected_size) > 20
                                or expected_size and (not expected_size.isascii() or not expected_size.isdecimal())):
                            raise ValidationFactsError("DISTRIBUTION_RECORD_INVALID")
                        names.add(relative.casefold())
                        records.append((relative, expected_hash, expected_size))
                except (ValueError, UnicodeError, csv.Error, WorkspaceError):
                    reasons.add("DISTRIBUTION_RECORD_INVALID")
                for relative, expected_hash, expected_size in records:
                    if reasons & {"ENTRY_LIMIT", "TOTAL_BYTE_LIMIT"}:
                        break
                    path = Path(str(install.locate_file(relative)))
                    if not path.is_relative_to(directory.parent):
                        reasons.add("DISTRIBUTION_PATH_UNVERIFIED")
                        continue
                    try:
                        raw, fact = self.read(path)
                    except ValidationFactsError as exc:
                        reasons.add(exc.code)
                        continue
                    file_fact = {**fact, "record_path": relative, "record_hash": expected_hash or None,
                                 "record_size": int(expected_size) if expected_size else None}
                    result["files"].append(file_fact)
                    if path == directory / "METADATA" and fact != found["metadata"]:
                        reasons.add("DISTRIBUTION_METADATA_CHANGED")
                    if path == directory / "RECORD" and raw != record:
                        reasons.add("DISTRIBUTION_METADATA_CHANGED")
                    if expected_size and len(raw) != int(expected_size):
                        reasons.add("DISTRIBUTION_RECORD_MISMATCH")
                    if expected_hash:
                        algorithm, separator, encoded = expected_hash.partition("=")
                        if algorithm not in {"sha256", "sha384", "sha512"} or not separator:
                            reasons.add("DISTRIBUTION_RECORD_INVALID")
                        else:
                            actual = base64.urlsafe_b64encode(hashlib.new(algorithm, raw).digest()).rstrip(b"=").decode("ascii")
                            if actual != encoded:
                                reasons.add("DISTRIBUTION_RECORD_MISMATCH")
                    elif path != directory / "RECORD":
                        reasons.add("DISTRIBUTION_RECORD_INVALID")
                    if path.suffix.lower() in {".pth", ".egg-link"}:
                        reasons.add("DISTRIBUTION_EDITABLE")
                    if path.name == "direct_url.json" and path.parent == directory:
                        try:
                            direct = loads(raw)
                            if type(direct) is not dict or type(direct.get("dir_info", {})) is not dict:
                                raise ValueError
                            if direct.get("dir_info", {}).get("editable") is True:
                                reasons.add("DISTRIBUTION_EDITABLE")
                        except ValueError:
                            reasons.add("DISTRIBUTION_METADATA_INVALID")
                for name in ("METADATA", "RECORD"):
                    if f"{directory.name}/{name}".casefold() not in names:
                        reasons.add("DISTRIBUTION_UNRECORDED_METADATA")
                result["files"].sort(key=lambda item: item["record_path"])
                result["status"] = "verified" if not reasons else "unknown"
        result["uncertainty_reasons"] = sorted(reasons)
        self.reasons.update(reasons)
        return result


class PythonEnvironmentCollector:
    """Capture only this process; selected dependency scope is supplied by runtime.

    No subprocess, imports from a project, package installation or lockfile is
    used. Canonical details are restricted evidence, never renderer output.
    """

    def __init__(self, *, selection: EnvironmentSelection, limits: ValidationLimits | None = None) -> None:
        self.limits = limits or ValidationLimits()
        _validate_selection(selection, self.limits)
        self.selection = selection
        self._sticky: set[str] = set()
        self._previous: EvidenceDocument | None = None

    def capture_current(self) -> EnvironmentFacts:
        capture = _Capture(self.limits)
        process = None
        try:
            with WindowsBackendProcessProbe() as probe:
                process = probe.capture_current()
        except (BackendProcessError, OSError):
            capture.reasons.add("PROCESS_IDENTITY_UNVERIFIED")
        executable = capture.optional_file(Path(sys.executable))
        base_executable = capture.optional_file(Path(getattr(sys, "_base_executable", sys.executable)))
        runtime: dict[str, Any] = {
            "executable": executable, "base_executable": base_executable, "version": sys.version,
            "implementation": {"name": sys.implementation.name, "cache_tag": sys.implementation.cache_tag,
                               "version": list(sys.implementation.version)},
            "platform": sys.platform, "flags": {name: getattr(sys.flags, name) for name in dir(sys.flags)
                                                  if not name.startswith("_") and type(getattr(sys.flags, name)) in (int, bool)},
            "sys_path": list(sys.path), "prefix": sys.prefix, "base_prefix": sys.base_prefix,
            "exec_prefix": sys.exec_prefix, "base_exec_prefix": sys.base_exec_prefix,
            "site": {"directories": list(site.getsitepackages()), "user_site": site.getusersitepackages(),
                     "enabled": site.ENABLE_USER_SITE}, "cwd": os.getcwd(),
        }
        for key in ("sys_path",):
            if len(runtime[key]) > 256:
                runtime[key] = runtime[key][:256]
                capture.reasons.add("RUNTIME_VALUE_UNVERIFIED")
        if len(runtime["site"]["directories"]) > 256:
            runtime["site"]["directories"] = runtime["site"]["directories"][:256]
            capture.reasons.add("RUNTIME_VALUE_UNVERIFIED")
        tool_directory = Path(sysconfig.get_path("stdlib")) / "unittest"
        tool_files = []
        try:
            with WindowsWorkspace(tool_directory).directory() as directory:
                with os.scandir(directory) as entries:
                    names = []
                    for entry in entries:
                        capture.entry()
                        if entry.name.endswith(".py"):
                            names.append(entry.name)
                    for name in sorted(names):
                        tool_files.append(capture.optional_file(directory / name))
        except (OSError, WorkspaceError, ValidationFactsError):
            capture.reasons.add("TOOL_FILES_UNVERIFIED")
        loaded = getattr(sys.modules.get("unittest"), "__file__", None)
        if loaded is not None and os.path.normcase(os.path.abspath(loaded)) != os.path.normcase(str(tool_directory / "__init__.py")):
            capture.reasons.add("TOOL_ORIGIN_UNVERIFIED")
        inventory, complete = capture.inventory()
        selected = {_normal_name(name) for name in self.selection.distributions}
        dependencies = [capture.distribution(name, [item for item in inventory if _normal_name(item["name"]) == _normal_name(name)])
                        for name in self.selection.distributions]
        environment = []
        for name in self.selection.environment_names:
            value = os.environ.get(name)
            state = "absent" if value is None else "present"
            if value is not None:
                try:
                    _string(value, 32767, empty=True)
                except ValidationFactsError:
                    value, state = None, "unknown"
                    capture.reasons.add("ENVIRONMENT_VALUE_UNVERIFIED")
            environment.append({"name": name, "state": state, "value": value})
        body: dict[str, Any] = {
            "profile": _PROFILE, "canonical_version": CANONICAL_VERSION,
            "selection": _selection_document(self.selection), "runtime": runtime,
            "tool": {"name": "unittest", "version_source": "sys.version", "directory": str(tool_directory),
                     "files": tool_files, "loaded_origin": loaded},
            "environment": environment, "distributions": dependencies,
            "omitted_distributions": [item for item in inventory if _normal_name(item["name"]) not in selected],
            "inventory_complete": complete, "limitations": list(_LIMITATIONS),
        }
        basis = canonical_document(body, maximum=self.limits.max_document_bytes)
        if self._previous is not None and self._previous != basis:
            self._sticky.add("ENVIRONMENT_CHANGED")
        self._previous = basis
        self._sticky.update(capture.reasons)
        body["uncertainty_reasons"] = sorted(self._sticky)
        fingerprint = basis
        document = canonical_document({**body, "process": asdict(process) if process else None,
                                       "fingerprint_sha256": fingerprint.sha256}, maximum=self.limits.max_document_bytes)
        facts = EnvironmentFacts(process, executable["path"], executable["sha256"], sys.version, self.selection,
                                 tuple(sorted(self._sticky)), document, fingerprint)
        verify_environment(facts, limits=self.limits)
        return facts


def _file_fact(value: Any, limits: ValidationLimits, *, record: bool = False) -> None:
    keys = {"path", "sha256", "size_bytes"}
    if record:
        keys |= {"record_path", "record_hash", "record_size"}
    value = _object(value, keys)
    _string(value["path"])
    if value["sha256"] is None:
        if value["size_bytes"] is not None:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    else:
        if type(value["sha256"]) is not str or _HEX.fullmatch(value["sha256"]) is None:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        _integer(value["size_bytes"], limits.max_file_bytes)
    if record:
        validate_relative_path(_string(value["record_path"], 1024))
        if value["record_hash"] is not None:
            _string(value["record_hash"], 128)
        if value["record_size"] is not None:
            _integer(value["record_size"])


def environment_from_document(document: EvidenceDocument, *, limits: ValidationLimits | None = None) -> EnvironmentFacts:
    bounds = limits or ValidationLimits()
    value = read_document(document, maximum=bounds.max_document_bytes)
    _object(value, {"profile", "canonical_version", "selection", "runtime", "tool", "environment",
                    "distributions", "omitted_distributions", "inventory_complete", "limitations",
                    "uncertainty_reasons", "process", "fingerprint_sha256"})
    if value["profile"] != _PROFILE or value["canonical_version"] != CANONICAL_VERSION or value["limitations"] != list(_LIMITATIONS):
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    selection = _read_selection(value["selection"], bounds)
    reasons = _reasons(value["uncertainty_reasons"])
    if type(value["inventory_complete"]) is not bool:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    if not value["inventory_complete"] and not set(reasons) & {
        "IMPORT_PATH_UNVERIFIED", "DISTRIBUTION_METADATA_INVALID", "DISTRIBUTION_EDITABLE",
        "ENTRY_LIMIT", "FILE_BYTE_LIMIT", "TOTAL_BYTE_LIMIT",
    }:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    runtime = _object(value["runtime"], {"executable", "base_executable", "version", "implementation", "platform",
                                        "flags", "sys_path", "prefix", "base_prefix", "exec_prefix", "base_exec_prefix", "site", "cwd"})
    for name in ("executable", "base_executable"):
        _file_fact(runtime[name], bounds)
        if runtime[name]["sha256"] is None and not set(reasons) & {
            "FILE_UNVERIFIED", "FILE_BYTE_LIMIT", "TOTAL_BYTE_LIMIT", "ENTRY_LIMIT",
        }:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for name in ("version", "platform", "prefix", "base_prefix", "exec_prefix", "base_exec_prefix", "cwd"):
        _string(runtime[name])
    implementation = _object(runtime["implementation"], {"name", "cache_tag", "version"})
    _string(implementation["name"], 128)
    if implementation["cache_tag"] is not None:
        _string(implementation["cache_tag"], 128)
    version = _array(implementation["version"], 5)
    if len(version) != 5:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for index in (0, 1, 2, 4):
        _integer(version[index], 100000)
    _string(version[3], 32)
    if type(runtime["flags"]) is not dict or len(runtime["flags"]) > 64:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for name, flag in runtime["flags"].items():
        _string(name, 64)
        if name in {"dev_mode", "safe_path"}:
            if type(flag) is not bool:
                raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        elif type(flag) is not int or not -1 <= flag <= 100000:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for path in _array(runtime["sys_path"], 256):
        _string(path, empty=True)
    site_value = _object(runtime["site"], {"directories", "user_site", "enabled"})
    for path in _array(site_value["directories"], 256):
        _string(path)
    if type(site_value["user_site"]) is str:
        _string(site_value["user_site"])
    else:
        for path in _array(site_value["user_site"], 256):
            _string(path)
    if site_value["enabled"] is not None and type(site_value["enabled"]) is not bool:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    tool = _object(value["tool"], {"name", "version_source", "directory", "files", "loaded_origin"})
    if tool["name"] != "unittest" or tool["version_source"] != "sys.version":
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    _string(tool["directory"])
    if tool["loaded_origin"] is not None:
        _string(tool["loaded_origin"])
    for fact in _array(tool["files"], bounds.max_entries):
        _file_fact(fact, bounds)
    environment = _array(value["environment"], len(_NAMES))
    if [item.get("name") for item in environment if type(item) is dict] != list(selection.environment_names):
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for item in environment:
        item = _object(item, {"name", "state", "value"})
        if item["state"] == "present":
            _string(item["value"], 32767, empty=True)
        elif item["state"] not in {"absent", "unknown"} or item["value"] is not None:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    distributions = _array(value["distributions"], bounds.max_distributions)
    if [item.get("requested") for item in distributions if type(item) is dict] != list(selection.distributions):
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for item in distributions:
        item = _object(item, {"requested", "name", "version", "metadata_directory", "status", "files", "uncertainty_reasons"})
        local_reasons = _reasons(item["uncertainty_reasons"])
        if not set(local_reasons) <= set(reasons) or item["status"] not in {"verified", "missing", "unknown"}:
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        if (item["status"] == "verified" and local_reasons
                or item["status"] != "verified" and not local_reasons):
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        for key in ("name", "version", "metadata_directory"):
            if item[key] is not None:
                _string(item[key])
            elif item["status"] == "verified":
                raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        files = _array(item["files"], bounds.max_entries)
        if item["status"] == "verified" and (not files or _normal_name(item["name"]) != _normal_name(item["requested"])):
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        paths = []
        for fact in files:
            _file_fact(fact, bounds, record=True)
            if item["status"] == "verified" and fact["sha256"] is None:
                raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
            paths.append(fact["record_path"])
        if paths != sorted(paths) or len(set(path.casefold() for path in paths)) != len(paths):
            raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
        if item["status"] == "verified":
            directory = Path(item["metadata_directory"])
            required = {f"{directory.name}/METADATA", f"{directory.name}/RECORD"}
            if not required <= set(paths):
                raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
            for fact in files:
                if (str(directory.parent / fact["record_path"]) != fact["path"]
                        or fact["record_size"] is not None and fact["record_size"] != fact["size_bytes"]):
                    raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
                expected_hash = fact["record_hash"]
                if expected_hash is None:
                    if fact["record_path"] != f"{directory.name}/RECORD":
                        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
                elif expected_hash.startswith("sha256="):
                    expected = base64.urlsafe_b64encode(bytes.fromhex(fact["sha256"])).rstrip(b"=").decode("ascii")
                    if expected_hash != "sha256=" + expected:
                        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
                elif not expected_hash.startswith(("sha384=", "sha512=")):
                    raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    for item in _array(value["omitted_distributions"], bounds.max_entries):
        item = _object(item, {"name", "version", "metadata_directory", "metadata"})
        for key in ("name", "version", "metadata_directory"):
            _string(item[key])
        _file_fact(item["metadata"], bounds)
    process = None
    if value["process"] is not None:
        raw_process = _object(value["process"], {"local_scope", "pid", "creation_time_100ns"})
        process = BackendProcessIdentity(**raw_process)
    elif "PROCESS_IDENTITY_UNVERIFIED" not in reasons:
        raise ValidationFactsError("ENVIRONMENT_DOCUMENT_INVALID")
    fingerprint = canonical_document({key: item for key, item in value.items()
                                      if key not in {"process", "fingerprint_sha256", "uncertainty_reasons"}},
                                     maximum=bounds.max_document_bytes)
    if value["fingerprint_sha256"] != fingerprint.sha256:
        raise ValidationFactsError("ENVIRONMENT_FINGERPRINT_MISMATCH")
    return EnvironmentFacts(process, runtime["executable"]["path"], runtime["executable"]["sha256"],
                            runtime["version"], selection, tuple(reasons), document, fingerprint)


def verify_environment(facts: EnvironmentFacts, *, limits: ValidationLimits | None = None) -> None:
    if environment_from_document(facts.document, limits=limits) != facts:
        raise ValidationFactsError("ENVIRONMENT_FACTS_MISMATCH")
