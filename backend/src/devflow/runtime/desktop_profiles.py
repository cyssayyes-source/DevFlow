"""Durable nonsecret model choices for the trusted desktop composition."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import sqlite3
from typing import Any, Literal, cast

from contracts.validation import loads, validate
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import request_digest
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.desktop_profile_preset import (
    AGENT_POLICY_ID, COMPACTION_POLICY_ID, LOGICAL_POLICY_ID,
    build_desktop_agent_profile, build_desktop_read_profile,
)
from devflow.runtime.health import HealthGate
from devflow.runtime.native_catalog import InstalledNativeCatalog
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog
from devflow.runtime.observation_bindings import ObservationBinding
from devflow.runtime.patches import NativePatchBinding
from devflow.runtime.processes import NativeProcessBinding
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes


_MAX_VERSION = 9_007_199_254_740_991
_MAX_CURRENT = 64
_PROFILES = {"openai": "openai.responses.v1", "deepseek": "deepseek.chat-completions.v1"}
_Reader = SqliteUnitOfWork | sqlite3.Connection


def _id(value: str) -> None:
    validate("common.schema.json", value, "Id", version=2)


def _version(value: int) -> None:
    if type(value) is not int or not 1 <= value <= _MAX_VERSION:
        raise ValueError("A positive exact configuration version is required")


def _timestamp(value: str) -> None:
    validate("common.schema.json", value, "Timestamp", version=2)


@dataclass(frozen=True, slots=True)
class DesktopProfileProposal:
    config_id: str
    expected_version: int | None
    provider_id: Literal["openai", "deepseek"]
    endpoint: str
    credential_ref: str
    model_id: str
    thinking: bool
    streaming: bool

    def __post_init__(self) -> None:
        _id(self.config_id)
        _id(self.credential_ref)
        if self.expected_version is not None:
            _version(self.expected_version)
            if self.expected_version == _MAX_VERSION:
                raise ValueError("Configuration version is exhausted")
        if type(self.thinking) is not bool or type(self.streaming) is not bool:
            raise ValueError("Model modes must be exact booleans")
        if type(self.provider_id) is not str or self.provider_id not in _PROFILES or (self.provider_id == "openai" and self.thinking):
            raise ValueError("Unsupported explicit desktop model profile")
        binding = self.binding()
        validate("api.schema.json", {"provider_id": binding.provider_id, "model_id": self.model_id,
            "api_profile": binding.api_profile, "configuration_ref": binding.config_id}, "ModelConfig", version=2)
        object.__setattr__(self, "endpoint", binding.endpoint)

    def binding(self) -> ProviderBinding:
        return ProviderBinding(self.config_id, (self.expected_version or 0) + 1,
            self.provider_id, _PROFILES[self.provider_id], self.endpoint, self.credential_ref)


@dataclass(frozen=True, slots=True)
class DesktopProfileRecord:
    proposal: DesktopProfileProposal
    profile: FrozenRunProfile
    created_at: str
    status: Literal["current", "historical", "revoked"]
    revoked_at: str | None


@dataclass(frozen=True, slots=True)
class ProfileMutationReceipt:
    action: Literal["register", "revoke"]
    idempotency_key: str
    config_id: str
    config_version: int
    profile_sha256: str
    completed_at: str


class DesktopProfileRegistry:
    """Registration is neither activation nor a Run/credential grant.

    All dependencies are supplied by the original local composition. The fixed
    catalog must already be installed; this service never enables its tools.
    """

    def __init__(self, database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                 catalog: InstalledNativeCatalog | InstalledAgentCatalog, metadata: SqliteToolMetadata, *,
                 logical: bool = False, compaction: bool = False,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        if (database.path.parent != lease.directory or metadata._database is not database
                or type(catalog) not in (InstalledNativeCatalog, InstalledAgentCatalog)
                or not callable(clock) or type(logical) is not bool or type(compaction) is not bool
                or compaction and (not logical or type(catalog) is not InstalledAgentCatalog)
                or isinstance(catalog, InstalledAgentCatalog) and not logical):
            raise ValueError("The original data domain and installed catalog are required")
        self.database, self.health, self.lease = database, health, lease
        self.catalog, self.metadata, self.clock = catalog, metadata, clock
        self.configurations = SqliteProviderConfigurations(database)
        self._logical = logical
        self._compaction = compaction

    @property
    def logical(self) -> bool:
        return self._logical

    @property
    def compaction(self) -> bool:
        return self._compaction

    @property
    def uses_agent_catalog(self) -> bool:
        """Whether the registry owns the published agent-capable catalog."""
        return type(self.catalog) is InstalledAgentCatalog

    @contextmanager
    def _source(self) -> Iterator[None]:
        try:
            self.lease.require_held()
            yield
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
            if self.health.snapshot().status != "storage_fault":
                self.health.storage_fault("DESKTOP_PROFILE_STORAGE_FAILED")
            raise

    @contextmanager
    def source(self) -> Iterator[None]:
        """Guard a profile API operation with the original storage domain."""
        with self._source():
            yield

    def _ready(self) -> None:
        self.lease.require_held()
        state = self.health.snapshot()
        if state.status != "healthy" or state.maintenance_reasons:
            raise AdmissionDenied("BACKEND_NOT_READY")

    def _now(self) -> str:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A trusted timezone-aware clock is required")
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def _catalog(self) -> None:
        try:
            registry = ToolRegistry(self.metadata.read_artifact, self.metadata.availability)
            expected = self.catalog.tools
            if tuple(registry.catalog_tools(self.catalog.snapshot)) != tuple(expected.values()):
                raise StorageError("DESKTOP_PROFILE_CATALOG_MISMATCH")
            bindings = [(loads(binding.tool), binding.handler_key, binding.implementation_digest)
                        for binding in self.catalog.bindings]
            if isinstance(self.catalog, InstalledAgentCatalog):
                additional: tuple[NativePatchBinding | NativeProcessBinding | ObservationBinding, ...] = (
                    self.catalog.patch_binding, self.catalog.process_binding,
                    *self.catalog.text_bindings, *self.catalog.observation_bindings, *self.catalog.index_bindings,
                    *self.catalog.skill_bindings)
                bindings.extend((loads(binding.tool), binding.handler_key, binding.implementation_digest)
                    for binding in additional)
            for tool, handler_key, implementation_digest in bindings:
                if tool not in expected.values():
                    raise StorageError("DESKTOP_PROFILE_CATALOG_MISMATCH")
                definition = registry.inspect_definition(tool)
                if (canonical_bytes(definition) != canonical_bytes(self.metadata.definition(tool))
                        or definition["origin"] != {"kind": "native", "handler_key": handler_key,
                            "implementation_digest": implementation_digest}):
                    raise StorageError("DESKTOP_PROFILE_CATALOG_MISMATCH")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            raise StorageError("DESKTOP_PROFILE_CATALOG_CORRUPT") from error

    def _profile(self, proposal: DesktopProfileProposal, *, policy_id: str | None = None) -> FrozenRunProfile:
        if isinstance(self.catalog, InstalledAgentCatalog):
            return build_desktop_agent_profile(proposal.binding(), model_id=proposal.model_id,
                thinking=proposal.thinking, streaming=proposal.streaming, catalog=self.catalog,
                compaction=self.compaction)
        return build_desktop_read_profile(proposal.binding(), model_id=proposal.model_id,
            thinking=proposal.thinking, streaming=proposal.streaming, catalog=self.catalog,
            **({"policy_id": policy_id} if policy_id is not None else
               {"policy_id": LOGICAL_POLICY_ID} if self.logical else {}))

    @staticmethod
    def _head(reader: _Reader, config_id: str) -> sqlite3.Row | None:
        row = reader.execute("SELECT config_version,revoked_at FROM provider_configuration_heads "
                             "WHERE config_id=?", (config_id,)).fetchone()
        if row is not None:
            try:
                _version(row["config_version"])
                if row["revoked_at"] is not None:
                    _timestamp(row["revoked_at"])
            except (ValueError, TypeError, KeyError) as error:
                raise StorageError("DESKTOP_PROFILE_HEAD_CORRUPT") from error
        return cast(sqlite3.Row | None, row)

    @staticmethod
    def _unused(reader: _Reader, config_id: str) -> None:
        if reader.execute("SELECT 1 FROM run_configurations c JOIN runs r ON r.id=c.run_id "
                "WHERE c.provider_config_id=? AND r.status NOT IN ('succeeded','failed','cancelled') LIMIT 1",
                (config_id,)).fetchone() is not None:
            raise AdmissionDenied("DESKTOP_PROFILE_IN_USE")

    def _current_heads(self, reader: _Reader) -> Iterator[tuple[str, int]]:
        # Validate before filtering: malformed revocations cannot hide from
        # either snapshot selection or the registration capacity check.
        for row in reader.execute("SELECT DISTINCT config_id FROM desktop_profile_versions ORDER BY config_id"):
            head = self._head(reader, row["config_id"])
            if head is None:
                raise StorageError("DESKTOP_PROFILE_HEAD_CORRUPT")
            if head["revoked_at"] is None:
                yield row["config_id"], head["config_version"]

    def _record(self, reader: _Reader, config_id: str, version: int) -> DesktopProfileRecord | None:
        row = reader.execute("SELECT * FROM desktop_profile_versions WHERE config_id=? AND config_version=?",
                             (config_id, version)).fetchone()
        if row is None:
            return None
        try:
            proposal = DesktopProfileProposal(**loads(row["proposal"]))
            binding = proposal.binding()
            profile = FrozenRunProfile(row["profile_document"].encode("utf-8"))
            document = profile.document()
            stored = reader.execute("SELECT * FROM provider_configurations WHERE config_id=? AND config_version=?",
                                    (config_id, version)).fetchone()
            head = self._head(reader, config_id)
            if (binding.config_id != config_id or binding.config_version != version
                    or canonical_bytes(asdict(proposal)).decode("utf-8") != row["proposal"]
                    or profile.sha256 != row["profile_hash"] or stored is None or head is None
                    or head["config_version"] < version
                    or any(stored[key] != value for key, value in asdict(binding).items())
                    or stored["trusted_local_development"] != 0
                    or canonical_bytes(document["provider_binding"]) != canonical_bytes(asdict(binding))
                    or document["model_binding"]["profile"]["model_id"] != proposal.model_id
                    or document["model_binding"]["thinking"] is not proposal.thinking
                    or document["streaming"] is not proposal.streaming
                    or document["profile_version"] != version):
                raise ValueError("Inconsistent persisted desktop profile")
            _timestamp(row["created_at"])
            current = head["config_version"] == version
            revoked = head["revoked_at"] if current else None
            status: Literal["current", "historical", "revoked"] = (
                "revoked" if revoked is not None else "current" if current else "historical")
            return DesktopProfileRecord(proposal, profile, row["created_at"], status, revoked)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, AdmissionDenied) as error:
            raise StorageError("DESKTOP_PROFILE_RECORD_CORRUPT") from error

    def _receipt(self, reader: _Reader, action: Literal["register", "revoke"], key: str,
                 request: dict[str, Any]) -> ProfileMutationReceipt | None:
        row = reader.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?",
                             ("desktop_profile:" + action, key)).fetchone()
        if row is None:
            return None
        try:
            validate("common.schema.json", row["request_hash"], "Hash", version=2)
        except (ValueError, TypeError) as error:
            raise StorageError("DESKTOP_PROFILE_RECEIPT_CORRUPT") from error
        if row["request_hash"] != request_digest(request):
            raise IdempotencyConflict("Desktop profile key is bound to the original proposal")
        try:
            result = ProfileMutationReceipt(**loads(row["response_body"]))
            _timestamp(result.completed_at)
            _version(result.config_version)
            record = self._record(reader, result.config_id, result.config_version)
            if (result.action != action or result.idempotency_key != key
                    or result.config_id != request["config_id"] or record is None
                    or result.profile_sha256 != record.profile.sha256
                    or row["created_at"] != result.completed_at
                    or row["response_status"] != (201 if action == "register" else 200)
                    or canonical_bytes(asdict(result)).decode("utf-8") != row["response_body"]):
                raise ValueError("Inconsistent desktop profile receipt")
            if action == "register":
                if asdict(record.proposal) != request or result.completed_at != record.created_at:
                    raise ValueError("Registration receipt differs from the original proposal")
            elif (result.config_version != request["expected_version"] or reader.execute(
                    "SELECT 1 FROM provider_configuration_audit WHERE config_id=? AND config_version=? "
                    "AND action='revoked' AND occurred_at=?", (result.config_id, result.config_version,
                                                              result.completed_at)).fetchone() is None):
                raise ValueError("Revocation receipt has no original audit")
            return result
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            raise StorageError("DESKTOP_PROFILE_RECEIPT_CORRUPT") from error

    def register(self, proposal: DesktopProfileProposal, *, idempotency_key: str) -> ProfileMutationReceipt:
        if type(proposal) is not DesktopProfileProposal:
            raise TypeError("An exact desktop proposal is required")
        _id(idempotency_key)
        request = asdict(proposal)
        with self._source(), self.health.lifecycle.operation():
            with self.database.snapshot() as reader:
                prior = self._receipt(reader, "register", idempotency_key, request)
                if prior is not None:
                    return prior
            self._ready()
            self._catalog()
            binding = proposal.binding()
            profile = self._profile(proposal)
            with self.database.transaction() as tx:
                prior = self._receipt(tx, "register", idempotency_key, request)
                if prior is not None:
                    return prior
                self._ready()
                head = self._head(tx, proposal.config_id)
                if head is not None:
                    if self._record(tx, proposal.config_id, head["config_version"]) is None:
                        raise AdmissionDenied("DESKTOP_PROFILE_NOT_MANAGED")
                    if head["revoked_at"] is not None:
                        raise AdmissionDenied("DESKTOP_PROFILE_REVOKED")
                    self._unused(tx, proposal.config_id)
                if (None if head is None else head["config_version"]) != proposal.expected_version:
                    raise AdmissionDenied("DESKTOP_PROFILE_VERSION_CONFLICT")
                if head is None and sum(1 for _ in self._current_heads(tx)) >= _MAX_CURRENT:
                    raise AdmissionDenied("DESKTOP_PROFILE_LIMIT")
                now = self._now()
                self.configurations.register_in(tx, binding, expected_version=proposal.expected_version)
                tx.execute("INSERT INTO desktop_profile_versions "
                    "(config_id,config_version,proposal,profile_document,profile_hash,created_at) VALUES(?,?,?,?,?,?)",
                    (binding.config_id, binding.config_version, canonical_bytes(request).decode("utf-8"),
                     profile.content.decode("utf-8"), profile.sha256, now))
                result = ProfileMutationReceipt("register", idempotency_key, binding.config_id,
                                                binding.config_version, profile.sha256, now)
                tx.store_receipt("desktop_profile:register", idempotency_key, request, 201, asdict(result), now)
                self._ready()
                tx.commit()
                return result

    def revoke(self, config_id: str, *, expected_version: int, idempotency_key: str) -> ProfileMutationReceipt:
        _id(config_id)
        _id(idempotency_key)
        _version(expected_version)
        request = {"config_id": config_id, "expected_version": expected_version}
        with self._source(), self.health.lifecycle.operation(), self.database.transaction() as tx:
            prior = self._receipt(tx, "revoke", idempotency_key, request)
            if prior is not None:
                return prior
            self._ready()
            head = self._head(tx, config_id)
            if head is None or head["config_version"] != expected_version:
                raise AdmissionDenied("DESKTOP_PROFILE_VERSION_CONFLICT")
            record = self._record(tx, config_id, expected_version)
            if record is None:
                raise AdmissionDenied("DESKTOP_PROFILE_NOT_MANAGED")
            if head["revoked_at"] is not None:
                raise AdmissionDenied("DESKTOP_PROFILE_REVOKED")
            self._unused(tx, config_id)
            self.configurations.revoke_in(tx, config_id, expected_version=expected_version)
            revoked = self._head(tx, config_id)
            if revoked is None or revoked["revoked_at"] is None:
                raise StorageError("DESKTOP_PROFILE_REVOCATION_MISSING")
            now = revoked["revoked_at"]
            result = ProfileMutationReceipt("revoke", idempotency_key, config_id, expected_version,
                                            record.profile.sha256, now)
            tx.store_receipt("desktop_profile:revoke", idempotency_key, request, 200, asdict(result), now)
            self._ready()
            tx.commit()
            return result

    def resolve_register(self, proposal: DesktopProfileProposal, *, idempotency_key: str) -> ProfileMutationReceipt | None:
        if type(proposal) is not DesktopProfileProposal:
            raise TypeError("An exact desktop proposal is required")
        _id(idempotency_key)
        with self._source(), self.database.snapshot() as reader:
            return self._receipt(reader, "register", idempotency_key, asdict(proposal))

    def resolve_revoke(self, config_id: str, *, expected_version: int,
                       idempotency_key: str) -> ProfileMutationReceipt | None:
        _id(config_id)
        _id(idempotency_key)
        _version(expected_version)
        with self._source(), self.database.snapshot() as reader:
            return self._receipt(reader, "revoke", idempotency_key,
                                 {"config_id": config_id, "expected_version": expected_version})

    def get(self, config_id: str, *, version: int | None = None) -> DesktopProfileRecord | None:
        _id(config_id)
        if version is not None:
            _version(version)
        with self._source(), self.database.snapshot() as reader:
            head = self._head(reader, config_id)
            selected = version if version is not None else None if head is None else head["config_version"]
            record = None if selected is None else self._record(reader, config_id, selected)
            if version is None and record is None and reader.execute(
                    "SELECT 1 FROM desktop_profile_versions WHERE config_id=? LIMIT 1", (config_id,)).fetchone():
                raise StorageError("DESKTOP_PROFILE_HEAD_CORRUPT")
            return record

    @staticmethod
    def _limit(limit: int) -> None:
        if type(limit) is not int or not 1 <= limit <= _MAX_CURRENT:
            raise ValueError("Profile page limit must be in [1, 64]")

    def list_current(self, *, after: str = "", limit: int = 50) -> tuple[DesktopProfileRecord, ...]:
        """Include revoked heads. Keyset pages are observations, not one snapshot."""
        self._limit(limit)
        if type(after) is not str:
            raise ValueError("A configuration ID or empty initial position is required")
        if after:
            _id(after)
        with self._source(), self.database.snapshot() as reader:
            rows = reader.execute("SELECT DISTINCT config_id FROM desktop_profile_versions "
                                  "WHERE config_id>? ORDER BY config_id LIMIT ?", (after, limit)).fetchall()
            result = []
            for row in rows:
                head = self._head(reader, row["config_id"])
                record = None if head is None else self._record(reader, row["config_id"], head["config_version"])
                if record is None:
                    raise StorageError("DESKTOP_PROFILE_HEAD_CORRUPT")
                result.append(record)
            return tuple(result)

    def history(self, config_id: str, *, after_version: int = 0, limit: int = 50) -> tuple[DesktopProfileRecord, ...]:
        _id(config_id)
        self._limit(limit)
        if type(after_version) is not int or not 0 <= after_version <= _MAX_VERSION:
            raise ValueError("Invalid history position")
        with self._source(), self.database.snapshot() as reader:
            rows = reader.execute("SELECT config_version FROM desktop_profile_versions WHERE config_id=? "
                    "AND config_version>? ORDER BY config_version LIMIT ?", (config_id, after_version, limit)).fetchall()
            result = []
            for row in rows:
                record = self._record(reader, config_id, row["config_version"])
                if record is None:
                    raise StorageError("DESKTOP_PROFILE_RECORD_CORRUPT")
                result.append(record)
            return tuple(result)

    def snapshot(self) -> TrustedRunProfiles:
        """Load current exact presets; no activation, credential lookup or grant."""
        with self._source():
            self._ready()
            self._catalog()
            with self.database.snapshot() as reader:
                profiles: list[FrozenRunProfile] = []
                for index, (config_id, version) in enumerate(self._current_heads(reader)):
                    if index >= _MAX_CURRENT:
                        raise StorageError("DESKTOP_PROFILE_LIMIT_CORRUPT")
                    record = self._record(reader, config_id, version)
                    if record is None:
                        raise StorageError("DESKTOP_PROFILE_HEAD_CORRUPT")
                    value = record.profile.document()
                    # Validate every current source before selecting this
                    # composition's mode; another mode is not an upgrade.
                    selected_version = 3 if self.compaction else 2 if self.logical else 1
                    if value["version"] != selected_version:
                        continue
                    if self.logical:
                        selected_policy = (COMPACTION_POLICY_ID if self.compaction else
                            AGENT_POLICY_ID if isinstance(self.catalog, InstalledAgentCatalog) else LOGICAL_POLICY_ID)
                        actual_policy = value["model_binding"]["profile"]["capability_version"]
                        if actual_policy not in (AGENT_POLICY_ID, COMPACTION_POLICY_ID, LOGICAL_POLICY_ID):
                            raise AdmissionDenied("DESKTOP_PROFILE_PRESET_CHANGED")
                        if actual_policy != selected_policy:
                            continue
                    proposal = record.proposal
                    record.profile.require_current_instructions()
                    policy_id = (LOGICAL_POLICY_ID if self.logical else value["loop_policy"]["value"]["policy_id"])
                    expected = self._profile(proposal, policy_id=policy_id)
                    if record.profile != expected:
                        raise AdmissionDenied("DESKTOP_PROFILE_PRESET_CHANGED")
                    profiles.append(record.profile)
                self._ready()
                return TrustedRunProfiles(tuple(profiles))
