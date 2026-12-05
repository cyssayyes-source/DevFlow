"""Bounded native observations for the frozen v1 read-only tools."""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import hashlib
import hmac
import io
import json
import os
import secrets
import stat
from typing import Any, Iterator, Literal

from contracts.tools import validate_tool_arguments
from devflow.infrastructure.workspace.windows import (
    WindowsWorkspace, decode_text, validate_relative_path,
)
from devflow.runtime.ports.workspace import FileObservation, WorkspaceError
from devflow.tools.native_types import Checkpoint, FileAccessGuard, NativeObservation


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True, allow_nan=False).encode("utf-8")


def _lines(text: str) -> Iterator[str]:
    with io.StringIO(text, newline=None) as stream:
        for line in stream:
            yield line[:-1] if line.endswith("\n") else line


@dataclass(frozen=True)
class ReadOnlyLimits:
    max_scan_entries: int = 10000
    max_depth: int = 64
    max_total_read_bytes: int = 64 * 1024 * 1024
    max_result_bytes: int = 220000

    def __post_init__(self) -> None:
        for value, maximum in ((self.max_scan_entries, 100000), (self.max_depth, 128),
                               (self.max_total_read_bytes, 256 * 1024 * 1024),
                               (self.max_result_bytes, 220000)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Read-only limits must be positive bounded integers.")
        if self.max_result_bytes < 4096:
            raise ValueError("Result limit must allow the bounded evidence envelope.")


class ReadOnlyTools:
    """Return facts; the caller persists restricted evidence and publishes projections.

    Guard and checkpoint are trusted per-invocation capabilities. Cursors are
    instance-bound and invalidated by inventory changes; they confer no access.
    """

    def __init__(self, workspace: WindowsWorkspace, *, access_guard: FileAccessGuard,
                 checkpoint: Checkpoint, limits: ReadOnlyLimits | None = None) -> None:
        if not callable(access_guard) or not callable(checkpoint):
            raise TypeError("An access guard and cancellation checkpoint are required.")
        self.workspace = workspace
        self.access_guard = access_guard
        self.checkpoint = checkpoint
        self.limits = limits or ReadOnlyLimits()
        self._cursor_key = secrets.token_bytes(32)

    def _allowed(self, path: str, operation: Literal["list", "read"], *, required: bool = False) -> bool:
        self.checkpoint()
        allowed = self.access_guard(path, operation) is True
        if required and not allowed:
            raise WorkspaceError("FILE_ACCESS_DENIED", "The invocation does not authorize this path.")
        return allowed

    def _evidence(self, **values: Any) -> dict[str, Any]:
        return {"root_identity": asdict(self.workspace.root_identity),
                "atomic_snapshot": False, **values}

    def _result(self, data: dict[str, Any], evidence: dict[str, Any],
                truncated: bool = False) -> NativeObservation:
        self.checkpoint()
        if len(_json({"data": data, "evidence": evidence})) > self.limits.max_result_bytes:
            raise WorkspaceError("TOOL_RESULT_LIMIT", "Observation exceeds the result byte limit.")
        return NativeObservation(data, evidence, truncated)

    @staticmethod
    def _kind(info: os.stat_result) -> str:
        if getattr(info, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(info.st_mode):
            return "link"
        if stat.S_ISDIR(info.st_mode):
            return "directory"
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            return "file"
        return "unsupported"

    def _inventory(self, path: str, recursive: bool) -> tuple[list[dict[str, str]], str, int]:
        validate_relative_path(path, directory=True)
        self._allowed(path, "list", required=True)
        entries: list[dict[str, str]] = []
        fingerprint = hashlib.sha256()
        scanned = 0
        excluded = 0
        pending = [(path, 0)]
        while pending:
            directory, depth = pending.pop()
            if depth > self.limits.max_depth:
                raise WorkspaceError("TOOL_SCAN_LIMIT", "Directory depth exceeds the scan limit.")
            self._allowed(directory, "list", required=True)
            descendants: list[str] = []
            with self.workspace.directory(directory) as resolved:
                local: list[tuple[str, os.stat_result]] = []
                with os.scandir(resolved) as listing:
                    for entry in listing:
                        self.checkpoint()
                        scanned += 1
                        if scanned > self.limits.max_scan_entries:
                            raise WorkspaceError("TOOL_SCAN_LIMIT", "Directory inventory exceeds the scan limit.")
                        relative = entry.name if directory == "." else f"{directory}/{entry.name}"
                        validate_relative_path(relative)
                        if not self._allowed(relative, "list"):
                            excluded += 1
                            continue
                        # DirEntry.stat may omit link count and file identity on Windows.
                        local.append((relative, os.stat(resolved / entry.name, follow_symlinks=False)))
                for relative, info in sorted(local, key=lambda item: item[0]):
                    self.checkpoint()
                    kind = self._kind(info)
                    entries.append({"path": relative, "kind": kind})
                    fingerprint.update(_json([relative, kind, info.st_dev, info.st_ino]))
                    if recursive and kind == "directory":
                        descendants.append(relative)
            pending.extend((child, depth + 1) for child in reversed(descendants))
        entries.sort(key=lambda item: item["path"])
        fingerprint.update(_json([path, recursive, excluded]))
        return entries, fingerprint.hexdigest(), excluded

    def _cursor(self, path: str, recursive: bool, digest: str, offset: int) -> str:
        scope = hashlib.sha256(_json([path, recursive])).hexdigest()
        body = _json({"scope": scope, "digest": digest, "offset": offset})
        signature = hmac.digest(self._cursor_key, body, "sha256")
        return base64.urlsafe_b64encode(signature + body).decode("ascii")

    def _offset(self, cursor: str | None, path: str, recursive: bool, digest: str) -> int:
        if cursor is None:
            return 0
        try:
            raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
            signature, body = raw[:32], raw[32:]
            if not hmac.compare_digest(signature, hmac.digest(self._cursor_key, body, "sha256")):
                raise ValueError("signature")
            value = json.loads(body)
            scope = hashlib.sha256(_json([path, recursive])).hexdigest()
            if value != {"scope": scope, "digest": digest,
                         "offset": value.get("offset")} or type(value["offset"]) is not int or value["offset"] < 1:
                raise ValueError("binding")
            return value["offset"]
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise WorkspaceError("TOOL_CURSOR_INVALID", "Cursor is invalid or its inventory has changed.") from exc

    def list_files(self, arguments: dict[str, Any]) -> NativeObservation:
        validate_tool_arguments("list_files", 1, arguments)
        entries, digest, excluded = self._inventory(arguments["path"], arguments["recursive"])
        offset = self._offset(arguments.get("cursor"), arguments["path"], arguments["recursive"], digest)
        if offset > len(entries):
            raise WorkspaceError("TOOL_CURSOR_INVALID", "Cursor is outside the observed inventory.")
        selected: list[dict[str, str]] = []
        size = 4096
        for entry in entries[offset:offset + arguments["max_entries"]]:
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
        cursor = self._cursor(arguments["path"], arguments["recursive"], digest, end) if more else None
        return self._result({"entries": selected, "next_cursor": cursor},
                            self._evidence(inventory_sha256=digest, excluded_entries=excluded,
                                           scope=arguments["path"], recursive=arguments["recursive"]),
                            more or excluded > 0)

    def _read(self, path: str) -> tuple[FileObservation, str, str]:
        validate_relative_path(path)
        self._allowed(path, "read", required=True)
        observation = self.workspace.inspect_file(path)
        if observation.content is None:
            raise WorkspaceError("FILE_NOT_FOUND", "The requested file does not exist.")
        self.checkpoint()
        text, encoding = decode_text(observation.content)
        return observation, text, encoding

    def read_file(self, arguments: dict[str, Any]) -> NativeObservation:
        validate_tool_arguments("read_file", 1, arguments)
        observation, text, encoding = self._read(arguments["path"])
        if arguments.get("expected_sha256", observation.snapshot.sha256) != observation.snapshot.sha256:
            raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Original file bytes differ from the requested hash.")
        start = arguments["start_line"] - 1
        selected: list[str] = []
        size = 4096
        clipped = False
        total_lines = 0
        output_full = False
        for number, line in enumerate(_lines(text)):
            self.checkpoint()
            total_lines += 1
            if number < start or number >= start + arguments["max_lines"] or output_full:
                continue
            visible = line[:65536]
            clipped |= len(visible) < len(line)
            line_size = len(_json(visible)) + 1
            if size + line_size > self.limits.max_result_bytes:
                clipped = True
                output_full = True
                continue
            selected.append(visible)
            size += line_size
        return self._result({"path": arguments["path"], "start_line": arguments["start_line"],
                             "lines": selected, "sha256": observation.snapshot.sha256,
                             "encoding": encoding},
                            self._evidence(file=asdict(observation.snapshot), total_lines=total_lines),
                            clipped or start + len(selected) < total_lines)

    def search_text(self, arguments: dict[str, Any]) -> NativeObservation:
        validate_tool_arguments("search_text", 1, arguments)
        path = arguments["path"]
        parts = validate_relative_path(path, directory=True)
        if not self._allowed(path, "list") and not self._allowed(path, "read"):
            raise WorkspaceError("FILE_ACCESS_DENIED", "The invocation does not authorize this path.")
        if not parts:
            kind = "directory"
        else:
            parent = "/".join(parts[:-1]) or "."
            with self.workspace.directory(parent) as resolved:
                self.workspace._check_case(resolved, parts[-1], allow_missing=False)
                kind = self._kind(os.stat(resolved / parts[-1], follow_symlinks=False))
        if kind == "directory":
            inventory, inventory_digest, excluded = self._inventory(path, True)
            files = [entry["path"] for entry in inventory if entry["kind"] == "file"]
            unsupported = sum(entry["kind"] in {"link", "unsupported"} for entry in inventory)
        elif kind == "file":
            files, inventory_digest, excluded, unsupported = [path], None, 0, 0
        else:
            raise WorkspaceError("FILE_TYPE_UNSUPPORTED", "Search requires an ordinary file or directory.")
        matches: list[dict[str, Any]] = []
        read_bytes = 0
        read_files = 0
        result_size = 4096
        truncated = excluded > 0 or unsupported > 0
        query = arguments["query"] if arguments["case_sensitive"] else arguments["query"].casefold()
        for file in files:
            if read_bytes >= self.limits.max_total_read_bytes:
                truncated = True
                break
            if not self._allowed(file, "read"):
                excluded += 1
                truncated = True
                continue
            observation, text, _ = self._read(file)
            read_bytes += observation.snapshot.size
            if read_bytes > self.limits.max_total_read_bytes:
                raise WorkspaceError("TOOL_SCAN_LIMIT", "Observed file bytes exceed the search scan limit.")
            read_files += 1
            for number, line in enumerate(_lines(text), 1):
                self.checkpoint()
                haystack = line if arguments["case_sensitive"] else line.casefold()
                if query not in haystack:
                    continue
                if len(matches) >= arguments["max_matches"]:
                    truncated = True
                    break
                match = {"path": file, "line": number, "text": line[:4096],
                         "sha256": observation.snapshot.sha256}
                truncated |= len(line) > 4096
                match_size = len(_json(match)) + 1
                if result_size + match_size > self.limits.max_result_bytes:
                    truncated = True
                    break
                matches.append(match)
                result_size += match_size
            else:
                continue
            break
        return self._result({"matches": matches},
                            self._evidence(scope=path, inventory_sha256=inventory_digest,
                                           files_read=read_files, bytes_read=read_bytes,
                                           excluded_entries=excluded, unsupported_entries=unsupported,
                                           search_mode="literal", case_sensitive=arguments["case_sensitive"]),
                            truncated)
