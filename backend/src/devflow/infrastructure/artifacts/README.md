# A0 Artifact Storage

Construct `LocalArtifactStore(root, registry, max_bytes=...)` with an existing,
application-owned dedicated directory outside every target workspace. The root,
all its parents, and blob paths must not be symlinks or Windows reparse points.
Bootstrap must establish and verify access permissions before saving sensitive
evidence. This adapter does not implement Windows ACL management or protect from
hostile processes running as the same user. Its path checks detect unsafe paths
and ordinary replacement, not a general filesystem sandbox.

`publish_raw(run_id, bytes)` and
`publish_projection(run_id, bytes, projection_rule_version=..., source_artifact_id=...)`
return frozen `ArtifactRecord` values. Each publication gets its own ID, including
identical bytes and raw/projection pairs. No public DTO exposes a local path.
The caller is trusted runtime code: classifying bytes as a projection is not
redaction or authorization. Only a trusted projection producer may publish display
content, and control-plane credentials must never be published in either class.

The runtime registers the returned metadata and business references in its UoW.
`ArtifactRegistry.get_artifact(id)` must query only committed, trusted metadata.
`devflow.infrastructure.sqlite.artifacts.SqliteArtifactRegistry(database)` is the
durable implementation. Its runtime-only `register(transaction, record,
kind=..., created_at=...)` stages metadata in the supplied business UoW; the caller
commits it with its other facts. A duplicate ID is accepted only for the same
record and kind, and preserves the original creation timestamp. A conflicting
registration poisons the UoW even when its error is caught. Migration 0003 enforces
immutable metadata and same-Run raw sources for projections. File I/O remains
outside the transaction; registration itself does not verify file bytes or
authorize a reader.
Publication itself does not make the object readable. A later failed transaction
can leave an unreferenced blob; garbage collection and backup coordination are
not implemented here. Projection source IDs must identify complete registered raw
evidence in the same Run. Projection rule versions are positive integers, matching
the frozen v2 `ArtifactMetadata` contract. A typed result must first be stored as
raw evidence before producing its display projection.

`read_internal(reference, run_id=...)` is a trusted capability, to be injected only
after the runtime has authorized the consumer's purpose and Run scope. It compares
the entire reference against registration. `read_projection(id, run_id=...)`
looks up classification itself and rejects raw evidence and cross-Run access.
An HTTP caller must not supply its own trusted registry, scope, or reader. The
storage object is never exposed to renderer code or ordinary display handlers.

Content is bounded to at most 64 MiB (configurable lower), written to a private
temporary file, flushed and fsynced, then atomically published using a hard link
that never replaces an existing destination. The temporary link is removed and
the bytes/hash are verified before returning. The filesystem must support hard
links; failure is explicit and never falls back to overwrite. POSIX publication
also fsyncs the directory. Windows Python has no portable directory fsync, so
power-loss durability beyond the flushed file requires platform validation;
startup must verify referenced objects before recovering. No complete backup or
power-loss recovery guarantee is claimed by these unit tests.

All methods perform synchronous filesystem I/O. Async callers must offload them
from the event loop, and must never hold a business transaction across that wait.
