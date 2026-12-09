# B-BUG-004: Validation Source Preparation Compatibility

2026-12-09 (Asia/Shanghai). The bugfix chat found this compatibility regression
while verifying B004's current-source/acceptance replay follow-up. The original
retained preparation repair added a keyword-only `preparation_check` to
`AgentSourceService._state`, but its validation specialization did not accept
or forward that parameter. Even an ordinary call with the default `None`
therefore raised `TypeError` before preparing any role state.

## Reproduction And Repair

The unchanged `tests.models.test_logical_owner_success` reached the original
Owner's input-sync/control-refresh path and failed in 16.869s at
`ValidationAgentSources._state() got an unexpected keyword argument
'preparation_check'`. This is a source regression, not a startup or model
timeout. No timeout was changed or failure attributed to host contention.

Two new actual SQLite tests reproduced the same error in 2.298s, including
ordinary preparation and caller-supplied preparation admission. The production
repair only matches the inherited optional callback signature and forwards the
exact callback to `super()._state`. The original frozen validation selection,
selector arguments, admission checks and publication recheck remain unchanged.

After the repair both tests passed in 2.852s, no skips. They verify the original
frozen validation requirements after a later workspace-policy change, both
preparation checks receiving the supplied admission function, default and
explicit-check pause refusals, no extra role snapshot and healthy storage.
The callback in this narrow test delegates to real scheduler admission; it
does not claim to prove an active Driver's retained-pause permission.

## Verification

The unchanged actual four-request logical Owner consumer passed in 170.692s,
no skips, after the repair. Its original 360s observation gate is unchanged.
All four installed ChatDeepSeek streaming requests/continuations and single
transport closes remain exact, all attempts retire, measured usage is 80 tokens
with zero remaining reservation, every graph segment is settled, and one formal
succeeded/not_run result/event is published. Original post-terminal replay,
claim release, supervisor completion and Owner cleanup also pass.

Final strict nonincremental mypy passed both production modules in the isolated
candidate. All commands and test resources ended; repair paths are released.
The isolated candidate is `.local/bugfix-acceptance-source`, an archive of
`34017c3` plus this repair and the separate replay follow-up. Other shared dirty
source is excluded. Commands use `PYTHONPATH=backend/src` and the repository's
locked Python environment:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.runtime.test_validation_agent_preparation -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m unittest tests.models.test_logical_owner_success -v
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/runtime/agent_sources.py backend/src/devflow/runtime/validation_agent_sources.py
```

All model HTTP is offline with fixture credentials. No APIKEY.txt or real
credential is read, and no paid provider is contacted. Broader B004 latency
remains open; this repair restores the original preparation contract.

Final source/test SHA256 (matching shared and isolated copies):

| Path | SHA256 |
| --- | --- |
| backend/src/devflow/runtime/validation_agent_sources.py | 56e6da9709c3fc0de3ecb7d0e89c165d94794d309ec4f347f611ab19c8595875 |
| tests/runtime/test_validation_agent_preparation.py | 11bad9c748ba76fd5f52aa10faf0fea040e9202055b508f9ed3ff3acfd7376a1 |
