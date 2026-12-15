"""Opt-in reads for logical Runs; source failures fault the original health gate."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import sqlite3

from contracts import logical_observation_v1, logical_observation_v2
from devflow.api.desktop import DesktopSession
from devflow.api.observation import ObservationApi, ObservationRequest
from devflow.application.common.errors import StorageError
from devflow.application.common.errors import QueryError
from devflow.application.runs.queries import EventPage, RunReadQueries


CAPABILITY = logical_observation_v1.CONTRACT_VERSION
V2_CAPABILITY = logical_observation_v2.CONTRACT_VERSION


class LogicalObservationApi(ObservationApi):
    def __init__(self, session: DesktopSession, queries: RunReadQueries) -> None:
        super().__init__(queries, health=session.health)
        self.session = session

    def _fault(self) -> None:
        if self.session.health.snapshot().status != "storage_fault":
            self.session.health.storage_fault("LOGICAL_OBSERVATION_STORAGE_FAILED")

    @contextmanager
    def _reading(self, version: int = 1) -> Iterator[None]:
        if type(version) is not int or version not in (1, 2):
            raise QueryError("INVALID_REQUEST")
        if (V2_CAPABILITY if version == 2 else CAPABILITY) not in self.session.capabilities:
            raise QueryError("SERVICE_UNAVAILABLE")
        try:
            yield
        except QueryError as error:
            if error.code in {"EVENT_HISTORY_INCONSISTENT", "RUN_PROJECTION_INCONSISTENT"}:
                self._fault()
            raise
        except (sqlite3.DatabaseError, StorageError, ValueError, TypeError, KeyError, IndexError, OverflowError):
            self._fault()
            raise QueryError("SERVICE_UNAVAILABLE") from None

    def response(self, request: ObservationRequest) -> bytes:
        if request.operation != "getRun":
            raise QueryError("NOT_FOUND")
        with self._reading(request.logical_version):
            encode_snapshot = logical_observation_v2.encode_snapshot if request.logical_version == 2 else logical_observation_v1.encode_snapshot
            return encode_snapshot(self.queries.logical_snapshot(request.identifier,
                version=request.logical_version, **request.query))

    def event_page(self, request: ObservationRequest, after_seq: int) -> EventPage:
        if request.operation != "streamRunEvents":
            raise QueryError("NOT_FOUND")
        with self._reading(request.logical_version):
            return self.queries.logical_events(request.identifier, after_seq=after_seq, limit=32)
