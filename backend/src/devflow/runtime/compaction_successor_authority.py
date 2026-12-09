"""Original adopted successor metadata, separate from live execution authority."""

import sqlite3

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_adoption_records import AdoptedSuccessor, CORRUPT, load_adoption_record
from devflow.runtime.logical_steps import LogicalModelSteps
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.scheduler import RunScheduler


def require_adopted_successor(tx: SqliteUnitOfWork, scheduler: RunScheduler, identity: GraphIdentity,
                              step: sqlite3.Row, *, current_owner: bool = True) -> AdoptedSuccessor:
    """Bind the original adopted link and receipt to the current Run owner.

    The caller must separately verify the actual active checkpoint, current
    source bytes and control admission. Historical metadata alone grants none
    of those permissions, including when this function returns successfully.
    """
    if (identity.graph_version, identity.state_schema_version) != (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION):
        raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
    registered = tx.execute("SELECT binding FROM compaction_successors WHERE id=? AND run_id=?",
        (step["request_id"], identity.run_id)).fetchone()
    if registered is None:
        raise AdmissionDenied("COMPACTION_SUCCESSOR_REQUIRED")
    try:
        request = ModelRoleRequest(**loads(registered["binding"])["request"])
        adopted = load_adoption_record(tx, identity, request)
        if adopted is None:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_NOT_ADOPTED")
        link = adopted.proof.link
        prepared = PreparedModelStep(step["request_id"], step["id"], step["role"],
                                     step["input_artifact_id"], step["input_hash"])
        if (step["run_id"] != identity.run_id or link.preparation.step != prepared
                or link.successor.request != request
                or current_owner and LogicalModelSteps(scheduler).prior(tx, identity, request) != link.preparation):
            raise StorageError(CORRUPT)
        current = tx.execute("SELECT * FROM model_steps WHERE id=? AND run_id=?",
                             (step["id"], identity.run_id)).fetchone()
        if current is None or dict(current) != dict(step):
            raise StorageError(CORRUPT)
        return adopted
    except AdmissionDenied:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error
