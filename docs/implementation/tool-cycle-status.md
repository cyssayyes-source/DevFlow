# Original Tool Group Execution

Migration0020 and ToolCycleService compose the actual adopted provider-call
mapping, common Gateway, human wait ledger and approval display producer.
ToolCallVerifier is mandatory inside the same Gateway planning/reservation and
adoption transactions; a prior wrapper check alone cannot authorize execution.

Original terminal results are read before preparing a call, including direct
execute-node reentry. Started/unknown calls require recovery and never replay.
Recognized source invalidation before reservation returns stale; a reserved
operation may finish, retaining physical facts with adopted=False when current
authority is lost. Mapping corruption and storage errors are not converted into
stale observations.

Unreserved denied/superseded mappings have immutable closure facts. Closing a
group retains completed physical results and never invents an execution event
for an unplanned call. A verified invalidated approval closes the remaining
unreserved members of its original group. Closed mappings cannot subsequently
insert or restart a Gateway call, enforced by the verifier and database triggers.
Process preparations are disposed outside the transaction only when the process
journal proves they are unstarted.

Validation: seven mapped runtime checks and two actual SDK/nested Human/patch
approve-deny cases passed together (174.911s, no skips). A final two-call expired
approval regression passed (26.479s); independent review reproduced and verified
both closure fixes (26.112s), with no remaining concrete findings in this scope.
B additionally verified six actual parked execute checkpoint recovery cases;
those tests are maintained and committed separately by B.

Role context in these fixtures remains explicitly supplied. This round does not
activate a public execution endpoint, complete bootstrap AgentRuntime composition,
authorize model/tool continuation sources, or establish A6 epoch recovery.
