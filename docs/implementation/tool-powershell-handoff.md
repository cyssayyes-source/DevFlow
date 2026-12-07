# PowerShell priority and exact platform boundary

Date: 2026-12-07. The user explicitly selected Windows PowerShell 5.1 as the first
production interpreter and confirmed original-script/actual-exit-code semantics.
This selection is not authority to bypass the existing backend capability gate.

## Existing tool implementation

`tools/process.py:ShellProfile` already binds interpreter, exact version,
absolute executable and SHA-256. Its argv is exactly executable, `-NoLogo`,
`-NoProfile`, `-NonInteractive`, `-Command`, original command_text. Text is one
unmodified argument, not tokenized, expanded or wrapped in a second shell.
`ExecuteShellTool(ForegroundProcessTool(backend, shell_profiles=(profile,)))`
uses that implementation and the original committed ExecutionReservation.

Developer probes on this Windows host confirmed:

| Interpreter | Exact observed version | Executable SHA-256 |
| --- | --- | --- |
| Windows PowerShell | 5.1.26100.9818 | d8f182560210d43baaf767d482ad1dc1207372522e91413b9d5e515a875e552d |
| PowerShell Core | 7.7.0 | f2833e07a5a7d59153ffc63db83bd6b62f6c63ffd8b5b5099a2feadf6b605336 |

Windows PowerShell is `C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`.
Core is the bundled `dependencies/native/powershell/pwsh.exe` beneath the current
Codex primary runtime installation. These are development observations, not
portable product defaults or proof of supervised tool execution.

## Minimal C capability proposal

`infrastructure/execution/windows.py:WindowsExecutionBackend.capabilities()`
currently lists shell as unsupported; `_validate()` explicitly rejects both
PowerShell executable names. T preserves both gates.

C must add an explicit immutable trusted interpreter profile capability, rather
than allowing every command interpreter. Its profile needs exact canonical path,
verified version, executable digest and fixed flag sequence, included in the
environment digest. Missing/unverified profile continues to reject shell.
Before creation and resume, verify the selected executable/profile and exact
`-NoLogo -NoProfile -NonInteractive -Command <original text>` spec. Retain original
binary/path identity guards and existing Job/reader ownership through verified
stop; rejection or unknown cannot release live work. No default PATH resolution,
ExecutionPolicy override, interactive input or profile loading is requested.

Acceptance must run actual PowerShell success/nonzero/script exception, quotes,
Unicode, native child commands, timeout, cancellation, output flood, changed
binary/version/flags and forged reservation through the real Windows backend.
Define exit semantics explicitly: a script error or failing native child must
not be represented as a passed test merely because the interpreter exits zero.
Do not alter original command text after approval to inject error-handling code.

## C70/C71 evidence consumed by T

[C's independent experiment](session-c-powershell-prototype.md) now records twelve
actual pinned Windows PowerShell 5.1/Job cases in 5.359 seconds without skips.
It covers the original supervised root shell and children, exact reservations,
stop/collection, timeout, cancellation, output caps and script/native status.
This uses a test-owned admission override and is not the production backend or
A's journal/Gateway acceptance. The production shell refusal remains unchanged.
PowerShell 7's guarded WindowsApps path was refused before launch; it is not a
passing or skipped platform result and is outside the first-version priority.

T independently consumed the unchanged experiment after the user's version and
exit-semantics choices. All twelve cases passed in 13.502s, no skips (14.234s
including native version verification), with the exact executable/version/hash
above and original retained binary identity. This verifies C's experiment as a
consumer; its test-owned admission still does not establish a production shell
or a new execute_shell Gateway binding.

C71 found that native executable invocation needs an explicit fixed
`PATHEXT=.EXE` in its independently versioned environment. The original minimal.v1
profile lacks it and must not be silently reinterpreted. A/C must publish a new
environment digest/profile for this behavior. No PATH lookup or inherited
extension list is requested. The observed default console encoding is CP936,
so raw stdout/stderr must remain intact and UTF-8 replacement text must not be
presented as a lossless original. Existing ProcessFacts retains raw bytes and
labels its optional projection `utf-8-replacement`.

The user's chosen behavior preserves the exact script. `exit 7` and a terminating
error retain their actual nonzero interpreter status; nonterminating errors or
a failed native command followed by successful output can leave interpreter
status zero. Tool/process success means the verified interpreter exited zero,
not that every statement or test passed. Machine validation remains a separate
trusted producer. No strict-mode/error-action/encoding/exit suffix is inserted
after approval; an explicit `exit $LASTEXITCODE` remains part of a separately
requested original script.

## A consumption

Publish an independent execute_shell definition and trusted PowerShell profile,
initially disabled. The new preflight must preserve command mode, interpreter,
version and original text in call/approval/manifest; its exact prepared spec is
the process journal's reservation input. Existing ProcessJournal only validates
direct execute_process and needs an explicit new binding, not a string alias.
No changes to original native process versions or approvals are requested.

Until C's production capability and A's binding are consumed, direct foreground
argv is the only production platform mode. Background remains gated by the resource
ledger and graph protocol. This is an open delivery dependency, not a completed
PowerShell implementation claim.
