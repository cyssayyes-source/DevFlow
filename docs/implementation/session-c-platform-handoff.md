# Platform Handoff To Tool Session T

Round 68, 2026-12-07. Source baseline: C67 `0e7271d`, A53 `3efa45d` and the
current [tool ownership plan](tool-session-plan.md). The user-created T session
now owns tools/, tests/tools/, runtime/ports/tools.py and tool-side MCP. C keeps
Windows workspace/execution, fixed Git profiles, their ports/platform tests,
desktop and the shared execution-consumer assertions. This handoff changes no
production interface, definition, grant or capability.

The C-owned platform paths were clean when inspected. T should consume these
existing APIs and request a precise owner change where a required capability is
missing. Tool implementation is no longer C-owned; the earlier C65 queue fix and
[C66 telemetry report](session-c-telemetry-handoff.md) remain historical evidence,
with subsequent tool Hook/queue changes now owned by T.

## Workspace Entry Points

[Workspace facts](../../backend/src/devflow/runtime/ports/workspace.py) and
[WindowsWorkspace](../../backend/src/devflow/infrastructure/workspace/windows.py)
provide the following current interfaces:

| Entry | Actual result and consumer boundary |
| --- | --- |
| `WindowsWorkspace(root, *, max_file_bytes=8*1024*1024, write_guard=None)` | Windows local-volume adapter; configured file limit is 1 byte through 64 MiB. Captures the original native root identity. Construction is not runtime authorization. |
| `inspect_file(relative_path)` | `FileObservation(snapshot, content)` with exact bytes/hash/size and root/parent/file identities. An absent leaf has `exists=False`, `identity=None`, `sha256=None`, `content=None`; absence is not an empty file. |
| `scandir(relative_directory='.')` | Context-managed `DirectoryScan`: bounded native enumeration pages and explicit `stat(name)` for one child. Iterator/stat reject after context exit. The caller still owns total entries/depth/time/output limits and access policy. |
| `stat(relative_path='.')` | Metadata from the opened handle; returns Python `os.stat_result`. Its device/inode representation must not be compared directly with native `FileIdentity` fields. |
| `locked_file(relative_path)` | Context-managed bounded immutable bytes while the original read/parent handles remain held. It does not grant another process a safe path or file handle. |
| `directory(relative_directory='.')` | Retains directory/ancestor handles and yields a `Path`. That string path is not a capability confining external child traversal; see the actual probe below. |
| `write_file(expected_snapshot, content)` | Guarded single-file mutation with current before-image/identity rechecks and after-image verification. `content=None` is deletion, not an empty write. `FileWriteResult` remains applied/not_applied/unknown. |

Paths use bounded slash-separated relative components, not Windows absolute
paths, traversal, alternate streams, device aliases, globs or backslashes.
Native child opens are relative to retained parent handles and reject reparse
traversal, unsupported aliases and hardlinks. `decode_text(bytes)` supports
strict UTF-8 and BOM-marked UTF-16 variants; it does not normalize original
bytes, newlines or BOM and rejects unsupported/binary text. New write/edit tools
must preserve their declared encoding policy and pass exact after-image bytes.

`WriteEvidenceGuard.verify(FileWritePlan)` is injected by the trusted runtime.
It must verify admission and committed journal/before-image evidence for that
exact plan. Tool arguments, an approval boolean or an artifact ID cannot replace
it. T should continue using A's PatchService/PreparedPatch integration rather
than constructing a permissive guard. Mutation uncertainty must remain unknown;
the adapter does not provide an all-files atomic patch or filesystem sandbox.

## Execution Entry Points

[Execution port](../../backend/src/devflow/runtime/ports/execution.py) and
[Windows backend](../../backend/src/devflow/infrastructure/execution/windows.py)
remain the foreground execution boundary. Use
`WindowsExecutionBackend(verify_reservation=..., environment_profiles=...)`;
the verifier checks the exact durable reservation before creation and before
resume. It must be bounded and cannot call back into the backend.

