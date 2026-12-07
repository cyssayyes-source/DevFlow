# A66 Desktop Controlled Read-Only Policy

Status: verified A66 publication of the existing bounded read-only policy.

The user's subsequent send-flow requirement removes the per-Run native dialog
and the seven cumulative production budgets, retaining a configurable maximum
loop count. This round does not implement that new execution-limit mode. Its
versioned contract/runtime follow-up must preserve old Run semantics and must
not represent unlimited budgets using large placeholder numbers.

## Publication

The explicit `--desktop --desktop-readonly-agent` composition registers new
choices with `desktop-readonly-v2`, policy version 1. It selects A65's
`devflow-run-graph-controlled-v1` / state 5, original transactional retry
resolver and retained tool control. It still exposes only the three exact
read@5 tools, `workspace_read`, the LangChain adapter and the same bounded
output/context/loop policies. No new capability, schema, migration, credential
source, automatic retry/fallback or catalog version is introduced.

`build_desktop_read_profile(..., policy_id=...)` is an internal trusted builder.
The HTTP proposal has no policy/graph field. Registration selects the current
policy; `snapshot()` reads each original persisted policy ID, rebuilds that
exact supported policy and compares the entire immutable profile. Unknown IDs
or changed policy bytes still refuse with `DESKTOP_PROFILE_PRESET_CHANGED`.

## Historical Behavior

Existing `desktop-readonly-v1` records continue selecting their original
graph/state 3. Loading, listing, resolving or preparing does not rewrite them.
Both policies may coexist in the same registry. Original command keys reuse
the original registration receipt before constructing any new profile.

An explicit configuration CAS update creates a new version using v2. It keeps
the old version and receipt available as history. The existing transaction
still rejects updates while that configuration is referenced by a nonterminal
Run. Prepared intents retain their exact original profile and confirmation
rules; current configuration changes never substitute a different profile
into an old intent or Run. Replaying a committed confirmation remains read-only.

The existing profiles API already returns original policy ID/version, model
capability version and full-profile hash. Generation returns the same original
profile hash for the existing confirmation exchange. C can consume these values through its
existing exact binding without adding fields or inferring a graph from a name.
`selection_mode` remains an instance composition fact, not a grant.

## Verification

Run from the root with `PYTHONPATH=backend/src` and `.venv/Scripts/python.exe`:

```text
-m unittest tests.runtime.test_desktop_profile_preset tests.runtime.test_desktop_profiles tests.runtime.test_desktop_profile_intents -v
-m unittest tests.api.test_desktop_profiles.DesktopProfilesHttpTests.test_all_routes_preserve_original_receipts_and_current_history tests.integration.test_readonly_desktop_bootstrap tests.integration.test_dynamic_desktop_generation -v
-m mypy --no-incremental backend/src/devflow/runtime/desktop_profile_preset.py backend/src/devflow/runtime/desktop_profiles.py backend/src/devflow/runtime/desktop_execution.py
```

Results: 25 runtime cases passed in 192.038s; five actual HTTP/CLI/desktop
composition cases passed in 103.477s; strict mypy passed all three production
modules. No skips or failed test attempts occurred in this round.

The three new cases cover exact legacy policy/unknown-policy refusal,
legacy registration followed by an explicit CAS upgrade, and old intent
confirmation after loader reconstruction. Existing cases cover malformed
source refusal, transactional rollback, concurrent CAS, current/history
receipts and active-Run update refusal. The CLI retains the original fd3/v2
handshake and verifies registration/prepare/restart without dispatch. The
dynamic socket test confirms the actual new Run configuration is controlled
graph/state 5, reaches one offline SDK call, rejects in-use configuration
changes, and retains claim/stores/leases during repeated cancellation until
the original close completes, producing one cancelled result.

A65's actual retry/guidance/backoff and active-leaf evidence is reused unchanged;
this round validates normal publication and lifecycle composition rather than
repeating that long model matrix. No separate independent review is claimed.
All commands have ended; only the declared A66 paths are included in its commit.

No installed Electron confirmation or paid model operation is claimed.
