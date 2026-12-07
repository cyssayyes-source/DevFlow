# C100 Logical Run Observation

Date: 2026-12-08. Backend baseline: A88 `f7bc5fb`, contracts 2.12.0.

The desktop consumes the released `logical-observation.v1` snapshot and mixed
event domain. `LogicalObservationCodec` uses the pinned A88 schema and Python
semantic sources, existing frozen lifecycle/provenance validators, and C94's
accounting codec. Snapshot Run/HITL/input/message/tool/change facts retain their
original meanings. Accounting belongs to the same Run; it is never converted
into seven legacy budgets or an invented deadline. The old snapshot codec
continues to reject logical snapshots and schema3 events.

`DesktopLifecycleClient.createLogicalObservationTransport()` requires the exact
authenticated capability and compatible base versions. Its independently cached
transport is retired with the original lifecycle. It sends only snapshot and
event reads to `/logical-observation/v1/runs/{id}` and `/events`; input, message,
artifact and validation requests retain their original v2 routes and schemas.
A mode-mismatch 409 is returned as an error, never a fallback to the other API.
No renderer-supplied URL, cursor or protocol selection is accepted.

RunStore and RunEventCursor consume schema2 lifecycle events and schema3
`accounting.updated` in the same original sequence. Unknown events, gaps,
regressed versions or wrong identities cannot advance the cursor. A same-version
accounting event replaces only accounting and the event sequence; a new Run
version reloads the authoritative snapshot. Run identity, limits_ref and the
immutable max_loops must match both event updates and later snapshots. Invalid
delivery marks the state stale immediately before protocol review. Retired
subscriptions and late reads cannot republish old selections. Shared page IPC
uses the selected codec while retaining its original cursor and snapshot checks.

The existing facts panel now displays logical loops used/limit, model attempts,
graph steps, consumed/reserved tokens, active seconds and measurement quality.
Logical snapshots show no budget/deadline. Historical budget-mode snapshots
still display their original limits. This is read-only, main-validated display;
it neither grants generation nor infers a formal result from token usage.

The HTTP UTF-8 decoder now preserves a leading BOM so strict JSON rejects it.
Previously TextDecoder silently removed it before validation. A regression case
checks both observation modes. No auth or command authorization was expanded.

## Verification

Private index/archive `.local/c100-staged-source` contains only these C changes
on committed sources. Other owners' work and superseded native-dialog changes
are excluded. The node_modules junction must not be recursively removed.

Full `npm run build:desktop` passed, including renderer/main/preload types, all
contract bundle checks and the pinned model manifest. The existing Vite bundle
size warning remains. Initial compilation exposed mutable semantic-validator
array types and the intentionally partial MessageView projection; the validator
now has a read-only semantic view, invoked after complete schema validation.

Using the project CPython 3.12 interpreter, the seven actual suites below passed
92 cases in 11.098s, no skips. Nineteen are new. The new parity case compares 71
wire variants against the actual released Python codec. Tests include real Node
loopback HTTP/SSE, split frames, original routes/auth, mixed contiguous events,
duplicates/gaps/410, unknown events, immutable accounting limits, late callbacks,
retirement, paging, and legacy codec/store/generation regressions.

```powershell
$env:DEVFLOW_CONTRACT_PYTHON='D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
node --test --test-reporter=spec tests/logical-observation.test.mjs tests/logical-observation-store.test.mjs tests/backend-codec.test.mjs tests/accounting-codec.test.mjs tests/run-store.test.mjs tests/run-pages.test.mjs tests/logical-generation-client.test.mjs
```

The initial 18 new cases passed 17 and failed one in 8.442s: the test incorrectly
validated every legacy success fixture as HTTP200, including creation responses.
It now uses each original status and excludes the SSE operation from JSON
response validation. No production status rule was changed. The first combined
command also named nonexistent `tests/transport.test.mjs`; Node ignored that
pattern. Its 92 passing cases do not count transport coverage. The actual
`run-transport.test.mjs` and lifecycle suite were run separately below.

```powershell
node --test --test-concurrency=1 --test-reporter=spec tests/run-transport.test.mjs tests/lifecycle.test.mjs
```

All 38 additional cases passed in 16.115s, no skips, including the actual
project-Python child handshake and original teardown. This makes 130 distinct
selected cases across the two final groups. No test timeout was enlarged.

Browser verification passed with real Edge via Playwright: existing message,
source, paging, validation and legacy-budget flows plus logical accounting at
1365x1000 and 375x812, English/Chinese and light/dark. No page errors, overflow
or overlapping content were found. Screenshots are in
`.local/c100-staged-source/output/playwright/run-logical-usage-*.png`.
The final preview's explicit `?mode=logical` selection was checked separately
with real Edge. A read-only fixture server is available at
`http://127.0.0.1:50331/tests/ui/run-facts.html?mode=logical`; it is not connected
to a live workspace or credential. Test/build commands have ended.

These tests use released contract fixtures, a real Node HTTP server and explicit
fault transports. They do not repeat A88's actual backend Owner/SDK matrix or
claim installed Electron active-generation acceptance.

## Remaining Scope

The lifecycle factory, transport, store, page consumer and UI are ready for an
explicit trusted logical selection. ApplicationBackend/main still bind the
legacy observation composition; default CLI has no logical profile activation.
They must select the released profile/startup mode and the original Run protocol
when that producer is stable, preserving access to historical budget Runs.
Do not choose a mode from renderer state or silently retry another route.

No Send broker, credential vault, normal CLI mode or package was switched here.
Current verified package stays C97. Logical profile/startup selection, production
single Send, active installed lifecycle, installer scope, upgrade/restore and
G3/G4/G5 remain open. No real credential, paid request or cross-chat message.
The full C goal remains active.
