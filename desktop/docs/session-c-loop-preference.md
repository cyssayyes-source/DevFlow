# C96 Next-Task Logical Loop Preference

Date: 2026-12-08.

The registered-session composer now exposes a compact logical-loop setting beside
the model selector. It applies only to the local preference for a future task.
Active tasks, pending guidance and uncertain original requests retain their
existing model and controls; the loop editor is absent there.

`WorkbenchSettings.maxLoops` is either null or a positive safe integer, with the
same maximum 9007199254740991 as the published run-accounting-v1 limits schema.
Missing legacy data migrates to null. Null means unconfigured, not unlimited.
No numeric default, seven-budget substitute or deadline is introduced.

Save persists a valid value; clearing and saving persists null. Cancel, Escape
and session navigation discard the unsaved draft. Enter saves without submitting
the parent composer. Invalid values cannot save. Malformed stored values preserve
the original storage through the existing parser's refusal path. A loop-only
preference update does not invalidate or register the selected model profile.

This round changes no main/IPC/API, capability, generation authorization or
current Run. New-task Send remains unavailable until the versioned loop-only
creation/observation integration is published. This preference will need to be
bound to that original request; local storage alone is not execution evidence.

## Verification

The exact 11 source/test paths were staged through a private Git index and
archived to `.local/c96-staged-source`, excluding unrelated shared changes and
superseded native-confirmation repairs. It contains a node_modules junction;
never recursively delete through that junction.

```text
npm run build:desktop
  Renderer/main/preload types, Vite, eight contract bundles and model manifest passed.
node tests/generation-configuration.browser.mjs
  11.158s, passed.
node tests/workbench-controls.browser.mjs
  18.668s, passed.
node tests/provider-settings.browser.mjs
  Settings and provider flows, 22.675s, passed.
```

The extended real-browser fixture covers migration, null/1/safe-integer maximum,
invalid editor values, save/cancel/clear/Enter, page reload, session changes,
unchanged model-registration calls, corrupt-storage preservation and no Run,
credential or probe call. Existing controls cover active/question/terminal
visibility, original unknown requests, approvals, cancellation and narrow/dark
layouts. Provider/settings regression covers the 12 configuration presets,
encrypted reference, persistence and locale changes; this does not assert 12
runtime generation adapters.

The 1365px light and 390px dark screenshots were visually inspected. Panel bounds,
longest supported count and document overflow were checked. Screenshots are at
`.local/c96-staged-source/output/playwright/run-limit-desktop.png` and
`run-limit-dark-mobile.png`.

The first controls command failed before opening a browser (0.883s, ENOENT): its
isolated source has no `.venv-contracts`. Supplying the original
`DEVFLOW_CONTRACT_PYTHON` path produced the successful result above. No product
check was weakened. The Vite bundle-size warning remains. No independent
subagent review, paid call, real credential read, package rebuild or cross-chat
message occurred. Full C/G3/G4/G5 and production Send remain unfinished.

Interactive fake preview:
http://127.0.0.1:60497/tests/ui/generation-configuration.html
It uses the tested renderer with fixture profiles; no real generation occurs.
