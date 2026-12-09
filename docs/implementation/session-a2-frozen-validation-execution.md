# Frozen Validation Execution

2026-12-09, candidate `codex/a2-product-integration`.

`tests/integration/test_frozen_validation_calls.py` verifies the workspace
selection is configured and frozen before the original scheduler runs. Its
positive case performs one offline OpenAI SDK model request, adopts the actual
native `execute_process` mapping, and installs `ValidationToolCalls` inside the
actual `ToolCallVerifier`. The immutable model selector is transformed to the
original report runner arguments by `ReadOnlyToolGateway.prepare_validation`.
The actual Gateway checks that transformation during plan/reservation/settlement.
No call-check bypass, fake reservation or synthetic validation result is used.

The original human approval graph consumes its real approval before one actual
Windows Job process launch. The approved process executes the frozen unittest
pattern, emits a verified report containing one test, and leaves exactly one
original mapping, process authorization, validation request and validation
record. Replaying the Gateway result and retrying validation settlement cannot
launch the process again. A mismatched selector does not select validation;
a modified sealed validation hash is rejected.

The physical process succeeds, but its machine assessment remains
`inconclusive`, with `CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT` preserved. The
completion policy rejects `COMPLETION_VALIDATION_INCONCLUSIVE` and preserves
the workspace claim. This is real evidence collection and policy enforcement,
not a claim of machine-passed, full Agent tool-group closure or normal desktop
execution. The test harness uses isolated model and human checkpoint stores;
the production Run retains its original graph/store composition.

Final focused command used the project's existing venv and candidate sources:

```powershell
$env:PYTHONPATH='backend/src;.'
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m unittest tests.integration.test_frozen_validation_calls -v
```

Both tests passed in 27.121 seconds, no skips. Earlier fixture-only iterations
are not product failures: the default conda Python lacked aiosqlite; using the
shared interpreter directly gave additional file/import/report uncertainty;
and reusing an already open model checkpoint database for the independent
human harness failed the original checkpoint lease/thread-start guards. The
final test uses the existing private interpreter fixture and separate scoped
checkpoint stores, closing the model saver before human execution. Production
guards and validation uncertainty rules were not changed.

No production file, contract, migration, lock or shared test was edited by this
subtask. Nothing was staged or committed. No command session remains running.
