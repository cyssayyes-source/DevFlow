# A104 - Original Ready Replacement Measurement

## Interface And Scope

This round consumes A103 `bfe4e39` and its B129/B132 original graph and
candidate dependencies. The interface is:

```python
result = await CompactionReplacementService(original_coordinator, original_runtime).evaluate(original_position)
```

`MeasuredCompaction` returns the exact original ready, proposed input and
evaluation artifact references, both complete `InputMeasurement` values,
disposition, evaluation hash and receipt ref. It accepts no replacement text,
caller-selected Provider, parsed summary or synthetic source authorization.

The original A103 ready must already exist at that stopped position. The
service revalidates the accepted exchange and reads the registered history
bytes. It does not publish another summary or count another logical step.
The last admitted compactor slot can be evaluated without a new slot.

## Replacement And Measurement

Eligibility remains the original selection policy: a contiguous group of
selected, optional, single-source, whole formal-result units. The original
source service verifies the complete input and partitions its original replay
units. Only that selected interval is replaced with one user-data wrapper
containing the complete B132 historical representation. No fact or quote is
shortened. All other messages, provenance, continuation, order, context,
profile and tool exposure remain unchanged. Current instructions, input and
role state are not replacement candidates.

Both complete inputs are projected with one lazily constructed original task
Provider, the same dispatch parameters, tool material and replay artifacts.
Preparation ports cannot read credentials, write artifacts or send a request.
The original measurement must exactly match its immutable context manifest;
profile, quality and counter version must agree between measurements. These
remain conservative estimates when the original meter reports `estimated`.

Policy `whole-formal-history-strict-reduction.v1` reports `useful` only when
both projected request bytes and input tokens strictly decrease and the
candidate fits the original token, byte and message capacity. Otherwise it
records `no_benefit` or `capacity_exceeded`. Protocol-invalid candidates are
healthy refusals. A smaller narrative by itself is not a benefit measurement,
and usefulness does not establish semantic equivalence or sending permission.

The independent `devflow.compaction-replacement.v1` evaluation binds the exact
request/position/ready, complete original selection and source versions,
material/facts hashes, original input/manifest/assembly/exposure refs, original
dispatch hash, replaced unit IDs and message interval, exact history ref,
candidate input hash/size, both measurements, capacity and policy/disposition.
`adopted` remains false and `successor_step_id` remains null.

## Ownership And Persistence

The original `at_compaction_result` retains its stopped reader and actual
worker through byte reads, metering, publication, final transaction and reply
cleanup. Caller and read-owner cancellation do not abandon the worker.
Graph advancement and capture remain blocked while it runs.

Two restricted artifact registrations and a `compaction_replacement:<run>`
command receipt commit together. Existing receipt storage is sufficient for
this independent evaluation; no migration is added. Files are published before
the short transaction. Failed operations may leave unregistered blobs, without
a replacement receipt or adopted authority.

The final transaction rechecks original ready, accepted model facts, all current
source guards, original dispatch, owner/claim and controls. Replay reconstructs
and remeasures the same candidate, reads its original artifacts, and returns
the original refs without publication or model I/O. There is no automatic new
summary for no benefit. Pause or source invalidation refuses new registration;
corrupt source/receipt facts seal shared storage health.

The proposed input is deliberately not inserted into
`generic_context_assemblies`. Original role/context IDs and bytes remain
unchanged. This is not a `PreparedContext` or an old context.v2 manifest with
weakened source checks. Future successor input/versioned manifest, logical
step, checkpoint link, adopted receipt and source authority still require
their own original business/graph handshake. B6 remains disabled.

## Verification

Seven new actual state9/dual-SQLite/offline ChatOpenAI cases passed:

- Positive final-slot useful replacement and short-history no-benefit/replay:
  2 tests, 54.871s, no skips. Both measurements use the same Provider object;
  all nonselected wrappers and original context fields are preserved.
- Final SQL rollback, pause during publication followed by explicit continue,
  nonselected mandatory input invalidation during metering, repeated caller/
  read-owner cancellation and malformed durable receipt: 5 tests, 144.823s,
  no skips. Original model facts, logical count and checkpoints remain fixed.
- Four architecture checks passed in 1.668s. The new production module passed
  nonincremental strict mypy.

The first runtime attempt failed in 30.776s because the new test snapshot named
an unimplemented `logical_model_preparations` table. The fixture now snapshots
the actual model_steps and other original tables; production behavior was not
changed for that failure. Initial strict checking required an explicit local
list type annotation; the final strict check passed.

Clean detached `bfe4e39` with only this round's production module, test module
and mypy entry passed the useful final-slot and final SQL rollback cases
together in 60.291s. Imports were checked to originate in that checkout, and
all three copied files matched their original SHA256. Concurrent startup and
agent changes were excluded. The private checkout was removed after its
commands ended.

Independent final static review found no definite blocker and ran no tests.
The new tests do not separately exercise a nonselected native replay unit or
the `capacity_exceeded` branch. Complete replay validation uses the existing
original source/partition validators. Measurement checks Provider wire bytes;
it does not establish that a future complete ContextAssembly fits all of its
own document limits. That successor format is not generated here.

Compile and whitespace checks passed. All owned commands and subagent work
ended before commit. Only five explicit A paths are included; other changes
and staging remain intact. The tests use the explicit SQL Run fixture inherited
from A102, not production Owner creation or an installed desktop. No paid
request, real credential, dependency, public contract, profile/CLI activation
or shared distribution change is included.
