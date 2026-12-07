# C97 Package Integrity And Read-Only Startup

Date: 2026-12-08.

Installer preparation exposed a production startup defect: the isolated Python
identity probe used `-I`, which ignores `PYTHONDONTWRITEBYTECODE`. C95's exercised
package contains 21 extra standard-library `.pyc` files after startup. Existing
manifest checks verified declared files but did not reject additional files or
repeat the whole check after application exit.

The probe now uses `-I -B`. Its environment isolation and original executable,
identity, timeout, cancellation and child-exit checks remain unchanged. The normal
backend invocation already consumes `PYTHONDONTWRITEBYTECODE=1`. A real clean
Python copy reproduces the old behavior and confirms neither the fixed probe nor
the subsequent backend launch creates bytecode in the installation/application.

`scripts/verify-windows-package.mjs` verifies a complete format-1 application
directory: bounded strict JSON with unique keys, exact manifest identities,
Windows relative-path validation, duplicate/case aliases, no symbolic or hard
links, exact file inventory, sizes and SHA256, original runtime metadata and
interpreter hash. Optional expected payload SHA256 binds the caller's original
artifact. Every read checks original file metadata before/after; the manifest
is re-read at the end. Empty ordinary directories are allowed because format 1
inventories files only. Bounds are 30,000 files, 8 GiB total, 2 GiB per file,
64 directory levels and 60,000 actual entries.

This is a stable trusted-build input check, not a publisher signature or an
OS-held snapshot against an actively hostile filesystem writer. The existing
packager now calls it before publishing a finished directory. The packaged
Electron regression uses it before copying the package and after two original
process launches/managed exits, rejecting added runtime files as well as changes.

## Evidence

An independent Git index and `.local/c97-staged-source` exclude shared in-progress
backend/telemetry and superseded native-confirmation repairs. This directory has
node_modules and .venv junctions; never recursively delete through them.

The backend fixture is exactly C95's 6,984 manifest-listed backend files, each
checked against its original size and hash before copying to a new runtime.
Unlisted cache files were not copied. The original C95 application remains intact
with its failure evidence; no existing distribution is replaced or repaired.
The backend wheel remains `ee62c2233d7b7e29c18f0fcbdf2eeeaad973ae0573afc4bd8ed263baa5064333`;
this is not a rebuilt wheel of subsequent A/B work. Its lock matches the isolated
source, `3be50247ebd58918d7cb92fbf51784b3ff10bce36787a50a2d408f83d8f7a5a0`.

The old-code clean-interpreter regression failed in 10.593s, showing the added
cache files. The fixed case passed in 9.847s and 11.470s during the two affected
test attempts. Both attempts passed 20/21 cases (16.022s / 17.596s); the single
redirector fixture could not start because the isolated .venv junction was not
ready. Once runtime staging and its junction completed, that original remaining
case passed in 1.015s with no source change. All 21 distinct cases have passed,
without skips. Six new verifier tests also passed independently in 0.470s.

Full isolated desktop build passed: renderer/main/preload types, eight contract
bundles and model manifest. Vite's existing bundle-size warning remains.

The actual application-directory builder passed in 340.797s, including the new
complete-directory verification before publication. Artifact:

```text
.local/c97-staged-source/desktop/release/DevFlow-0.1.0-3d17c4d53cae-win32-x64/DevFlow.exe
7057 payload files, Electron 45.6.1, unsigned
payload_sha256=3d17c4d53cae0671b463b10d216cc396e93ab6b6ae2b33a68acad7fef7657ba1
python_sha256=1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db
```

The strengthened actual `packaged-application.electron.mjs` consumer passed in
127.142s, exit 0. It checks all payload bytes and ASAR contents, copies the actual
package into a path with spaces/Chinese characters, launches original main and
bundled Python under hostile Python/renderer environment values, checks assets
and single-instance rejection, and completes two launches/managed exits. The
final complete inventory verifies unchanged files and no new bytecode or other
files in the installation. Temporary application/profile copies are removed only
after the original processes exit. No test processes remain. This is actual
packaged metadata-mode startup, not active-Run safe exit or a clean machine.

## Failed Checks And Remaining Scope

The first C95 complete-directory verification failed in 12.911s because the
initial checker rejected legitimate empty Python directories. That assumption was
removed without changing the artifact. The next check failed in 11.585s on actual
unlisted bytecode; this rejection is intentional and led to the startup repair.

Installer tooling was inspected in an isolated `.local/c97-builder` (locked
electron-builder 26.18.0, install scripts disabled); no repository dependency,
installer configuration, registry, shortcut or user installation was changed.
Default per-user versus all-user installation was asked through the pending user
choice because the plan does not specify this policy. NSIS's default forced app
close and automatic old-version uninstall require explicit lifecycle integration;
they must not be inherited unchecked. No certificate or signing identity was used.

Actual installer/clean-machine/upgrade/restore and active-Agent shutdown remain
unverified. This round does not enable loop-only Send, semantic search or indexing.
No real credential, paid request or cross-chat message occurred. The full C goal
and G3/G4/G5 remain active.
