"""Desktop process evidence shared by the runtime, API and composition root."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class StartupEvidence:
    health_revision: int
    lease_held: bool
    storage_initialized: bool
    supervisor_initialized: bool
    reconciled: bool


@dataclass(frozen=True, slots=True)
class ActiveRun:
    run_id: str
    status: str
    pause_status: str


@dataclass(frozen=True, slots=True)
class DrainFacts:
    graph_writers_stopped: bool
    model_requests_stopped: bool
    processes_stopped: bool
    reservations_settled: bool
    business_flushed: bool
    checkpoint_flushed: bool
    artifacts_flushed: bool


@dataclass(frozen=True, slots=True)
class ShutdownEvidence:
    request_id: str
    active_runs: tuple[ActiveRun, ...]
    drain: DrainFacts
    evidence_refs: tuple[str, ...]

    @property
    def safe_to_exit(self) -> bool:
        return (
            not self.active_runs
            and bool(self.evidence_refs)
            and all(value is True for value in asdict(self.drain).values())
        )
