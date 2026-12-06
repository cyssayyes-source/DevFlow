# Git observation fact validation (Round 48)

Date: 2026-12-06 (Asia/Shanghai).

## Reproduced defect

The previous GitObserver accepted
`GitCommandResult(output, b"", False, "not-stopped", 1, 0)` at its runner
boundary. A direct experiment with the GitObserverTests temporary repository
returned a status observation: the truthy stop fields satisfied the guard and
the boolean exit code compared equal to integer zero. The temporary workspace
was removed after the experiment. This was controlled runner evidence, not an
actual Windows process claiming invalid facts.

## Corrected boundary

Each runner call must return GitCommandResult. Both stop fields must be exactly
True; the exit code must be an exact integer in the Windows DWORD range. stdout
and stderr must be immutable bytes, and truncated must be an exact boolean.
Malformed stop facts raise the existing GIT_STOP_UNVERIFIED error; malformed
result/output facts raise GIT_OBSERVATION_FAILED. Existing output quotas remain
enforced after these checks. A refused result cannot start the next command.

No runner authority, authorization, schema or catalog version is introduced.
The original caller remains responsible for binding the runner to admission and
the owned Windows Job. This check alone does not establish original ownership.

## Verification

The new malformed-fact test covers 15 variants at each of the version, HEAD and
status stages, with an exact call-count assertion after refusal: 45 subcases.
A separate test refuses a dictionary shaped like a result. Existing Git tests
continue to cover unknown stop, output bounds, index changes, unsupported config
and the pinned executable hash. Actual Windows process/Git tests preserve dirty
user content and index bytes, refuse reservation/spec changes, and cover unborn
HEAD, cancellation, timeout, unknown stop and bounded output.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.workspace.test_git_observer tests.tools.test_process -v
.\.venv\Scripts\python.exe -m mypy --no-incremental --strict backend/src/devflow/infrastructure/workspace/git.py
```

All 26 tests passed in 11.772 seconds without skips. Strict mypy passed for the
production module; it also emitted the existing unused contracts.* configuration
warning. Scoped diff whitespace checks passed. All test command sessions exited.

Git observation still has no persisted native catalog in the runtime. A future
producer must include this source change in its first immutable binding. This
round does not change the five catalog identities covered by
session-c-catalog-upgrade.md, enable public control, or establish full capture,
installed shutdown, validation applicability, upgrade or fixed-build G3.
