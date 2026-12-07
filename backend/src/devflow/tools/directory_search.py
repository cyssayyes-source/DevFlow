"""Independent bounded directory/glob tools; frozen list_files stays unchanged."""

from __future__ import annotations

from copy import deepcopy
import hashlib
from importlib.metadata import PackageNotFoundError, version
from importlib.resources import files
from typing import Any, cast

from jsonschema import Draft202012Validator

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import validate_relative_path
from devflow.runtime.ports.workspace import WorkspaceError

from .native_types import NativeObservation
from .readonly import ReadOnlyTools, _json


GLOB_PROFILE = "pathspec-gitignore-basic-1.1.1-case-sensitive-hidden-v1"


def directory_search_schemas(operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if operation not in {"list_directory", "glob_search"}:
        raise ValueError("Unknown directory search operation")
    document = loads(files("devflow.tools").joinpath("directory-search-v1.json").read_bytes())
    tool = document["tools"][operation]
    return deepcopy(tool["input"]), deepcopy(tool["output"])


def _validate(operation: str, arguments: dict[str, Any]) -> None:
    schema, _ = directory_search_schemas(operation)
    # The proposal is independent of the frozen native v1 argument validator.
    from .validation import canonical_bytes
    canonical_bytes(arguments, 16384)
    if next(Draft202012Validator(schema).iter_errors(arguments), None) is not None:
        raise ContractError("Invalid directory search arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
    if any(type(arguments[key]) is not int for key in ("max_depth", "max_entries", "max_results") if key in arguments):
        raise ContractError("Directory bounds must be integers", "TOOL_SCHEMA_VALIDATION_FAILED")


def _snapshot(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    from .validation import canonical_bytes
    snapshot = loads(canonical_bytes(arguments, 16384))
    _validate(operation, snapshot)
    return cast(dict[str, Any], snapshot)


class DirectorySearchTools(ReadOnlyTools):
    """Trusted guard controls exclusions; no repository ignore file is loaded.

    Depth one lists the scope's direct entries. A deeper directory is returned
    as an entry but is not opened beyond the requested depth. Hidden names are
    included. Matching is case-sensitive, including on Windows, with '/' paths.
    """

    def inventory(self, path: str, max_depth: int) -> tuple[list[dict[str, Any]], str, dict[str, int]]:
        validate_relative_path(path, directory=True)
        if type(max_depth) is not int or not 1 <= max_depth <= self.limits.max_depth:
            raise WorkspaceError("TOOL_SCAN_LIMIT", "Requested depth exceeds the configured limit.")
        self._allowed(path, "list", required=True)
        entries: list[dict[str, Any]] = []
        fingerprint = hashlib.sha256()
        scanned = excluded = depth_limited = 0
        pending = [(path, 1)]
        while pending:
            directory, depth = pending.pop()
            self._allowed(directory, "list", required=True)
            descendants: list[str] = []
            with self.workspace.scandir(directory) as listing:
                local = []
                for name in listing:
                    self.checkpoint()
                    scanned += 1
                    if scanned > self.limits.max_scan_entries:
                        raise WorkspaceError("TOOL_SCAN_LIMIT", "Directory inventory exceeds the scan limit.")
                    relative = name if directory == "." else f"{directory}/{name}"
                    validate_relative_path(relative)
                    if len(relative) > 1024:
                        raise WorkspaceError("TOOL_SCAN_LIMIT", "Observed path exceeds the tool contract limit.")
                    if not self._allowed(relative, "list"):
                        excluded += 1
                        continue
                    local.append((relative, listing.stat(name)))
                for relative, info in sorted(local, key=lambda item: item[0]):
                    self.checkpoint()
                    kind = self._kind(info)
                    entries.append({"path": relative, "kind": kind, "depth": depth})
                    fingerprint.update(_json([relative, kind, info.st_dev, info.st_ino]))
                    if kind == "directory":
                        if depth < max_depth:
                            descendants.append(relative)
                        else:
                            depth_limited += 1
            pending.extend((child, depth + 1) for child in reversed(descendants))
        entries.sort(key=lambda item: item["path"])
        coverage = {"scanned_entries": scanned, "excluded_entries": excluded,
                    "depth_limited_directories": depth_limited}
        fingerprint.update(_json([path, max_depth, coverage]))
        return entries, fingerprint.hexdigest(), coverage

    def _page(self, entries: list[dict[str, Any]], *, arguments: dict[str, Any],
              inventory: str, scope: str, coverage: dict[str, int], maximum: int,
              operation: str) -> NativeObservation:
        query = {key: value for key, value in arguments.items()
                 if key not in {"cursor", "max_entries", "max_results"}}
        binding = _json([operation, query]).decode("utf-8")
        offset = self._offset(arguments.get("cursor"), binding, True, inventory)
        if offset > len(entries):
            raise WorkspaceError("TOOL_CURSOR_INVALID", "Cursor is outside the observed inventory.")
        selected = []
        size = 4096
        for entry in entries[offset:offset + maximum]:
            self.checkpoint()
            entry_size = len(_json(entry)) + 1
            if size + entry_size > self.limits.max_result_bytes:
                break
            selected.append(entry)
            size += entry_size
        end = offset + len(selected)
        more = end < len(entries)
        if more and not selected:
            raise WorkspaceError("TOOL_RESULT_LIMIT", "A directory entry exceeds the result byte limit.")
        incomplete = bool(more or coverage["excluded_entries"] or coverage["depth_limited_directories"])
        reasons = (["page_limit"] if more else [])
        if coverage["excluded_entries"]:
            reasons.append("access_excluded")
        if coverage["depth_limited_directories"]:
            reasons.append("depth_limit")
        data = {"entries": selected,
                "next_cursor": self._cursor(binding, True, inventory, end) if more else None,
                "scope": scope, "max_depth": arguments["max_depth"],
                "coverage": {**coverage, "incomplete_reasons": reasons}}
        evidence = self._evidence(inventory_sha256=inventory, profile=(GLOB_PROFILE if operation == "glob_search"
                                  else "directory-depth-v1"), ignore_policy="trusted_access_guard_only",
                                  hidden_files="included", case_sensitive=True)
        return self._result(data, evidence, incomplete)

    def list_directory(self, arguments: dict[str, Any]) -> NativeObservation:
        arguments = _snapshot("list_directory", arguments)
        entries, inventory, coverage = self.inventory(arguments["path"], arguments["max_depth"])
        return self._page(entries, arguments=arguments, inventory=inventory, scope=arguments["path"],
                          coverage=coverage, maximum=arguments["max_entries"], operation="list_directory")

    def glob_search(self, arguments: dict[str, Any]) -> NativeObservation:
        arguments = _snapshot("glob_search", arguments)
        patterns = arguments["patterns"]
        for pattern in patterns:
            segments = pattern.split("/")
            if (pattern.startswith(("!", "#", "/")) or pattern.endswith("/")
                    or "\\" in pattern or "\x00" in pattern or "\n" in pattern or "\r" in pattern
                    or any(part in {".", "..", ""} for part in segments)
                    or sum(pattern.count(char) for char in "*?[") > 16
                    or segments.count("**") > 1
                    or any(part != "**" and part.count("*") > 1 for part in segments)):
                raise WorkspaceError("GLOB_PATTERN_UNSUPPORTED", "Glob pattern is outside the fixed matching profile.")
        try:
            if version("pathspec") != "1.1.1":
                raise WorkspaceError("EXECUTION_CAPABILITY_UNAVAILABLE", "pathspec 1.1.1 is required.")
            from pathspec import PathSpec
            matcher = PathSpec.from_lines("gitignore", patterns)
        except (ImportError, PackageNotFoundError) as exc:
            raise WorkspaceError("EXECUTION_CAPABILITY_UNAVAILABLE", "pathspec 1.1.1 is required.") from exc
        except ValueError as exc:
            raise WorkspaceError("GLOB_PATTERN_UNSUPPORTED", "Invalid glob pattern.") from exc
        entries, inventory, coverage = self.inventory(arguments["scope"], arguments["max_depth"])
        prefix = "" if arguments["scope"] == "." else arguments["scope"] + "/"
        matched = []
        for entry in entries:
            self.checkpoint()
            if entry["kind"] == "file" and matcher.match_file(entry["path"][len(prefix):]):
                matched.append(entry)
        return self._page(matched, arguments=arguments, inventory=inventory, scope=arguments["scope"],
                          coverage=coverage, maximum=arguments["max_results"], operation="glob_search")
