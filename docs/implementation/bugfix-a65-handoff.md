# A65 Unfinished Fix Handoff

The user's latest instruction limits this bugfix chat to B/C bugs. A65 work is
released to A1/A2 as of 2026-12-07. No tests or commands are running. No changes
were committed, and the whole candidate is NOT verified or ready to commit.

Modified files and state:

- `tests/integration/test_model_retry_resolution.py`: creates its candidate in
  a real separate session in the same workspace; fixes two PauseCommand argument
  orders. Cancellation signature already matched. Actual owner tests not run.
- `tests/runtime/test_model_retry.py`: uses loads(encode_graph_document(...))
  for reserved expected positions; supplies an explicit unit-only proof callback.
- `runtime/model_retry.py`: preliminary positive plan/evidence checks, active
  proof callback, persisted result validation and retired unknown fallback
  compatibility. Existing four receipt tests pass, but new negative tests and
  strict typing have NOT yet run. Review this code before accepting it.
- `agent/graph_adapter.py`: extracts the old prepared-step walk into
  `_verify_model_checkpoint`; adds `verify_model_retry` for controlled retry_gate
  and exact outcome. Old verifier regression and actual retry tests NOT run.
- `runtime/dispatch.py`: bridges verify_model_retry through the unique active
  reader before and after the adapter call.
- `runtime/agent_runtime.py` and `runtime/execution_owner.py`: optional proof
  injection, with the real coordinator supplied by execution owner.

Last command:

```powershell
$env:PYTHONPATH='backend/src'
.venv/Scripts/python.exe -m unittest tests.runtime.test_model_retry -v
```

Result: 4 tests passed, no skips, 8.498s. This only covers the original receipt
cases; it does not close source corruption or active checkpoint binding.

Outstanding review/tests include: exact original lineage validation, lost plan
heads/evidence, corrupt and bool/int receipt identity, result/request binding,
active gate wrong step/outcome, stopped/historical gate, pending writes, changed
driver, old prepared-step regression, and two actual owner consumers. Do not
weaken original retirement or unknown facts. Models.py changes belong to A1;
the bugfix chat did not edit that file.

The B-reported active-proof gap belongs to this same unfinished A65 candidate;
it is released together to avoid concurrent changes across the proof path.