`prepare(...)` binds Run, Workspace, epoch, root identity, policy/environment
digests and required capabilities without executing repository code. The exact
`ExecutionSpec` and `ExecutionReservation` go to `start`; use
`execution_spec_digest(spec)` without rebuilding a partial digest. Arguments,
cwd, profile, timeout and output quota are part of that binding. Current limits
include at most 256 argv strings/30,000 total characters, timeout at most 3,600
seconds and combined output at most 1 MiB. The executable must be absolute .exe;
named shell hosts are explicitly refused. Profiles are main-owned allowlisted
environment mappings, not inherited arbitrary environment or tool-supplied keys.

Keep the returned full `ProcessIdentity` and original owner for
`stop/inspect/collect`; `stop_reservation` covers cancellation before a PID.
The concrete `wait` helper does not replace `collect` and retirement. Only
verified `tree_stopped` plus `writers_drained` establish local stop evidence.
Parent exit, integer PID, exit zero, HTTP abort or an abandoned waiter do not.
`dispose`/`close` must follow the original runtime cleanup and retained claims.
Only A's runtime can settle reservation/accounting or release a Run claim.

The actual capability probe in this round reported:

- Supported: process_tree, timeout, bounded_output, environment_allowlist.
- Unsupported: network_isolation, filesystem_isolation, memory_limit,
  cpu_limit, background, shell.

The backend therefore cannot complete background manage_process or an explicit
shell interpreter mode yet. A's resource ledger, B's graph gates and new C
platform evidence are prerequisites; changing the tool name grants none of them.
`ExecutionSpec` currently has no stdin or inherited-input-handle field.

C70's independent [PowerShell prototype](session-c-powershell-prototype.md)
now verifies the original Windows Job lifecycle with a fixed Windows PowerShell
5.1 profile and exact test-only admission. Production shell remains unsupported;
new catalog/approval binding and installed acceptance are separate owner work.

## Fixed Git Profile

[GitObserver](../../backend/src/devflow/infrastructure/workspace/git.py) takes
the workspace, a trusted absolute executable outside it, its SHA256 and an
injected supervised `GitCommand -> GitCommandResult` runner. There is no default
runner. The runner must use A's reservation and the original C Job ownership.
Its environment profile must equal `GIT_ENVIRONMENT` plus the backend's minimal
Windows environment.

`observe(kind, paths=(), max_output_bytes=...)` accepts status, diff_worktree,
diff_index and head. Paths are literal, at most 100 distinct filters; output is
1 byte through 1 MiB. The accepted binary version remains
`git version 2.53.0.windows.1`. Fixed flags disable external diff/textconv,
hooks, pager interaction, auto maintenance, submodule recursion and transport.
Unsupported metadata/configuration is refused. The result includes profile and
binary versions, HEAD, before/after index hashes, truncation and original output.
It does not initialize repositories or create authorization, journal or artifacts.

## Missing rg Boundary And Actual Probe

T's handoff requests a pinned supervised rg profile with authorized file scope.
No such profile or safe input-transfer capability exists in the current C code.
The generic foreground backend does not confine filesystem reads. Merely
enumerating permitted paths and passing them to rg cannot establish that it read
the same files later.

This round reused `ParentHandleTests` only in a private temporary fixture. While
`workspace.directory('parent')` retained its handles, the fixture changed that
directory into a reparse target containing a test-owned sentinel. A normal
`Path.read_bytes()` through the yielded path returned the outside sentinel;
`workspace.inspect_file('parent/probe.txt')` refused with PATH_LINK_UNSUPPORTED.
The original directory was restored and remained empty; the sentinel was
unchanged and all temporary files/handles were cleaned up. This was a Windows
path-consumer experiment, not an rg execution test or a new vulnerability in the
parent-relative adapter.

Before implementation, T/A/C must fix the exact regex/output/encoding semantics,
trusted rg binary/version/hash and authorized per-file source identity. C68
proposed bounded byte-input or trusted private-snapshot transfer tied to the
exact reservation. A raw path or `--no-follow` option cannot substitute for
that binding. Round 69 below also examines T's later retained-file alternative;
the empty-directory experiment alone does not disprove that alternative.
No new stdin field, shell fallback, tool schema or implicit
private staging authority is introduced by this handoff. The rg profile remains
an explicit open C dependency, not a completed grep_search implementation.

