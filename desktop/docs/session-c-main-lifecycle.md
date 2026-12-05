# Main window lifecycle integration

Date: 2026-12-06 (Asia/Shanghai).

The real Electron main now launches ApplicationBackend from the fixed trusted
runtime layout, requires desktop-v2 owner-watch, and exposes only bounded
read-only lifecycle status to the original main frame. Status contains no token,
port, executable path or profile path. Run observation and control remain unbound
because the backend has not published those capabilities.

Window close and app quit share one native confirmation and one shutdown owner.
Returning before confirmation leaves the backend untouched. Once confirmed,
incomplete drainage keeps the desktop open; explicit retry retains the original
shutdown intent. Safe shutdown requires the authenticated safe DTO and the
original child exiting normally. HTTP failure alone never authorizes closing.

A separately observed original-process exit permits an explicit crash warning
and acknowledgement. This path retains unverified safety, creates no safe result,
does not settle claims, and requires reconciliation on restart. The process-exit
fact remains in the read-only status for diagnosis.

Validation commands:

```powershell
npm run build:desktop
node --test tests/managed-exit.test.mjs tests/run-observation.test.mjs
node tests/application-lifecycle.electron.mjs
```

The 25 focused tests pass. Actual Electron 45.6.1 passes installed owner-v2
startup, restricted status, return before cancellation, SQLite write-lock shutdown
failure, bounded waiting, explicit same-intent retry, restart and acknowledged
original-root crash exit. The startup assertion polls actual readiness rather
than assuming the first status read has completed the launch. Desktop and narrow
screenshots are retained under ignored output/playwright and visually reviewed.

The test uses the installed runtime whose exact Python/wheel/lock hashes are in
session-c-owner-v2.md; A subsequently committed the owner protocol as fd24c9a.
This is actual lifecycle integration, not evidence of active graph/tool drainage,
business Run controls, clean-machine installation or upgrade recovery.
