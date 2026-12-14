"""Explicit, versioned Skill root registration in the business database."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import re
import sqlite3

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.ports.workspace import FileIdentity
from devflow.runtime.ports.storage import StorageError


_SOURCE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_WORKSPACE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_ROOT_IDENTITY = re.compile(r"[0-9]{1,20}:[0-9]{1,20}\Z")


class SkillSourceConflict(StorageError):
    """A source registration changed or already exists at another version."""


@dataclass(frozen=True, slots=True)
class SkillSourceRegistration:
    source_id: str
    scope: str
    workspace_id: str | None
    root_path: str
    root_identity: FileIdentity
    enabled: bool
    config_version: int


class SkillSourceStore:
    """Stores roots only after an explicit trusted management operation."""

    def __init__(self, database: SqliteDatabase) -> None:
        self.database = database

    @staticmethod
    def _validate(source_id: str, scope: str, workspace_id: str | None,
                  root_path: str, root_identity: FileIdentity) -> str:
        if _SOURCE_ID.fullmatch(source_id) is None:
            raise ValueError("Invalid Skill source ID")
        if scope not in {"user", "workspace"}:
            raise ValueError("Invalid Skill source scope")
        if ((scope == "user" and workspace_id is not None)
                or (scope == "workspace" and (workspace_id is None
                    or _WORKSPACE_ID.fullmatch(workspace_id) is None))):
            raise ValueError("Skill source scope does not match its workspace")
        if type(root_identity) is not FileIdentity or root_identity.volume < 0 or root_identity.file_id < 0:
            raise ValueError("A verified root file identity is required")
        if _ROOT_IDENTITY.fullmatch(f"{root_identity.volume}:{root_identity.file_id}") is None:
            raise ValueError("Invalid Skill root identity")
        if not isinstance(root_path, str) or len(root_path) > 32767:
            raise ValueError("Invalid Skill root path")
        windows_path = PureWindowsPath(root_path)
        if not windows_path.is_absolute() or windows_path.drive == "":
            raise ValueError("Skill roots must be absolute Windows paths")
        return str(windows_path)

    @staticmethod
    def _value(row: sqlite3.Row) -> SkillSourceRegistration:
        volume, file_id = (int(part) for part in row["root_identity"].split(":"))
        return SkillSourceRegistration(row["source_id"], row["scope"], row["workspace_id"],
            row["root_path"], FileIdentity(volume, file_id), bool(row["enabled"]), row["config_version"])

    def get(self, source_id: str) -> SkillSourceRegistration | None:
        if _SOURCE_ID.fullmatch(source_id) is None:
            raise ValueError("Invalid Skill source ID")
        row = self.database.read_one("SELECT * FROM skill_sources WHERE source_id=?", (source_id,))
        return None if row is None else self._value(row)

    def enabled_for(self, workspace_id: str) -> tuple[SkillSourceRegistration, ...]:
        return self.for_workspace(workspace_id)

    def user_sources(self, *, include_disabled: bool = False) -> tuple[SkillSourceRegistration, ...]:
        if type(include_disabled) is not bool:
            raise ValueError("include_disabled must be a boolean")
        enabled_clause = "" if include_disabled else "AND enabled=1"
        with self.database.snapshot() as connection:
            rows = connection.execute(
                "SELECT * FROM skill_sources WHERE scope='user' " + enabled_clause + " ORDER BY source_id").fetchall()
        return tuple(self._value(row) for row in rows)

    def for_workspace(self, workspace_id: str, *, include_disabled: bool = False
                      ) -> tuple[SkillSourceRegistration, ...]:
        if _WORKSPACE_ID.fullmatch(workspace_id) is None:
            raise ValueError("Invalid workspace ID")
        if type(include_disabled) is not bool:
            raise ValueError("include_disabled must be a boolean")
        enabled_clause = "" if include_disabled else "AND enabled=1"
        with self.database.snapshot() as connection:
            rows = connection.execute(
                "SELECT * FROM skill_sources WHERE (scope='user' OR workspace_id=?) "
                + enabled_clause + " ORDER BY source_id", (workspace_id,)).fetchall()
        return tuple(self._value(row) for row in rows)

    def register(self, *, source_id: str, scope: str, workspace_id: str | None,
                 root_path: str, root_identity: FileIdentity, created_at: str,
                 expected_version: int | None = None) -> SkillSourceRegistration:
        normalized_path = self._validate(source_id, scope, workspace_id, root_path, root_identity)
        with self.database.transaction() as tx:
            row = tx.execute("SELECT config_version FROM skill_sources WHERE source_id=?", (source_id,)).fetchone()
            if row is None:
                if expected_version is not None:
                    raise SkillSourceConflict("SKILL_SOURCE_VERSION_CONFLICT")
                version = 1
                tx.execute("INSERT INTO skill_sources VALUES (?,?,?,?,?,1,?,?,?)",
                    (source_id, scope, workspace_id, normalized_path,
                     f"{root_identity.volume}:{root_identity.file_id}", version, created_at, created_at))
            else:
                if type(expected_version) is not int or row["config_version"] != expected_version:
                    raise SkillSourceConflict("SKILL_SOURCE_VERSION_CONFLICT")
                version = expected_version + 1
                updated = tx.execute(
                    "UPDATE skill_sources SET scope=?,workspace_id=?,root_path=?,root_identity=?,enabled=1,"
                    "config_version=?,updated_at=? WHERE source_id=? AND config_version=?",
                    (scope, workspace_id, normalized_path, f"{root_identity.volume}:{root_identity.file_id}",
                     version, created_at, source_id, expected_version))
                if updated.rowcount != 1:
                    raise SkillSourceConflict("SKILL_SOURCE_VERSION_CONFLICT")
            row = tx.execute("SELECT * FROM skill_sources WHERE source_id=?", (source_id,)).fetchone()
            tx.commit()
        return self._value(row)

    def set_enabled(self, source_id: str, *, enabled: bool, expected_version: int,
                    updated_at: str) -> SkillSourceRegistration:
        if _SOURCE_ID.fullmatch(source_id) is None or type(enabled) is not bool or type(expected_version) is not int:
            raise ValueError("A versioned Skill source update is required")
        with self.database.transaction() as tx:
            result = tx.execute(
                "UPDATE skill_sources SET enabled=?,config_version=config_version+1,updated_at=? "
                "WHERE source_id=? AND config_version=?",
                (int(enabled), updated_at, source_id, expected_version))
            if result.rowcount != 1:
                raise SkillSourceConflict("SKILL_SOURCE_VERSION_CONFLICT")
            row = tx.execute("SELECT * FROM skill_sources WHERE source_id=?", (source_id,)).fetchone()
            tx.commit()
        return self._value(row)
