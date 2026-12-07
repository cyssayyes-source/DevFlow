# Directory and Ripgrep tool handoff

Date: 2026-12-07. T-owned component candidates; no production catalog or frozen
contract was changed. No commit was created by the subtask.

## Entry points and independent contracts

- `tools/directory_search.py`: `DirectorySearchTools` incrementally reuses
  `ReadOnlyTools`' authorization, native observation, limit and authenticated
  cursor helpers. `list_directory(arguments)` and `glob_search(arguments)`
  return `NativeObservation` for runtime-owned artifact publication.
- `tools/directory-search-v1.json`: independent bounded input/output schemas;
  `directory_search_schemas(operation)` returns each exact pair. This is a
  proposal, not a published shared contract or replacement for list_files.
- `tools/grep.py`: `GrepSearchTool.prepare(arguments, ExecutionWorkspace,
  call_id=..., reservation_id=...)` returns `PreparedGrep(spec, manifest)`.
  Runtime must persist/hash the manifest before authorization and reserve its
  exact ExecutionSpec via the existing Gateway/process reservation path.
- `execute(prepared, reservation, ExecutionControl)` uses the existing
  `ForegroundProcessTool` and C's Windows backend. `GrepResult` returns the
  native observation plus original `ProcessFacts`; raw bytes must be published
  as restricted evidence by A. `GrepExecutionError.facts` retains original stop,
  stdout/stderr and unknown evidence on errors and must also be persisted.
- Construction now requires `GrepSearchTool(..., input_owner=GrepInputOwner())`.
  A must retain that exact input owner with the original execution backend;
  error/fact persistence alone does not retain native file guards.
- `tools/grep-v1.json` and `grep_schemas()` define independent input/output
  proposals. No shell, direct subprocess or permissive reservation factory exists.

## Fixed Glob Profile

The exact tested dependency is `pathspec==1.1.1`, installed in the root `.venv`
as a transitive development package. A must add/verify the direct dependency and
lock before production enablement. Missing/wrong versions fail with
`EXECUTION_CAPABILITY_UNAVAILABLE`; no fallback matcher is supplied.

Profile: `pathspec-gitignore-basic-1.1.1-case-sensitive-hidden-v1`, using
`PathSpec.from_lines("gitignore", patterns)`. Pattern matching is case-sensitive
on Windows, paths use '/', hidden names are included and repository .gitignore
is not read. Only the trusted invocation access guard excludes entries.
Patterns are file selectors relative to scope, with Git-style basename rules;
`**/*.py` matches root and descendant Python files. Negative/comment/absolute
patterns, backslashes, empty/dot/parent segments, trailing '/' and multiline/NUL
input are rejected. There are at most 16 patterns of 128 characters, at most 16
wildcard tokens, one recursive '**' segment and one '*' in each other segment.
The latter limits avoid pathological backtracking in the library's Python regex
backend. Braces/extglob are not enabled. This profile must be included in the
definition, description, permission/effect profile and implementation digest.

Depth one lists immediate entries. Every page includes explicit excluded/depth
coverage. Cursors are instance-bound, HMAC protected and fixed to operation,
query, depth and visible inventory. Reuse the same trusted instance for paging
or move its cursor-key lifetime into A's explicitly versioned catalog service.
No cursor permits reading content or expanding an existing authorization.

## Fixed Ripgrep Profile

Actual platform binary tested: Ripgrep 15.2.0, available at
`C:/Program Files/WindowsApps/OpenAI.Codex_26.1201.5006.0_x64__2p2nqsd0c76g0/app/resources/rg.exe`.
SHA-256: `784194b7182cc9e7300959a9739fc6b690948fcd117a460fa546a198ec49bdde`.
This development binary location is evidence, not a portable production default.
A/C must publish an explicit trusted absolute binary/version/digest binding.
`RipgrepProfile` rechecks its digest and regular non-reparse file before use.

