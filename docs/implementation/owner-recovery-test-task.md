# A Owner Recovery Tests

Implement tests only in tests/integration/test_unstarted_recovery.py and, if
needed, a dedicated tests/integration/unstarted_owner_child.py helper. Root owns
production files. Read owner-recovery-task.md and current owners.py,
unstarted_recovery.py, scheduler.py, migration 0028. B's CheckpointAbsencePort is
now available; actual open_checkpoint_store exposes store_path/store_instance_id.
Use C WindowsBackendProcessProbe and true subprocess kill/lease reopen for main
positive test. Use RuntimeFixture to prepare real business DB, but release its
lease before child registers/schedules; child loads existing Run ID and registers
BackendOwner(database, lease, saver, probe, worker_id=..., instance_id=...),
owner.register(now=...), then RunScheduler(...owner=owner).schedule. Print ready
only after committed registration/claim. Parent kills/joins original process,
reopens actual lease+checkpoint store, registers new owner, invokes
UnstartedRunRecovery(new_scheduler).recover(old_identity,
expected_run_version=...,recovery_id=...). No direct SQL writes manufacturing
original worker/process identity or dead facts.

Cover receipt replay/changed body, same Run/thread and claim, budget and received
inputs unchanged, original identity callback fenced, old owner alive even with
expired scheduling lease (can register then release both OS leases while staying
alive for this negative case), missing registration/too-late registration, wrong
checkpoint store/data lease, actual checkpoint/orphan writes, business graph
reservation, pause/cancel/expired deadline, CAS race, transaction rollback and
same request retry. Use fixtures/public methods where possible, record any
initial failures honestly. Do not modify B/C files or shared progress/commit.
Report targeted test and strict results plus any production issues to root.

Root added recovery storage-fault handling: sqlite3/OSError/StorageError closes
HealthGate and broadcasts actual owner stops; IdempotencyConflict does not. After
rollback injection, explicitly reconcile health before retrying the same request.
Recovery status follows running/recovery_required -> recovering -> running with
two atomic events/versions; already recovering has only the second transition.

Independent read-only review found no concrete issue. Please also cover actual
GraphCoordinator/GraphAdapter initial start using the returned new identity, then
reject old identity reservation. A minimal actual persistent graph is sufficient,
not a simulated position. Consider a second killed zero-dispatch owner takeover
before any graph starts, retaining original receipts and incrementing once per
actual ownership change.

Follow-up after 19-test success: please add that second real killed zero-dispatch
owner takeover case. Extend the dedicated child helper with an explicit takeover
mode/new fixed intermediate worker, using production recovery (not SQL ownership
edits) before emitting ready. Parent kills original, starts intermediate process
that recovers to epoch 2 without dispatch, kills intermediate, then current parent
recovers to epoch 3. Assert original Run/thread/claim/config/input/budget preserved,
three immutable owner bindings/two receipts, original receipt contents unchanged,
one epoch increment each and replay final receipt unchanged. Run new case plus
positive start/rollback cases; no need rerun all 19 absent other changes.

Root identified and closed identity primitive equality risk: recover/receipt now
uses existing encode_graph_document strict codec (before DB). Please add a cheap
counterexample in the stale-identity test for execution_epoch=True/1.0 and
state_schema_version=True/1.0; reject ValueError before any state change. Target
epoch is also schema-validated before writes, preserving max safe integer bound.
