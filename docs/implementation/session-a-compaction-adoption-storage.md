# A108a - Original Compaction Adoption Storage

Migration `0045_compaction_adoptions.sql` is the storage prerequisite for the
pending adoption service. It adds one immutable record per original successor,
with its original Run, unique prepared step, settled graph segment, complete
link hash and binding/hash. No existing row or artifact is rewritten.

The insertion trigger requires the same Run, role and original input; an unsent
prepared successor with no attempt or result; and a settled advance segment
from the current worker and epoch. These relational checks do not prove live
graph ownership, artifact bytes, source freshness, authorization or adoption.
The original stopped-reader and runtime transaction checks remain required.
No graph/profile/CLI/public capability or sending path is enabled here.

## Verification

The isolated `codex/a108-compaction-adoption` checkout, based on `b61cba6`, ran:

```text
PYTHONPATH=backend/src
python -m unittest tests.storage.test_compaction_adoption_migration -v
```

All eight tests passed on their first combined run in 10.564s, without skips.
They cover populated version44-to45 row/rowid/schema preservation, repeated
initialization, rollback during migration, missing or mismatched origins,
foreign Run/worker/epoch/operation, twelve attempt-status/retirement refusal
combinations, atomic insertion and immutable/retained records. Foreign keys and
production triggers remain enabled; integrity and foreign-key checks pass.

The positive constraint fixture uses real Run creation/scheduling and explicitly
synthetic downstream ledger/artifact metadata. It is not a successful actual
graph/adoption consumer and does not verify original artifact bytes. A107's
actual state10 preparation and A108's service remain separate unpublished work.

The SQL and test are copied unchanged from that isolated validation checkout.
No current user database is migrated. The concurrent main storage repair is
not part of this round. A2 may consume this stable migration before its reserved
`0046_workspace_validation_policies.sql`; do not skip or fabricate version45.
