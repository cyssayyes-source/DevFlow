# C78 Bugfix Task

Status: parent chat completed the edits and released the files to C. The
subagent made no edits. See bugfix-c78-handoff.md for exact validation and the
remaining native presentation acceptance gap. Do not resume edits from this
older task description.

The c78_fixes subagent owns only the presentation helper
generationConfirmationOptions in desktop/src/main/backend/generationBroker.ts,
desktop/tests/generation-broker.test.mjs and the Electron test entry
desktop/tests/native-generation-dialog.electron.mjs. Do not commit.

The main chat has already made preliminary changes: app.exit(1) on failure and
32-character line chunks. Finish and verify them; these are incomplete.

- Electron failure must propagate exit code 1 even when main's finally cleans
  up the window. Do not launch native UI, change assertions, or relax 120s.
- Windows truncates long SHA256 lines. Preserve every displayed field, split
  long values without dropping characters, and bound total visible line count.
  Refuse oversized summaries before credential access or upload.
- Add focused existing broker tests for digest reconstruction, escaped text,
  long values, line/size refusal and no credential access on refusal.
- Run relevant Node tests/type checking. Do not touch provider/secret/wire or
  nativeGenerationDialog production module.

C80 is allowed to edit generationBroker.ts context types/prepare/current only.
No overlap with this task's display helper. Report exact result here when done.
# Superseded Task

The user has replaced native generation confirmation with Send-to-start.
The active broker assignment is in [bugfix-send-flow-task.md](bugfix-send-flow-task.md).
Read that file before making any further changes. Do not resume native UI work.
The user subsequently assigned the complete feature change to C. The subagent
made no edits and has no active assignment. All listed production/test paths
are released to C; the bugfix chat handles only subsequent reported B/C defects.

