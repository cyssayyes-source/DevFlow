"""Transactional reads and writes for generic model context registration."""

import sqlite3
from typing import cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def catalog_artifact(tx: SqliteUnitOfWork, artifact_id: str) -> sqlite3.Row | None:
    return cast(sqlite3.Row | None, tx.execute("SELECT * FROM catalog_artifacts WHERE id=?", (artifact_id,)).fetchone())


def tool_definition(tx: SqliteUnitOfWork, tool_id: str, version: int, owner_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions d "
            "JOIN tool_availability a USING(tool_id,version,owner_id) "
            "WHERE d.tool_id=? AND d.version=? AND d.owner_id=?",
            (tool_id, version, owner_id),
        ).fetchone(),
    )


def provider_configuration(tx: SqliteUnitOfWork, config_id: str, version: int) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT p.* FROM provider_configurations p JOIN provider_configuration_heads h "
            "USING(config_id,config_version) WHERE p.config_id=? AND p.config_version=? AND h.revoked_at IS NULL",
            (config_id, version),
        ).fetchone(),
    )


def exposure_by_id(tx: SqliteUnitOfWork, exposure_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute("SELECT * FROM context_tool_exposures WHERE exposure_id=?", (exposure_id,)).fetchone(),
    )


def exposure(tx: SqliteUnitOfWork, exposure_id: str, run_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT * FROM context_tool_exposures WHERE exposure_id=? AND run_id=?", (exposure_id, run_id)
        ).fetchone(),
    )


def insert_exposure(
    tx: SqliteUnitOfWork,
    exposure_id: str,
    run_id: str,
    profile: str,
    document: str,
    content_hash: str,
    config_hash: str,
    catalog_refs: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO context_tool_exposures VALUES(?,?,?,?,?,?,?,?)",
        (exposure_id, run_id, profile, document, content_hash, config_hash, catalog_refs, created_at),
    )


def exposure_catalog_refs(tx: SqliteUnitOfWork, exposure_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute("SELECT catalog_refs FROM context_tool_exposures WHERE exposure_id=?", (exposure_id,)).fetchone(),
    )


def assembly_by_id(tx: SqliteUnitOfWork, assembly_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=?", (assembly_id,)).fetchone(),
    )


def assembly(tx: SqliteUnitOfWork, assembly_id: str, run_id: str) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?", (assembly_id, run_id)
        ).fetchone(),
    )


def insert_assembly(
    tx: SqliteUnitOfWork,
    assembly_id: str,
    run_id: str,
    identity: str,
    context: str,
    guard: str,
    manifest: str,
    references: tuple[str, ...],
    input_hash: str,
    manifest_hash: str,
    assembly_hash: str,
    exposure_hash: str,
    dispatch_spec: str,
    dispatch_hash: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO generic_context_assemblies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            assembly_id,
            run_id,
            identity,
            context,
            guard,
            manifest,
            *references,
            input_hash,
            manifest_hash,
            assembly_hash,
            exposure_hash,
            dispatch_spec,
            dispatch_hash,
            created_at,
        ),
    )
