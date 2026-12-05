# Trusted backend layout and application owner

Date: 2026-12-06. These C6 components are verified but are not enabled by product
main yet. Desktop-v2 owner-liveness consumption and installed crash checks now
pass; the native main close/start flow is next. Staging produces no signed installer.

```powershell
node scripts/stage-backend.mjs
# Rebuild an existing owned runtime after closing DevFlow:
node scripts/stage-backend.mjs --replace
# Explicitly permit downloads of hash-locked dependencies when the cache is cold:
node scripts/stage-backend.mjs --download-dependencies --replace
npm run build:desktop
node tests/application-backend.integration.mjs
```

The builder relocates the real repository CPython runtime, excludes user packages
and bytecode caches, and installs the project wheel plus uv.lock dependencies in
`.backend-runtime/application`. Runtime paths are fixed: `python/python.exe`,
`application`, and `build.json`. It never edits the repository Python environment
or user data. An existing target requires explicit --replace and a valid ownership
marker; a fully prepared sibling replaces it, retaining the old target if publish
fails. Generated runtime/staging directories are locally ignored.

The manifest records interpreter, wheel and lock hashes. It is build provenance,
not a signature or protection against a compromised trusted installation.
ApplicationBackend takes only main-selected absolute install/data directories,
checks the bounded marker and interpreter hash, and uses OwnedBackend's verified
fixed command. Renderer cannot set any of these paths or launch a backend.
PYTHONNOUSERSITE and PYTHONDONTWRITEBYTECODE are fixed by main; arbitrary inherited
Python startup configuration remains excluded.

ApplicationBackend exposes coalesced read-only readiness and a main-only
cancelAndExit method. Native UI confirmation must precede that method. One
request ID survives unknown results and explicit retries. Each explicit retry
resends the same intent, allowing runtime to retry a failed drain; polls within
an attempt are read-only. The deadline bounds a wait attempt, retains incomplete
drain facts and never fabricates safety. Success requires validated complete
shutdown evidence and normal exit of the retained child. There is no forced-kill
escape path for an established backend.

Verified with the relocated interpreter and actual installed A entry:
duplicate start/stop calls coalesce, actual readiness is consumed, missing/invalid
installations fail closed, and an actual SQLite write lock prevents safe exit.
After the bounded wait reports incomplete drainage, releasing the lock and
explicitly retrying reaches safe evidence and child exit. Temporary data and all
test processes are cleaned.

Latest verified staged build:

- Python SHA256: 1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db
- Wheel SHA256: 982f42650a070987db21ea8307c3f748c9fbbcaf37108a556106f77ee4ff8526
- uv.lock SHA256: c20d9ced8d78a2238e581d51afbe59b812f10e63e6643c65168d5904e0d9b4d9

Desktop build and 35 launcher/lifecycle tests passed after disabling user-site
loading. A's event/question changes were annotation-only; the regenerated frozen
bundle changes only their two source hashes, and all 20 codec/parity tests pass.
Main window close UI, default startup and installed upgrade recovery are still
gated. Run API capability names will come from A when those routes are implemented.
See session-c-owner-v2.md for the v2 handshake, fourth-pipe lifetime, actual owner
EOF/payload/crash tests and this build's shared-working-tree limitation.
