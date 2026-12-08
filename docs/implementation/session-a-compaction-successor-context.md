# A106 - Pending Successor Context Verification

## Interface

This round consumes A105 `7ef8200`. It completes the original registration and
representation reader needed before successor preparation. It does not create
the future logical step or its graph link.

```python
verifier = SuccessorContextVerifier(original_coordinator, original_runtime)
inspected = verifier.inspect(original_identity, original_successor.request)
with original_database.transaction() as tx:
    verifier.check_current(tx, inspected)
```

`inspect` is synchronous and is intended to run inside the future coordinator's
retained worker. It holds the shared lifecycle operation while reading. It does
not start an asynchronous task or establish a live saver proof. A caller that
uses a thread must retain and join that actual worker through cancellation.

The immutable `InspectedSuccessorContext` contains the exact registered
successor, original business facts, recorded accepted-summary proof and original
input/manifest/assembly/evidence bytes. These values confer no preparation,
adoption, source or send authority. `check_current` repeats original records and
current source/control checks in a caller-owned transaction and checks that
the inspected bytes and stored proof still match their original references.
That transaction's owner remains responsible for source-fault propagation.

The lower `require_successor_record(tx, identity, request)` is intentionally a
database-only reconstruction helper. It checks canonical records, SQL projected
fields, original role/snapshot/selection/ready/replacement relationships,
independent request identity, restricted artifact metadata and all original
receipts. It does not read artifacts, validate the entire accepted exchange or
grant current authority. The higher verifier is required for those additional
checks; a standalone record must not become a preparation token.

## Original Evidence

The verifier reuses `StoppedCompactionExchange._facts`, including the original
logical preparation receipt, exact attempt request/result, accepted response,
retirement, original owner and current source checks. The recorded GraphPosition
is historical evidence only. It is not proof that the live graph is still there
or currently executing `prepare_successor_step`.

Artifact bytes are read through the original store and checked against the exact
registered hash and size. The ready candidate binds the original complete
request/result and history; the original snapshot is compared with its original
business record. The original context still passes the existing context codec.
Selected history must remain the same whole optional formal-result interval.
All other messages, replay groups, original context fields and exposure stay
unchanged. The full replacement is reconstructed and compared byte for byte.

The same lazy original task Provider measures both complete inputs with fixed
parameters and preloaded material. No credential lookup or model request is
made. Original measurement, successor measurement, strict token/request-byte
reduction and full capacity must still match. The complete A104 evaluation and
both bounded A105 documents are reconstructed, including original source
dependencies and pending state. There is no new summary or independent body.

Current checks run before and after the reads and measurement. They use the
registered-source checker, which can run during its original active operation,
instead of calling selection registration's all-segments-settled gate. The
ordinary source/preparation paths still reject the successor. Storage/SQL/raw
artifact corruption during `inspect` broadcasts the shared storage fault;
pause and source supersession remain ordinary healthy refusals.

## Verification

Four new actual state9/dual-SQLite/offline ChatOpenAI cases passed on the shared
tree: final-slot/reconstruction/pending rejection in 40.617s; three original
receipt/result corruption, pause/source change and damaged artifact cases in
124.110s. The corruption case uses rollback-only transactions, restoring both
data and immutable triggers after each controlled fault.

Final verification additionally binds the returned in-memory bytes and complete
recorded proof to their original evidence. The test substitutes both values and
requires rejection without writes. Nonincremental strict mypy passed for both
new production modules; four architecture checks passed in 0.930s; compile and
whitespace checks passed. Initial strict checking found a missing local list
annotation, fixed before the runtime suite.

A detached `9749245` with only the four candidate code/test/config paths passed
all ten discovered cases in 485.799s, no skips. Imports were verified to come
from that checkout; both new production SHA256 values and the config matched
before and after verification. The initial test import exposed six original
A105 TestCases to unittest discovery, so this run also repeated those six
cases. The import is now a module alias; explicit discovery confirms exactly
four new cases. The only test-file difference after the isolated run is that
import and its three fixture aliases; test bodies and production code match.
The original running suite completed its cleanup normally.

Commands used the project Python with `PYTHONPATH=backend/src`:

```text
python -m unittest tests.runtime.test_compaction_successor_context -v
python -m unittest tests.integration.test_architecture -v
python -m mypy --no-incremental --follow-imports=normal backend/src/devflow/runtime/compaction_successor_records.py backend/src/devflow/runtime/compaction_successor_context.py
```

The private checkout/attachment is removed after verification. All owned
commands and the two read-only subagent tasks finished before the six-path
commit; no concurrent source or staging is included.

The database-only draft received independent static review. It identified the
need for full attempt/receipt and measurement checks, implemented in the higher
verifier. That review did not execute tests and is not an independent review of
the final higher verifier.

## Next Boundary

B's explicit state10 successor compiler and live reader are still a separate
handoff. A106 deliberately does not import candidate ports or replace them with
SQL positions. The next preparation service must retain the actual
`verify_successor_preparation` owner, bind the original reserved segment, then
reuse the unique ModelGateway step/receipt/count transaction or return the
typed ModelLoopLimit. Pending send/retry remains closed. A saved complete graph
link and conditional adopted record are subsequent requirements.

No migration, dependency, public schema, production profile, CLI activation,
paid request, real credential or shared distribution change is included. Tests
use the existing SQL Run fixture, not production Owner/installed desktop.
Native replay groups and document overflow are not separately covered by these
four new cases. Full A and B6 responsibilities remain active.
