# Agent Runtime Review

Independent read-only review by /root/tool_progress of the facade and migration
0023, including their use of the actual source, model, graph and question services.
No confirmed new findings in the reviewed implementation. No production or test
files changed, no commit, and no broad suite rerun. The reviewer implemented the
tool-progress callbacks earlier and does not claim independent review of their
internals here.

Reviewed boundaries:

- Original role requests are keyed by the actual reserved graph segment's exact
  expected prepare_role position. A repeat origin returns the immutable first
  request before new source/state acquisition, while role/purpose/step/identity
  changes conflict. The migration retains those requests and enforces unique
  Run/origin binding (agent_runtime.py:143,165;0023_agent_runtime.sql:29).
- prepare_model_step reads the original model step before preparing content. If
  only the assembly committed, it uses that registered assembly and its exact
  dispatch specification instead of rebuilding it. The original request ID is
  also the assembly/model-step ID (agent_runtime.py:205,288). Existing tests cover
  reconstructed services, interrupted model-step registration, and guidance
  arriving after the first role-request commit.
- Configuration fixes all four roles, the exact dispatch bytes/hash and the
  compiled instruction bytes/version/output schema. Nonactor tool exposure must
  be empty. Instruction acquisition remains mandatory, and actual source checks
  gate the later model reservation (agent_runtime.py:92,130,248;models.py:166).
  Selected user history uses the explicit historical_user data representation;
  selected formal results use their distinct formal_result representation, both
  optional and in original selection order (agent_runtime.py:215).
- The facade delegates checkpoint verification to the ModelGateway's trusted
  construction. Its actual fixture binds that callback to the same active driver
  created for the executing segment, and ModelGateway calls it before reserving
  a new attempt (tests/runtime/test_agent_runtime.py:207;models.py:309). The
  facade alone cannot prove an arbitrary caller-supplied callback is genuine;
  production assembly must retain this documented ownership requirement.
- prepare_question reads original registered candidate bytes, retains the exact
  QuestionProposal, and derives its request ID from primitive immutable identity
  and candidate facts. The question service compares the original prompt/schema/
  skip/key and rechecks sources in its own transaction. Constructor checks require
  the matching role and human source callbacks (agent_runtime.py:70,375;
  role_candidates.py:444). The separate question-source review covers the full
  publication/answer/withdrawal transaction paths.
- Initial plan selection and confirmed-input synchronization obtain a real
  measured control context when the previous basis is missing or superseded.
  No synthetic source guard is inserted to force graph routing. Repeated valid
  selection returns the current basis without another assembly
  (agent_runtime.py:340;agent_sources.py:196).

Additional independent evidence check: one inline unittest, 21.697s, no skips,
passed. It extended the existing actual confirmed-input integration through the
next model request: real planner adoption, guidance receipt, checkpointed input
application and confirmation, reconstructed facade, refreshed plan selection,
then a second actual planner SDK request through the active-driver gate. Both
attempts existed and all graph segments were settled. HTTP responses remained
offline fixtures; the check created no repository test file. No command remains
running.

Existing evidence was read, not rerun: the 10 runtime tests; the four-role,
question/resume and native-read integration tests; and B's same-epoch original
unsent-checkpoint reconstruction test. The native-read integration now includes
production RunFinalizer assertions, but its owner's execution result is separate
from this review.

Limits: this is not proof of live-model behavior, patch/process/machine acceptance,
public bootstrap activation, A6 epoch takeover or G3. Optional accepted replay is
still acquired before cropping, so withdrawn historical dependencies fail closed;
no automatic recovery from that refusal is established here. The concurrently
reported replay-lineage defect and its source-owner regression are separate from
this facade review. Tool-progress semantics are explicitly excluded from this
reviewer's independence claim.
