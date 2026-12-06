"""Bounded raw-byte input manifests; no Git filtering or execution authority."""

from dataclasses import asdict, dataclass
import os
import re
import stat
import threading
from typing import Any, Literal

from devflow.infrastructure.workspace.windows import WindowsWorkspace, validate_relative_path
from devflow.runtime.ports.validation_facts import (
    CANONICAL_VERSION, SELECTION_VERSION, InputManifest, ManifestEntry,
    ManifestSelection, ValidationFactsError, ValidationLimits,
)
from devflow.runtime.ports.workspace import FileIdentity, WorkspaceError
from .native_types import Checkpoint, FileAccessGuard
from .validation_documents import canonical_document, read_document


@dataclass(frozen=True, slots=True)
class _Stat:
    kind: Literal["file", "directory", "unsupported"]
    volume: int
    file_id: int
    size: int
    modified_ns: int
    changed_ns: int


def _stat(value: os.stat_result) -> _Stat:
    kind: Literal["file", "directory", "unsupported"] = "unsupported"
    if not (getattr(value, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(value.st_mode)):
        if stat.S_ISDIR(value.st_mode):
            kind = "directory"
        elif stat.S_ISREG(value.st_mode) and value.st_nlink == 1:
            kind = "file"
    return _Stat(kind, value.st_dev, value.st_ino, value.st_size,
                 value.st_mtime_ns, value.st_ctime_ns)


def _within(path: str, directory: str) -> bool:
    return directory == "." or path == directory or path.startswith(directory + "/")


def validate_manifest_selection(selection: ManifestSelection, limits: ValidationLimits) -> None:
    if (not isinstance(selection, ManifestSelection) or selection.version != SELECTION_VERSION
            or type(selection.scope_id) is not str or not 1 <= len(selection.scope_id) <= 256
            or any(ord(character) < 32 for character in selection.scope_id)):
        raise ValidationFactsError("INVALID_MANIFEST_SELECTION")
    for values, directory in ((selection.roots, True), (selection.required_files, False),
                              (selection.excluded_roots, False)):
        if type(values) is not tuple or len(values) > limits.max_entries:
            raise ValidationFactsError("INVALID_MANIFEST_SELECTION")
        for value in values:
            validate_relative_path(value, directory=directory)
        if len({value.casefold() for value in values}) != len(values):
            raise ValidationFactsError("MANIFEST_PATH_ALIAS")
        if tuple(sorted(values)) != values:
            raise ValidationFactsError("MANIFEST_SELECTION_NOT_SORTED")
    if not selection.roots and not selection.required_files:
        raise ValidationFactsError("EMPTY_MANIFEST_SELECTION")
    for paths in (selection.roots, selection.excluded_roots):
        for index, parent in enumerate(paths):
            if any(_within(child.casefold(), parent.casefold()) or _within(parent.casefold(), child.casefold())
                   for child in paths[index + 1:]):
                raise ValidationFactsError("OVERLAPPING_MANIFEST_SELECTION")
    for path in selection.required_files:
        if any(_within(path.casefold(), excluded.casefold()) for excluded in selection.excluded_roots):
            raise ValidationFactsError("REQUIRED_INPUT_EXCLUDED")
    for excluded in selection.excluded_roots:
        if not any(_within(excluded.casefold(), root.casefold()) for root in selection.roots):
            raise ValidationFactsError("EXCLUSION_OUTSIDE_SELECTION")
        if any(_within(root.casefold(), excluded.casefold()) for root in selection.roots):
            raise ValidationFactsError("INPUT_ROOT_EXCLUDED")


class ManifestCollector:
    """Two bounded samples preserve detected changes even if bytes later return.

    Complete means all selected paths were sampled, not an atomic filesystem
    snapshot. External writes between samples can remain undetected. Reuse this
    collector across a validation window to preserve its sticky uncertainty.
    """

    def __init__(self, workspace: WindowsWorkspace, *, selection: ManifestSelection,
                 access_guard: FileAccessGuard, checkpoint: Checkpoint,
                 limits: ValidationLimits | None = None) -> None:
        self.limits = limits or ValidationLimits()
        validate_manifest_selection(selection, self.limits)
        if not callable(access_guard) or not callable(checkpoint):
            raise TypeError("Trusted file access and cancellation callbacks are required")
        if workspace.max_file_bytes > self.limits.max_file_bytes:
            raise ValidationFactsError("WORKSPACE_READ_BOUND_EXCEEDS_MANIFEST_LIMIT")
        self.workspace = workspace
        self.selection = selection
        self._guard = access_guard
        self._checkpoint = checkpoint
        self._changes: set[str] = set()
        self._reasons: set[str] = set()
        self._read_bytes = 0
        self._blocked: set[str] = set()
        self._lock = threading.Lock()
        self._exhausted = False
        self._previous: tuple[dict[str, _Stat | None], tuple[ManifestEntry, ...]] | None = None

    def _allowed(self, path: str, operation: Literal["list", "read"]) -> bool:
        self._checkpoint()
        if self._guard(path, operation) is True:
            return True
        self._reasons.add("ACCESS_DENIED:" + path)
        return False

    def _excluded(self, path: str) -> bool:
        return any(_within(path.casefold(), root.casefold()) for root in self.selection.excluded_roots)

    def _inventory(self) -> dict[str, _Stat | None]:
        found: dict[str, _Stat | None] = {}
        pending = [(root, 0) for root in reversed(self.selection.roots)]
        scanned = 0
        while pending:
            directory, depth = pending.pop()
            if depth > self.limits.max_depth:
                self._reasons.add("DEPTH_LIMIT:" + directory)
                found[directory] = None
                continue
            if not self._allowed(directory, "list"):
                self._blocked.add(directory)
                found[directory] = None
                continue
            try:
                with self.workspace.directory(directory) as resolved:
                    values: list[tuple[str, _Stat | None]] = []
                    with os.scandir(resolved) as listing:
                        for item in listing:
                            self._checkpoint()
                            scanned += 1
                            if scanned > self.limits.max_entries:
                                self._reasons.add("ENTRY_LIMIT:" + directory)
                                return found
                            relative = item.name if directory == "." else directory + "/" + item.name
                            validate_relative_path(relative)
                            if self._excluded(relative):
                                continue
                            if not self._allowed(relative, "list"):
                                self._blocked.add(relative)
                                values.append((relative, None))
                                continue
                            try:
                                value = _stat(os.stat(resolved / item.name, follow_symlinks=False))
                            except OSError:
                                self._reasons.add("STAT_UNAVAILABLE:" + relative)
                                self._blocked.add(relative)
                                value = None
                            values.append((relative, value))
                    for relative, value in sorted(values):
                        found[relative] = value
                        if value is not None and value.kind == "directory":
                            pending.append((relative, depth + 1))
            except (OSError, WorkspaceError) as exc:
                self._reasons.add(getattr(exc, "code", "DIRECTORY_UNAVAILABLE") + ":" + directory)
                self._blocked.add(directory)
                found[directory] = None
        return found

    def _unknown(self, path: str) -> ManifestEntry:
        return ManifestEntry(path, "unknown", None, None, None, None)

    def _observe(self, path: str, inventory: _Stat | None) -> ManifestEntry:
        if any(_within(path, blocked) for blocked in self._blocked):
            return self._unknown(path)
        if not self._allowed(path, "read"):
            return self._unknown(path)
        if inventory is not None and inventory.kind != "file":
            self._reasons.add("UNSUPPORTED_INPUT:" + path)
            return self._unknown(path)
        if inventory is not None and inventory.size > self.limits.max_file_bytes:
            self._reasons.add("FILE_BYTE_LIMIT:" + path)
            return self._unknown(path)
        if self.limits.max_total_bytes - self._read_bytes < self.workspace.max_file_bytes:
            self._reasons.add("TOTAL_BYTE_LIMIT:" + path)
            return self._unknown(path)
        try:
            parts = validate_relative_path(path)
            with self.workspace.directory("/".join(parts[:-1]) or ".") as parent:
                try:
                    before = _stat(os.stat(parent / parts[-1], follow_symlinks=False))
                except FileNotFoundError:
                    before = None
                if before is not None and (before.kind != "file" or before.size > self.limits.max_file_bytes
                                          or before.size > self.limits.max_total_bytes - self._read_bytes):
                    self._reasons.add("INPUT_READ_UNAVAILABLE:" + path)
                    return self._unknown(path)
                observation = self.workspace.inspect_file(path)
                self._read_bytes += len(observation.content or b"")
                try:
                    after = _stat(os.stat(parent / parts[-1], follow_symlinks=False))
                except FileNotFoundError:
                    after = None
            if before != after or inventory != before:
                self._changes.add(path)
                self._reasons.add("CHANGED_DURING_CAPTURE")
            if self._read_bytes > self.limits.max_total_bytes:
                self._reasons.add("TOTAL_BYTE_LIMIT:" + path)
                return self._unknown(path)
            snapshot = observation.snapshot
            if snapshot.root_identity != self.workspace.root_identity:
                self._reasons.add("WORKSPACE_IDENTITY_CHANGED")
                return self._unknown(path)
            return ManifestEntry(path, "present" if snapshot.exists else "absent", snapshot.sha256,
                                 snapshot.size if snapshot.exists else 0, snapshot.identity,
                                 after.modified_ns if after is not None else None)
        except (OSError, WorkspaceError) as exc:
            self._reasons.add(getattr(exc, "code", "INPUT_UNAVAILABLE") + ":" + path)
            return self._unknown(path)

    def _sample(self, extra_paths: tuple[str, ...] = ()) -> tuple[dict[str, _Stat | None], tuple[ManifestEntry, ...]]:
        self._blocked = set()
        inventory = self._inventory()
        paths = {path for path, value in inventory.items() if value is None or value.kind != "directory"}
        paths.update(self.selection.required_files)
        paths.update(extra_paths)
        if len(paths) > self.limits.max_entries:
            self._reasons.add("ENTRY_LIMIT:required_files")
            paths = set(sorted(paths)[:self.limits.max_entries])
        for path in sorted(paths - inventory.keys()):
            if not self._allowed(path, "list"):
                self._blocked.add(path)
                inventory[path] = None
                continue
            try:
                parts = validate_relative_path(path)
                with self.workspace.directory("/".join(parts[:-1]) or ".") as parent:
                    inventory[path] = _stat(os.stat(parent / parts[-1], follow_symlinks=False))
            except FileNotFoundError:
                inventory[path] = None
            except (OSError, WorkspaceError) as exc:
                self._reasons.add(getattr(exc, "code", "STAT_UNAVAILABLE") + ":" + path)
                self._blocked.add(path)
                inventory[path] = None
        entries = tuple(self._observe(path, inventory.get(path)) for path in sorted(paths))
        return inventory, entries

    def capture(self) -> InputManifest:
        with self._lock:
            if self._exhausted:
                raise ValidationFactsError("MANIFEST_STICKY_FACT_LIMIT")
            return self._capture()

    def _capture(self) -> InputManifest:
        self._read_bytes = 0
        before_inventory, before = self._sample()
        if self._previous is not None:
            previous_inventory, previous_entries = self._previous
            for path in previous_inventory.keys() | before_inventory.keys():
                if previous_inventory.get(path) != before_inventory.get(path):
                    self._changes.add(path)
            previous = {entry.path: entry for entry in previous_entries}
            current = {entry.path: entry for entry in before}
            for path in previous.keys() | current.keys():
                if previous.get(path) != current.get(path):
                    self._changes.add(path)
        after_inventory, after = self._sample(tuple(entry.path for entry in before))
        self._previous = after_inventory, after
        for path in before_inventory.keys() | after_inventory.keys():
            if before_inventory.get(path) != after_inventory.get(path):
                self._changes.add(path)
        first = {entry.path: entry for entry in before}
        final = {entry.path: entry for entry in after}
        for path in first.keys() | final.keys():
            if first.get(path) != final.get(path):
                self._changes.add(path)
        if self._changes:
            self._reasons.add("CHANGED_DURING_CAPTURE")
        if len(self._changes) > 4 * self.limits.max_entries + 8 or len(self._reasons) > 4 * self.limits.max_entries + 8:
            self._exhausted = True
            raise ValidationFactsError("MANIFEST_STICKY_FACT_LIMIT")
        coverage: Literal["complete", "incomplete"] = "incomplete" if self._reasons else "complete"
        reasons, changes = tuple(sorted(self._reasons)), tuple(sorted(self._changes))
        root = self.workspace.root_identity
        selected = asdict(self.selection)
        # Canonical JSON supports lists, not tuples from immutable DTOs.
        selected = {**selected, "roots": list(self.selection.roots),
                    "required_files": list(self.selection.required_files),
                    "excluded_roots": list(self.selection.excluded_roots)}
        fingerprint_value = {"canonical_version": CANONICAL_VERSION, "selection": selected,
                             "root_identity": asdict(root), "entries": [
                                 {"path": entry.path, "state": entry.state, "sha256": entry.sha256,
                                  "size_bytes": entry.size_bytes} for entry in after]}
        fingerprint = canonical_document(fingerprint_value, maximum=self.limits.max_document_bytes)
        value = {**fingerprint_value, "entries": [asdict(entry) for entry in after],
                 "initial_entries": [asdict(entry) for entry in before],
                 "coverage": coverage, "uncertainty_reasons": list(reasons),
                 "observed_changes": list(changes), "input_fingerprint_sha256": fingerprint.sha256,
                 "atomic_snapshot": False, "unobserved_transient_changes_possible": True}
        document = canonical_document(value, maximum=self.limits.max_document_bytes)
        result = InputManifest(self.selection, root, after, coverage, reasons, changes, document, fingerprint)
        validate_input_manifest(result, limits=self.limits)
        return result


def _validate_entries(entries: tuple[ManifestEntry, ...], selection: ManifestSelection,
                      bounds: ValidationLimits) -> None:
    if (type(entries) is not tuple or len(entries) > bounds.max_entries
            or tuple(sorted(entry.path for entry in entries)) != tuple(entry.path for entry in entries)
            or len({entry.path.casefold() for entry in entries}) != len(entries)):
        raise ValidationFactsError("INVALID_MANIFEST_ENTRIES")
    for entry in entries:
        validate_relative_path(entry.path, directory=entry.state == "unknown")
        if not (entry.path in selection.required_files
                or any(_within(entry.path, root) for root in selection.roots)):
            raise ValidationFactsError("MANIFEST_ENTRY_OUTSIDE_SELECTION")
        if any(_within(entry.path.casefold(), excluded.casefold()) for excluded in selection.excluded_roots):
            raise ValidationFactsError("MANIFEST_ENTRY_EXCLUDED")
        if entry.state == "present":
            if (type(entry.sha256) is not str or re.fullmatch("[0-9a-f]{64}", entry.sha256) is None
                    or type(entry.size_bytes) is not int or not 0 <= entry.size_bytes <= bounds.max_file_bytes
                    or entry.identity is None or type(entry.modified_ns) is not int):
                raise ValidationFactsError("INVALID_MANIFEST_ENTRY")
            if any(type(value) is not int or value < 0 for value in (entry.identity.volume, entry.identity.file_id)):
                raise ValidationFactsError("INVALID_MANIFEST_ENTRY")
        elif entry.state == "absent":
            if (entry.sha256 is not None or type(entry.size_bytes) is not int or entry.size_bytes != 0
                    or entry.identity is not None or entry.modified_ns is not None):
                raise ValidationFactsError("INVALID_MANIFEST_ENTRY")
        elif entry.state == "unknown":
            if any(value is not None for value in (entry.sha256, entry.size_bytes, entry.identity, entry.modified_ns)):
                raise ValidationFactsError("INVALID_MANIFEST_ENTRY")
        else:
            raise ValidationFactsError("INVALID_MANIFEST_ENTRY")


def validate_input_manifest(manifest: InputManifest, *, limits: ValidationLimits | None = None) -> None:
    """Recompute canonical DTO bindings; supplied hashes are never trusted."""
    bounds = limits or ValidationLimits()
    validate_manifest_selection(manifest.selection, bounds)
    _validate_entries(manifest.entries, manifest.selection, bounds)
    if any(type(value) is not int or value < 0 for value in (manifest.root_identity.volume, manifest.root_identity.file_id)):
        raise ValidationFactsError("INVALID_MANIFEST_ROOT")
    for values in (manifest.uncertainty_reasons, manifest.observed_changes):
        if (type(values) is not tuple or len(values) > 4 * bounds.max_entries + 8
                or any(type(value) is not str or not value or len(value) > 1280 for value in values)
                or tuple(sorted(set(values))) != values):
            raise ValidationFactsError("INVALID_MANIFEST_UNCERTAINTY")
    if (manifest.coverage not in {"complete", "incomplete"}
            or manifest.coverage == "complete" and (manifest.uncertainty_reasons or manifest.observed_changes
                                                     or any(entry.state == "unknown" for entry in manifest.entries))
            or manifest.observed_changes and "CHANGED_DURING_CAPTURE" not in manifest.uncertainty_reasons
            or manifest.coverage == "incomplete" and not manifest.uncertainty_reasons):
        raise ValidationFactsError("INVALID_MANIFEST_COVERAGE")
    if manifest.coverage == "complete" and not set(manifest.selection.required_files) <= {entry.path for entry in manifest.entries}:
        raise ValidationFactsError("REQUIRED_MANIFEST_ENTRY_MISSING")
    document = read_document(manifest.document, maximum=bounds.max_document_bytes)
    fingerprint = read_document(manifest.input_fingerprint, maximum=bounds.max_document_bytes)
    selected: dict[str, Any] = {"scope_id": manifest.selection.scope_id,
                              "roots": list(manifest.selection.roots),
                              "required_files": list(manifest.selection.required_files),
                              "excluded_roots": list(manifest.selection.excluded_roots),
                              "version": manifest.selection.version}
    expected = {"canonical_version": CANONICAL_VERSION, "selection": selected,
                "root_identity": asdict(manifest.root_identity), "entries": [
                    {"path": entry.path, "state": entry.state, "sha256": entry.sha256,
                     "size_bytes": entry.size_bytes} for entry in manifest.entries]}
    expected_document_keys = {"canonical_version", "selection", "root_identity", "entries", "initial_entries",
                              "coverage", "uncertainty_reasons", "observed_changes", "input_fingerprint_sha256",
                              "atomic_snapshot", "unobserved_transient_changes_possible"}
    if (set(document) != expected_document_keys or fingerprint != expected
            or type(document.get("initial_entries")) is not list
            or len(document["initial_entries"]) > bounds.max_entries
            or document.get("canonical_version") != CANONICAL_VERSION
            or document.get("selection") != selected or document.get("root_identity") != asdict(manifest.root_identity)
            or document.get("entries") != [asdict(entry) for entry in manifest.entries]
            or document.get("coverage") != manifest.coverage
            or document.get("uncertainty_reasons") != list(manifest.uncertainty_reasons)
            or document.get("observed_changes") != list(manifest.observed_changes)
            or document.get("input_fingerprint_sha256") != manifest.input_fingerprint.sha256
            or document.get("atomic_snapshot") is not False
            or document.get("unobserved_transient_changes_possible") is not True):
        raise ValidationFactsError("MANIFEST_DOCUMENT_MISMATCH")
    initial: list[ManifestEntry] = []
    for raw in document["initial_entries"]:
        if type(raw) is not dict or set(raw) != {"path", "state", "sha256", "size_bytes", "identity", "modified_ns"}:
            raise ValidationFactsError("INVALID_INITIAL_MANIFEST_ENTRY")
        file_identity = raw["identity"]
        if file_identity is not None:
            if type(file_identity) is not dict or set(file_identity) != {"volume", "file_id"}:
                raise ValidationFactsError("INVALID_INITIAL_MANIFEST_ENTRY")
            file_identity = FileIdentity(**file_identity)
        if type(raw["path"]) is not str:
            raise ValidationFactsError("INVALID_INITIAL_MANIFEST_ENTRY")
        initial.append(ManifestEntry(raw["path"], raw["state"], raw["sha256"], raw["size_bytes"],
                                     file_identity, raw["modified_ns"]))
    _validate_entries(tuple(initial), manifest.selection, bounds)
    first = {entry.path: entry for entry in initial}
    final = {entry.path: entry for entry in manifest.entries}
    differences = {path for path in first.keys() | final.keys() if first.get(path) != final.get(path)}
    if (not differences <= set(manifest.observed_changes)
            or manifest.coverage == "complete" and any(entry.state == "unknown" for entry in initial)):
        raise ValidationFactsError("INITIAL_MANIFEST_CHANGE_UNRECORDED")
