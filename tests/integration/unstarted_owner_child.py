"""Real owner process for the no-dispatch recovery integration tests."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.runtime.owners import BackendOwner
from devflow.application.runs.graph import GraphIdentity
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.unstarted_recovery import UnstartedRunRecovery


async def main(directory: Path, run_id: str, mode: str) -> None:
    health = HealthGate()
    health.finish_reconcile(0)
    now = datetime.now(timezone.utc)
    if mode == "released_alive":
        now -= timedelta(minutes=2)
    with DataDirectoryLease(directory) as lease, WindowsBackendProcessProbe() as probe:
        database = SqliteDatabase(directory / "business.sqlite3")
        async with open_checkpoint_store(directory / "checkpoints.sqlite3") as saver:
            worker_id = "intermediate_worker" if mode == "takeover" else "original_worker"
            instance_id = "intermediate_backend" if mode == "takeover" else "original_backend"
            owner = None
            if mode != "legacy":
                owner = BackendOwner(database, lease, saver, probe,
                                     worker_id=worker_id, instance_id=instance_id)
                owner.register(now=now)
            scheduler = RunScheduler(database, health, lease, worker_id=worker_id,
                                     owner=owner, clock=lambda: now)
            if mode == "takeover":
                with database.snapshot() as connection:
                    previous = connection.execute(
                        "SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
                        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,),
                    ).fetchone()
                if previous is None:
                    raise ValueError("A committed original Run is required")
                original = GraphIdentity(run_id, previous["graph_thread_id"], previous["execution_epoch"],
                                         previous["graph_version"], previous["state_schema_version"])
                identity = await UnstartedRunRecovery(scheduler).recover(
                    original, expected_run_version=previous["version"], recovery_id="intermediate_recovery")
            else:
                identity = scheduler.schedule(run_id)
            if mode == "reserved":
                scheduler.reserve(identity, segment_id="original_start", operation="start", request={})
            ready = {"identity": asdict(identity), "process": asdict(probe.capture_current()),
                     "released": mode == "released_alive"}
            if mode != "released_alive":
                print(json.dumps(ready), flush=True)
                await asyncio.to_thread(sys.stdin.buffer.read, 1)
                return
    print(json.dumps(ready), flush=True)
    await asyncio.to_thread(sys.stdin.buffer.read, 1)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
