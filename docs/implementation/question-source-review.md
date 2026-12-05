# Question Source Gate Review

Independent read-only review by /root/continuation_sources of the root-owned
question changes. No production/test edits or commit. No confirmed findings in
the reviewed implementation. The unchanged tests.runtime.test_question_sources
suite passed all6 cases in94.055s, without skips. No commands remain running.

Scope: migration0024, HumanWaitService callback construction, QuestionWaitService
stage/prepare/entry/confirm/answer, RoleCandidateService.question_content and
question_check, AgentSourceService's wait-aware question scope, and the actual
AgentRuntimeService construction. Original replay lineage implementation is this
reviewer's earlier work; this review checks its use by the question gate and
does not claim an independent review of replay itself.

Verified boundaries:

- HumanWaitService._questions preserves the exact configured callback. Rebuilt
  services reject a bound candidate without its verifier. Production facade
  construction requires roles._question_sources == sources.question_source_check
  and human.question_source_check == roles.question_check (agent_runtime.py:76).
- question_content reads the immutable original registered role candidate and
  revalidates its adopted response/retirement/artifact binding. It serializes with
  the registered role. It grants no fresh publication/execution authority
  (role_candidates.py:444). question_check compares exact Run/input/context,
  question key, prompt, schema and skip flag before checking current scope
  (role_candidates.py:456).
- stage_question binds the original role-specific decision into its immutable
  proposal and0024 row. A repeat request returns its original proposal only;
  new wait preparation and entry still check sources. The publication race is
  checked again inside the write transaction (inputs.py:334,445).
- _question_basis requires exact current input/context/epoch, a held claim,
  running or waiting_input lifecycle, and no stop/cancel. The narrow waiting
  exception does not change model/tool execution source_check. Current plan and
  current evidence remain exact; original dependency versions remain checked
  (agent_sources.py:358,370).
- Source revocation at actual entry confirmation cannot publish stale pending
  questions. It persists withdrawal and the original-position withdraw intent.
  A proven unentered wait instead follows the existing unentered retirement
  protocol; absence of an interrupt alone does not free its slot
  (human.py:394; inherited recheck_wait_entry).
- Answer receives through the actual pending question/revision/version and
  source check in one transaction. Pause does not block receiving an answer;
  later resume remains under normal scheduler admission. Existing successful
  command receipts return before fresh source checks, preserving already
  committed input/history after later revocation (inputs.py:540).
- _reason catches AdmissionDenied only. Its source-check path does not wrap pure
  semantic rejection in UoW._operation. SQL failures continue through the guarded
  cursor and rollback rather than becoming a committed denial (inputs.py:423).

Additional independent fault check passed1 case in20.357s, no skips. It used the
actual SDK-adopted question fixture, actual nested interrupt/confirmation, and
real SQLite. After revoking the original source, it injected an actual invalid
SQL query immediately after store_receipt wrote the denial. The resulting
OperationalError rolled back withdrawal, withdrawal event, resume intent and
receipt together; the question remained pending and no input was received.
Retrying the same command without the injected SQL fault then atomically
committed withdrawal plus the one withdraw intent and returned AdmissionDenied.
The inline review check created no repository test files.

Residual verification scope: callback defaults without a source remain internal
legacy fixture support; production bootstrap activation is outside this review.
Actual safe terminal/recovery takeover is not implied by question correctness.
RunFinalizer received a secondary static read with no finding: it performs its
barrier before external checkpoint/content work, repeats the current barrier and
Run-version comparison before atomic formal-result/terminal/claim publication.
Its independent input-race test and checkpoint proof remain owned by root/B.
