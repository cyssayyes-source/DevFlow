# C0/C1 Windows Workspace And Git Candidate

This directory is a C-owned G0 implementation candidate. It does not publish a
new wire contract or implement runtime admission, journal persistence, artifact
storage, approval, or an end-to-end tool chain. Frozen v1/v2 schemas are unchanged.

## Interfaces

- `WindowsWorkspace(root, max_file_bytes=8388608, write_guard=None)` binds the
  actual Windows volume/file identity of an existing ordinary directory.
- `inspect_file(relative_path)` returns `FileObservation(snapshot, content)`.
  `content` is original bytes or `None` for an absent target. Empty files and
  absent targets have distinct existence/hash evidence. These bytes are private
  adapter output; the runtime must authorize access and persist required raw
  evidence before creating display projections.
- `directory(relative_path=".")` is a context manager retaining directory handles.
  `locked_file(relative_path)` retains a file handle denying write/delete sharing.
- `write_file(expected_snapshot, after_bytes_or_none)` applies one create, modify,
  or delete. Missing `WriteEvidenceGuard` rejects the operation. Its trusted
  `verify(FileWritePlan)` implementation must verify the exact admitted call and
  persisted complete before-image/after-image/journal intent. It must raise when
  evidence is unavailable. No default, in-memory production guard is provided.
- Write results distinguish `applied`, `not_applied`, and `unknown`; they do not
  decide Run success. The runtime must persist the returned result before its
  next file step. An exception after mutation begins produces `unknown`.
- `GitObserver(workspace, executable=..., executable_sha256=..., runner=...)`
  supports only `status`, `diff_worktree`, `diff_index`, and `head`. It emits fixed
  `GitCommand` values. The injected runner must use the runtime's admitted call
  binding and the real `ExecutionBackend`, matching `GIT_ENVIRONMENT` to its
  named trusted environment profile. No runner or reservation is fabricated.
  `GitCommandResult` requires verified process-tree stop and drained writers.

The domain facts in `runtime/ports/workspace.py` contain only Python values and
protocols. They are candidate internal types, not replacements for the existing
serialized `FileObservation` or its mandatory persisted evidence references.

## Implemented Guarantees And Limits

Windows `CreateFileW` opens root/ancestor/parent directories without delete
sharing, and target files without write or delete sharing. Every path component
must have exact on-disk spelling. Reparse points, junctions, hard-linked targets,
ADS, device names, traversal and aliases are rejected. The write path rechecks
root, parent, target identity and original bytes after the evidence guard, then
writes through that same handle. UTF-8, UTF-8 BOM and BOM-marked UTF-16 are decoded
strictly. Unknown encodings and binary text are rejected for direct writes.

Modification writes in place under the Windows sharing restriction and flushes
the file before postcondition observation. It preserves file identity/ACL rather
than asserting rename is compare-and-swap. A crash or I/O failure can leave a
partial file; journal and original bytes are therefore mandatory. This does not
promise filesystem isolation, durable directory metadata after power loss, or
protection from a malicious same-user process or pre-existing writable mapping.
Create does not recursively create missing parents. No rollback is attempted.

Git accepts a deliberately restricted config subset through Python's structured
config parser; unfamiliar syntax, includes, fsmonitor, external diff, textconv,
pager, filters and unknown extensions fail closed before executing Git. The
repository config is held against writes for the observation. Linked Git dirs,
external alternates, shallow/partial clones, reparse points, hardlinks and
worktree config are unsupported. Worktree/metadata scanning is bounded to
100,000 entries and five seconds. Arbitrary concurrent repository mutation is
not an atomic snapshot; index changes are detected and reported, never reverted.

Global/system configs and inherited Git variables are excluded by the named
execution environment. Fixed flags disable optional locks, pager, external diff,
textconv, submodule recursion, auto maintenance and network protocols. Only
`git version 2.53.0.windows.1` is currently accepted. Executable SHA-256 must come
from trusted configuration and is rechecked. A new Git version requires tests
and an explicit profile update. UTF-8 output is required; invalid output is a
failure, not lossy replacement. Raw output still requires runtime redaction and
scope checks before display. No Git mutation or credentials are exposed.

## Evidence

Validation on 2026-12-05: Windows, Python 3.13.9, Git 2.53.0.windows.1. No new Python
dependency is required. All 19 tests passed without skips. Tests use temporary
repositories and dummy marker data.

```powershell
$env:PYTHONPATH = 'backend/src'
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/workspace -v
```

The suite covers original BOM/newline bytes, empty-file versus absent
preconditions, create/modify/delete, same-content identity replacement, a change
inside the evidence guard, unavailable evidence, parent replacement, sharing
locks, hardlink/junction/ADS/traversal rejection, file-size failure cleanup,
dirty staged/unstaged/untracked preservation, all four Git queries, malicious
fsmonitor/external diff/textconv/pager/include/filter configs, inherited Git
configuration, external metadata, unverified stop, executable changes and
worktree junction rejection. Git commands in these tests run through real
Windows Job Objects with a controlled test-only reservation verifier.

A's actual journal/artifact/admission integration, sensitive-read authorization,
full T09/T10/T11/T24 runtime matrix and production bootstrap are still pending.
