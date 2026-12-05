# Actual backend consumer check

Date: 2026-12-06. This checks the C launcher against A's real wheel/CLI and
lifecycle HTTP server. It does not replace the business Run integration gates.

From desktop, after building Electron:

```powershell
node tests/backend-bootstrap.integration.mjs
# Only when the local uv cache lacks locked platform wheels:
node tests/backend-bootstrap.integration.mjs --download-dependencies
```

The check requires Windows, uv and the repository .venv interpreter. It resolves
the actual CPython executable, exports the locked agent dependencies with hashes,
builds the project wheel and installs both into a new temporary application
directory. OwnedBackend then starts that application with the production fixed
`-m devflow --desktop --data-dir` command. There is no sys.path/PYTHONPATH shim,
replacement devflow module, alternate startup body or simulated HTTP server.
The application imports its packaged migrations and contracts from the wheel.

Verified on the current shared implementation:

- The private pipe yields one authenticated Listening frame and EOF while HTTP
  stays alive; readiness comes from the actual lease/storage/supervisor startup.
- A nonexistent Run projection returns the validated NOT_FOUND error.
- A second backend for the same data directory exits without claiming ownership;
  the original instance continues answering readiness.
- Managed shutdown supplies the complete safe evidence before normal root exit.
  The root observation independently retains runtimeSafety=unverified.
- Restart retains the same data directory and creates a new authenticated instance.
  Requiring the unimplemented run.control capability keeps admission closed;
  the lifecycle shutdown channel remains usable.
- Every launched child exits and its temporary application/data directory is
  removed. Cleanup failure retains the directory and fails the check.

First execution found missing cached binary wheels. The explicit download mode
fetched only lock-selected dependencies with --require-hashes and passed:

- Project wheel SHA256: 283714994e9de766724707d1b133f744d231aa6d0d9e3085a6dafb900c1142f0
- uv.lock SHA256: c20d9ced8d78a2238e581d51afbe59b812f10e63e6643c65168d5904e0d9b4d9

A's CLI/bootstrap files were present but not yet committed during this run.
This is consumer evidence for that working snapshot, not a release-artifact
attestation. The test prints hashes for each future run. Actual workspace/Run
HTTP/SSE, active execution cancellation, app close, installation and upgrade
recovery remain separate acceptance requirements.