Profile: `ripgrep-15.2.0-rust-utf8-explicit-files-v1`. The child receives fixed
JSON/no-config/no-ignore/hidden/no-follow/no-mmap/default Rust engine/UTF-8/
one-thread/sorted-path arguments, 1 MiB regex/DFA limits, fixed context/case mode,
optional fixed-strings, then `--`, the exact pattern and explicit './path' operands.
No user flags, PCRE2, preprocessor, shell expansion or unbounded directory walk
is passed to the child. C's existing `minimal.v1` environment removes rg config
environment injection; no backend/profile source change was needed.

Before execution, authorized files are enumerated again and rechecked against
the prepared manifest. C's `WindowsWorkspace.locked_file` holds every selected
file and its ancestor handles against writes/deletion throughout actual execution.
Bounds: 128 files, 1 MiB/file, 16 MiB total, 65536 bytes/line, 50000 newline bytes
per file, 200000 total lines, 30 seconds, 1 MiB process output and 30000 argv
characters. Unsupported encoding, binary/NUL and over-limit sources fail before
launch. Only UTF-8/UTF-8 BOM is supported; UTF-16 is explicitly rejected.

Exit 1 with a valid summary and no matches is successful empty search. Syntax,
partial scan/stderr, malformed output, output flood or unknown stop is not empty
success. Match paths/line text bind to original locked file hashes. Context is
bounded before/after each selected match. All output and parsing run in an owned
worker; cancellation signals stop and drains the original worker before returning.
Unknown stop retains native guards in the required input owner after return.
Empty authorized inventories launch no process and say so in evidence.

## Unknown Stop Ownership Revision

C69's platform handoff reproduced that the initial candidate's ExitStack closed
input handles after an unknown process result. This revision replaces that scope
with explicit bounded `GrepInputOwner` ownership registered before dispatch.
The same C read/ancestor handles remain held after an error, timeout, cancellation
or unexpected exception unless original tree stop and writer drainage are verified.
Normal verified completions and failures before dispatch release their guards.

The owner defaults to 16 records and 64 MiB of retained input; both are explicitly
bounded constructor limits. Capacity is checked before acquiring native guards
or dispatching another process. Records are bound to exact Run/Workspace/epoch,
call/reservation, full spec digest and manifest digest. Prepared manifests now
also bind the trusted binary profile, and source entries are structurally checked
before any dispatch. These are component identities, not new business resources
or an alternative authorization ledger.

Owner interfaces for A's trusted execution lifecycle:

- `pending()` returns bounded local `GrepInputState` snapshots, including active
  preparing/executing records. `query(GrepInputRef)` verifies the exact reference.
- `GrepExecutionError.retained_inputs` identifies guards retained after unknown.
  The error still contains original `ProcessFacts`; an unexpected post-dispatch
  exception produces conservative unknown facts and keeps the guards as well.
- `stop_once(ref)` performs one original backend stop/stop_reservation and collect
  attempt, without polling or auto-replay. C caps its internal stop wait at 10s;
  the caller must use its existing retained cleanup worker. Active/concurrent
  cleanup is refused immediately. Missing identity/None, foreign identity,
  undrained writers, stop error or failed collection leave the guards retained.
- Only verified same-process stop plus collected original output transitions to
  released. Repeated cleanup of a released record makes no backend call.
- `retire(ref)` removes only a released record after A persists late evidence.
  There is no force-release flag, destructor cleanup, arbitrary PID input or
  implicit retirement of unknown guards.

Exact A consumption points: retain the owner in `runtime/execution_owner.py`;
include pending guards in its existing capture/drain and claim-release barriers
in `runtime/capture.py`; map original facts plus retained reference in the
ToolGateway/process adapter's unknown branch (`runtime/tools.py`/`processes.py`).
Cancellation, deadline and storage-failure cleanup must retain owner/backend and
invoke `stop_once` through A's trusted lifecycle, without waiting for another
model call. Do not dispose the backend, drop its original owner, release the Run
claim or permit ordinary tools while retained inputs remain unresolved. Persist
late output/stop evidence before `retire`, preserving the original unknown call;
cleanup never reruns rg or changes an unknown tool into a replayed success.
No C/A runtime path is modified by this subtask. An identity-less None result
remains unresolved until C supplies exact original stop/never-started evidence;
the tool does not infer stopped from absence. Restart/capture and actual Gateway
consumption remain owner gates, not claims made by these component tests.

