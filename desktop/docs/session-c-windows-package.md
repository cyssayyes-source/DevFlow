# Windows application directory build

Date: 2026-12-06 (America/Los_Angeles).

The package builder uses pinned @electron/packager 20.3.1 and locked Electron
45.6.1. It accepts only Windows x64, rebuilds desktop contracts/TypeScript/assets,
installs only locked production dependencies with scripts disabled, and stages
only dist/package metadata plus the fixed private backend runtime. Repository
source, tests, arbitrary environment files and user data are not package inputs.
The private runtime remains outside ASAR at resources/backend-runtime; renderer
assets and main/preload live inside resources/app.asar.

```powershell
node scripts/stage-backend.mjs --replace
npm run package:win
node tests/packaged-application.electron.mjs <generated-directory>
```

The runtime manifest must match the current uv.lock and interpreter hash before
packaging. Electron archives are checked against the official checksums included
in the locked npm package. A matching cache archive may be reused after hashing;
otherwise the official packager downloader verifies the same checksums. A prior
network reset was not bypassed by disabling verification. The first packaging
attempt also exposed mandatory Windows company metadata; the unsigned build uses
the existing DevFlow project name without claiming a signing identity.

The output directory is version/hash named and existing packages are never
overwritten. package-manifest.json records every payload file's size/SHA256,
the aggregate payload digest, Electron archive hash, npm lock hash and backend
Python/wheel/uv.lock hashes. Staging and output directories are ignored by Git;
cleanup is confined to the builder's verified temporary directory.

This is an unsigned unpacked Windows application, not an installer or a signed
release. The signing identity, installer/update policy, A7 migration/backup
coordination, clean Windows machine test and active Run safe-exit acceptance
remain separate gates. A fresh user profile and a relocated application folder
on the development machine are not a clean-machine validation.

Verified artifact: `release/DevFlow-0.1.0-78dbe0ba6c72-win32-x64/DevFlow.exe`.
All 6,796 payload files passed size/hash verification. Aggregate payload SHA256:
`78dbe0ba6c72ac5b0bc0b4fab5f7e211ddcf34f20473c453720d1f95800acf9f`.
Backend wheel SHA256:
`5e3c468ffa6ca4ebe1c0a32e4d491b2ed3d5fdf17477acef9e7459a80fd6b940`.
Backend uv.lock SHA256:
`0bd32e1a77188bcb0e69143d6b248375b6d88c4d33bcc852851751e9d08c1f8c`.
The wheel captures the shared working tree at staging time, before A's subsequent
run.observe publication. It must not be described as a package of later commits.

Actual packaged Electron passed ASAR input checks, a copied installation path
containing spaces and Chinese characters, a fresh separate profile, private
Python executable selection, hostile PYTHONHOME/PYTHONPATH isolation, bundled
renderer assets, single-instance rejection, managed exit and same-profile restart.
The first ASAR test expected POSIX separators; the test now normalizes the library's
Windows path output before checking entries. No product workaround was needed.
