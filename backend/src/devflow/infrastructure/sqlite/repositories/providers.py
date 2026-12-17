"""Shared providers queries for Run preflight and dispatch."""

import sqlite3
from typing import cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def provider_configuration(
    tx: sqlite3.Connection | SqliteUnitOfWork, config_id: str, version: int
) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        tx.execute(
            "SELECT p.* FROM provider_configurations p JOIN provider_configuration_heads h "
            "USING(config_id,config_version) WHERE p.config_id=? AND p.config_version=? AND h.revoked_at IS NULL",
            (config_id, version),
        ).fetchone(),
    )