`list_directory` and `glob_search` also canonicalize independent parameter
snapshots at entry, before any guard/checkpoint callback. Mutating the caller's
scope, depth, limit, cursor or nested pattern list cannot change the validated
operation or output binding.

## Verification

Commands run from the repository root with the existing Python 3.12 environment:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.tools.test_directory_search tests.tools.test_grep -v
.\.venv\Scripts\python.exe -m mypy --strict --follow-imports=normal backend/src/devflow/tools/directory_search.py backend/src/devflow/tools/grep.py
```

20 new real Windows cases passed without skips in 3.978 seconds. They cover
depth/pages/cursor tampering, hidden/case/ignore/scope matching, permission
exclusion, junction/hardlink non-following, bounded patterns, actual rg regex and
literal option-like patterns, Unicode/CRLF and original hashes, exit 1 versus
regex exit 2, exact-file write locks, changed files/specs, output flood,
cancellation and deadline with original stopped/writer-drained process evidence,
malformed/foreign-path/wrong-line/missing-summary output, and empty inventories.
Strict mypy passed both production modules. The initial directory fixture
incorrectly treated list permission checks as actual traversal; it was corrected
to assert actual scandir calls. The first candidate used pathspec's deprecated
gitwildmatch alias; the final tested profile uses its supported gitignore factory.
The final combined regression also ran the existing `test_readonly` and
`test_process` suites with these two new suites: 49 tests passed without skips
in 11.168 seconds. Final strict mypy passed both files again; scoped diff checks
reported no whitespace errors.

After C69/root review, 28 directory/Grep cases passed without skips in 3.798s;
strict mypy passed both modules. The eight added cases include two mutable-input
callback probes and six retained-owner probes: unknown locks remain held across
stop/collect faults and foreign/undrained observations, owner capacity blocks
another start, unexpected dispatch failures retain input, active cleanup returns
bounded BUSY, and cancelled unknown execution retains guards until original late
stop/collection. All fault cases used actual Windows file handles and real
supervised rg records; original unknown evidence was injected conservatively.
The combined old read/process plus revised directory/Grep regression passed
57 tests in 8.274s without skips. A final additional original-owner replacement
counterexample passed with all 29 directory/Grep cases in 4.276s; both production
modules passed strict mypy again. Execution captures the exact input owner and
process before callbacks, so replacing a configured owner cannot move retained
guards away from the original owner.

Final review adds original collection failure with an already verified stopped
observation: `outcome=unknown` still retains the original inputs, and `stop_once`
must obtain and preserve the original bounded output before release/retirement.
Directory/Grep integer fields also reject integral floats before enumeration or
dispatch. The final 32 directory/Grep cases passed as part of the 86-case affected
component run in 14.356s, without skips; all cases use the original Windows
workspace/process boundaries, with explicitly injected fault responses.

## Remaining Owner Work

A must publish the independent contract, bind exact implementation/schema/profile
digests, install initially disabled definitions, persist preflight artifacts,
normalize trusted scope/guards, consume the original reservation and publish raw
and redacted results in ToolGateway. B must consume only the fixed Run catalog
and model-step exposure; it needs no tool-name branch. C/A must supply the
portable pinned rg profile and verify the dependency in the shipped package.
G3 and actual custom-graph/Gateway acceptance are pending. Component tests do not
constitute those gates or production enablement.
Directory/glob handlers must use the existing retained worker dispatch pattern
with the invocation's thread-safe checkpoint; these synchronous observation
methods are not an instruction to run file scans on the control event loop.