## Round 69: Retained Files And Unknown Stop

2026-12-07. T's uncommitted grep.py candidate now holds every selected file with
WindowsWorkspace.locked_file during its ForegroundProcessTool call. This is a
different boundary from C68's directory-only Path. The inspected candidate SHA256
was 164d0d7e599c9708464c855715ac0b0a65d3df0cf33eba98bc1e765b4f7cb112.
It is not a published tool or stable implementation for packaging.

Two permanent C platform tests in test_parent_handles.py distinguish the cases:

- An empty held directory can still become a junction; an ordinary Path read
  follows it, while the adapter refuses PATH_LINK_UNSUPPORTED.
- With an actual child file held open, Windows rejects setting that parent
  junction with ERROR_DIR_NOT_EMPTY (145). File write/delete/rename and parent/
  workspace rename also fail. Original bytes and FileSnapshot remain unchanged;
  after the scope exits, writing succeeds. This tests this local Windows volume,
  not all reparse types or all external-reader behavior.

The combined parent-handle and WindowsWorkspace suites passed all 20 cases in
0.864 seconds, no skips. The original C68 experiment is now a regression test.
Only the test helper's failed DeviceIoControl handling changed to raise WinError,
so a refused mutation can be asserted while successful setup retains cleanup.

A separate actual rg 15.2.0 probe used the installed immutable application binary
at C:/Program Files/WindowsApps/OpenAI.Codex_26.1201.5006.0_x64__2p2nqsd0c76g0/
app/resources/rg.exe, SHA256
784194b7182cc9e7300959a9739fc6b690948fcd117a460fa546a198ec49bdde.
WindowsExecutionBackend started it with one exact test-owned reservation and T's
fixed JSON/no-config/no-ignore/hidden/no-follow/no-mmap/default-engine/UTF-8/
single-thread/bounded-regex flags, explicit ./parent/probe.txt, literal needle and
one context line. The temporary file contained a UTF-8 BOM, Chinese text and CRLF.
The one match retained line 2 and its exact text; 1,069 output bytes contained
begin/context/match/context/end/summary. Exit was 0, active_processes was 0,
tree_stopped and writers_drained were true. The file remained locked through
collect; mutation succeeded only after release. Binary digest was unchanged;
backend, handles and temporary directory were closed and removal was asserted.
This is platform evidence, not a Gateway reservation, distribution dependency,
published rg profile or complete grep parser/regex acceptance.

The candidate still releases inputs too early on unknown stop. A temporary
component probe called its actual prepare/_run with WindowsWorkspace, injected
inventory/profile and a process outcome of unknown/EXECUTION_STOP_UNVERIFIED.
Writing the file inside the process callback failed as expected. After
GrepExecutionError escaped _parse, writing succeeded because _run's ExitStack had
closed the file handles. No rg or other child was launched in this fault probe;
it demonstrates lock lifetime, not an observed live-process data leak.

T/A must retain the exact input guards under the original execution owner until
tree_stopped and writers_drained are verified, including cancellation and late
collection after unknown. Returning an error or preserving raw ProcessFacts does
not retain these guards. Do not fix this by waiting without a bound or releasing
the runtime claim. Before enablement, the trusted binary binding and exact source
manifest must also survive prepare/start and remain bound to the reservation.
A bounded byte-input/private-snapshot design remains an alternative if this
retained-input lifecycle cannot be supplied. C introduced no new port or schema;
T's implementation remains read-only here and its integration is unfinished.

## Round 73: Live Job And Lost Start Receipt

2026-12-07. T's component revision is now stable at `2bb5e3c`. C consumes it
without modifying T sources, runtime authorization or the existing execution
profile. The five consumed Grep/process/directory/Windows execution/workspace
modules matched that commit before final verification. Grep source SHA256:
`4ae0e17945e7548267f01fc3f429427c48ea23662c439719f6a77d9b220d88fe`.
The actual executable remains the pinned rg 15.2.0 binary recorded in Round 69.

