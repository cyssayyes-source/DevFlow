# Role and Process Independent Review

Review date: 2026-12-06. Read-only review of the uncommitted migration0018,
RoleCandidateService, migration0019, ProcessJournal and common Gateway extension.

## Findings

1. **P2: a rejected initial process plan retains its prepared backend workspace.**
   `runtime/tools.py:411` rethrows when `dispatch.planned` is false, while the
   only process preparation cleanup is in `_not_started` at line418.
   `runtime/processes.py:165` has already recorded the preparation, and the
   actual Windows backend also retains it in its bounded workspace registry.
   A source/pause/input rejection in `_plan` therefore has no durable call to
   clean through `release_unstarted`, and retains capacity until whole-journal
   close. This is also reachable from the new facade: its fresh check precedes
   filesystem preparation, so freshness can change before `_plan` rechecks.

   Actual Windows reproduction used `ProcessFixture`, real NativeProcessCatalog,
   real business SQLite and real WindowsExecutionBackend. The Gateway's trusted
   `call_check` raised `AdmissionDenied('SOURCE_REVOKED')`. After `prepare`, both
   `journal._prepared` and `backend._workspaces` had one entry. `execute` rejected
   with SOURCE_REVOKED; `tool_calls` remained empty, but both registries still
   contained one entry. Fixture cleanup finally closed them. No process was run.
   Required fix: retain ownership of a preparation until its plan is durably
   adopted and dispose the exact unstarted local preparation on pre-plan failure,
   without disposing a different durable/active call during an idempotency race.

## Role Candidate Result

No concrete remaining correctness finding in0018 during this review. Original
registered reads independently verify exact identity, accepted attempt and local
retirement, original immutable context, artifact metadata, candidate bytes and
the full ordered provider-call mapping. New registration and execution-oriented
checks still require fresh authority. `original_group` has no outer UoW operation
guard, so its semantic denial can be caught for physical settlement; SQL failures
still poison the UoW through execute/fetch guards.

The earlier owner reported43 full dual-provider tests and4 final focused readback
tests passing. This review inspected those tests but has not rerun that full suite.

Reviewer verification: five focused schema/migration/process integration tests
passed in24.893 seconds, no skips. They cover populated patch-ledger migration,
direct-only schema bounds, original consumed process approval and restart reuse,
actual cancellation drainage, and unknown-disposal replay rejection. The source
revocation preparation leak above was separately reproduced and is not covered
by that passing set.

## Limits

This is component review, not an A6 epoch takeover or complete AgentRuntime
acceptance. The production role-context and complete continuation-source
composition remain separate work. Process result tests exercise a trusted fixture
source callback, and no public process capability has been enabled. The reviewed
policy correctly states that controlled-local process execution does not isolate
host filesystem or network. No live model requests were issued.