New `tests/execution/test_grep_lifetime.py` adds two platform consumers beyond
T's earlier post-completion unknown-fact injection. Both start the exact prepared
rg command through the original WindowsExecutionBackend and a test-owned exact
reservation. The original output-reader threads wait at a test barrier; the real
process can fill its pipes. Process creation, Job assignment, the second verifier,
thread resume and the actual rg command are unchanged.

- Observation failure plus unavailable immediate stop returns unknown while the
  original process HANDLE is unsignaled, creation FILETIME still matches, and
  the original Job has live processes.
- A wrapper loses the start receipt after the actual original start. The
  returned unknown facts have no ProcessIdentity. Late cleanup must find only
  the original reservation's retained Job; no PID lookup or new execution occurs.

In both cases, original file bytes remain locked against writing/deletion and
workspace rename after the tool error returns. Backend disposal and premature
input retirement refuse. Late cleanup verifies the original live identity,
terminates its original Job, then unblocks its original readers. Another barrier
holds collection after the process HANDLE is signaled and tree/writers are
stopped: the input locks remain held, and overlapping cleanup returns BUSY.
Only original bounded output collection releases them. Repeated stop is locally
idempotent, retirement empties the owner, backend disposal empties its process
records and the temporary directory is removed. Original call facts stay unknown;
late cleanup does not rerun rg or turn that call into a successful search.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.execution.test_grep_lifetime -v
```

The first two-case command failed in 1.397s because the test assumed exactly one
active Job process. The real Job reported two while the original root HANDLE
was still live. The live-phase assertion now requires that exact root HANDLE
and a nonempty Job. The final zero-process, drainage and lock-release assertions
were not relaxed. Both corrected cases passed in 1.331s without skips. Test
syntax and scoped whitespace checks passed. No test resources remain.

This closes the C69 component-lifetime counterexample against T's stable owner
with actual live-process evidence. It is not A's durable Gateway reservation,
capture/drain composition, a portable bundled rg profile or installed acceptance.
A must still retain this owner/backend through unknown, cancellation, fault,
capture and claim-release paths, persist late evidence before retirement, and
publish a new immutable tool binding. Existing T regex/parser matrices are reused;
this round does not rerun or extend those semantics. No production capability,
native catalog, desktop source or shared distribution changed.

## Existing Verification And Publication

Reuse [parent-handle evidence](session-c-workspace-handles.md),
[Git result validation](session-c-git-boundary.md),
[foreground/runtime consumers](session-c-execution-runtime.md) and
[native version impact](session-c-catalog-upgrade.md). The corresponding current
entry points are:

| Area | Existing tests |
| --- | --- |
| Files/encoding/guard/identity | `tests.workspace.test_windows_workspace`, `tests.workspace.test_parent_handles` |
| Fixed Git observation | `tests.workspace.test_git_observer`; T now owns tool-level `tests.tools.test_process` |
| Real Job/limits/identity/stop | `tests.execution.test_windows`, `tests.execution.test_supervisor_crash`, `tests.execution.test_contract_v2` |
| Shared backend substitution | `tests.adapter_contracts.test_execution_backend`, `test_runtime_execution`, `test_runtime_validation` |

ControlledExecutionBackend is a test double; it supplies no real process or
isolation evidence. The runtime suites use original A services and both stores,
but are not substitutes for installed active shutdown or fixed-build G3/T24.

This round ran the new path-consumer probe and actual capability construction;
it did not rerun historical suites or claim new platform acceptance. The final
check resolved all 16 documented methods and 11 local links, verified the absent
stdin field and repeated the path probe with explicit successful cleanup and
temporary-directory absence assertions. No model request, secret
lookup, SDK export, production data or external filesystem content was used.

A owns immutable catalog publication. Changes to implementation digest sources
require new definitions/versions; old references must remain readable and must
not silently execute new code. The stable native upgrade is `34c801f`
(read catalog 5, patch catalog 3, process catalog 2), while public capability
publication and T's independently named tools remain separate decisions. C's
desktop/actual platform integration, rg dependency, active shutdown, installation,
upgrade and remaining G3/G4/G5 responsibilities continue after this handoff.
