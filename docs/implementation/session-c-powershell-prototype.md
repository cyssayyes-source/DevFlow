# PowerShell Platform Prototype

2026-12-07. C70, explicitly scoped by A to an independent platform experiment.
No production adapter, native catalog definition, implementation digest source,
frozen schema, renderer, capability declaration or installed package changed.

## Executable Experiment

[powershell_profile_experiment.py](../../tests/execution/powershell_profile_experiment.py)
is an opt-in test module, outside default test discovery. It requires an explicit
absolute executable, expected runtime version and SHA256. There is no executable
discovery, implicit profile, renderer input or production constructor here.

The harness subclasses WindowsExecutionBackend only to replace its otherwise
shell-refusing command admission with an exact test-owned spec/reservation table.
It does not bypass validation in the production class or substitute another
executable after authorization. Start, suspended creation, Job assignment,
second reservation verification, resume, output readers, timeout, stop, collect
and dispose are the original implementation. The actual process root is the
selected PowerShell executable, not a Python process launching it as a child.
The prototype has its own backend ID and includes the fixed profile in its
environment digest. Its in-memory test reservation is not A's durable Gateway
reservation, approval, generation grant or business retirement evidence.

The binary guard retains the ancestor directory handles and an actual read handle
with write/delete sharing denied throughout the version probe and test suite.
It checks the original handle's type, exact file name, bounded bytes and digest.
System-installed interpreters may be hard-linked: this experiment allows and
records those links because all aliases share the same deny-write/delete handle.
It does not relax WindowsWorkspace's policy for repository files. The runtime
version is queried under the original Job before any test commands run.

Only fixed -NoLogo/-NoProfile/-NonInteractive/-Command argv is constructed, with
the exact command text as the final argument. The test-owned admission permits
only registered complete specs and original reservations; changes to commands,
cwd or output quota fail before creation. The normal backend still rejects shell
and the prototype with no explicit profile also refuses. This is controlled-local
execution, not filesystem/network isolation or a safe shell language.

## Actual Results

Windows PowerShell passed with this explicit binding:

- Executable: C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe.
- Runtime: 5.1.26100.9818.
- SHA256: d8f182560210d43baaf767d482ad1dc1207372522e91413b9d5e515a875e552d.
- Opened file identity: volume 3866185688, file ID 1125899908190181, two links.

```powershell
$env:PYTHONPATH = 'backend/src;.'
.\.venv\Scripts\python.exe -m tests.execution.powershell_profile_experiment --executable C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe --version 5.1.26100.9818 --sha256 d8f182560210d43baaf767d482ad1dc1207372522e91413b9d5e515a875e552d
```

The initial nine cases passed in 3.139 seconds. After adding the wrong-binary-digest
refusal, the final ten passed in 2.718 seconds, with no skips (3.031 seconds
including the native version probe). They verify:

- Default production refusal, missing explicit profile and wrong digest refusal.
- Exact command/cwd/quota binding and consumed reservation replay refusal.
- Revocation while suspended and failed Job assignment, both without script writes.
- Exact quotes, shell operators, backslashes and Chinese UTF-8 output.
- No inherited fake secret; Read-Host fails under NonInteractive without timeout.
- Combined stdout/stderr cap, continued draining, timeout and original stop facts.
- The root shell exits while a child remains: tree stop/dispose remain unavailable;
  cancellation signals the original child's retained HANDLE and drains writers.
- Unknown Job observation cannot be collected as a successful stopped result.

The child test uses Start-Process -NoNewWindow and retains the child's actual
process handle and creation time. PID absence alone is not used as stop evidence.
All test-owned Jobs, handles, reader threads and temporary roots were cleaned up.

The additional PowerShell 7 attempt was refused before the prototype version
probe or suite launched. The installed runtime is 7.7.0 at
C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1205-35-0_26.1205.35.0_x64__3k8sg7r9htsxt/dependencies/native/powershell/pwsh.exe,
SHA256 f2833e07a5a7d59153ffc63db83bd6b62f6c63ffd8b5b5099a2feadf6b605336,
also with two file links. A preceding standalone read-only version command
identified it; that command was not platform acceptance. The full prototype
failed with FILE_ACCESS_CONFLICT; a follow-up read-only diagnostic localized
the refusal to opening C:/Program Files/WindowsApps with the retained-directory
access/sharing requirements. This failed attempt is not a passing or skipped
PowerShell 7 suite. No ACL, privilege, path guard or production policy was changed.

## Production Handoff

A/T/C must publish a separate fixed interpreter/profile and new immutable tool
definition with exact approval binding before enabling shell. Existing
native.execute_process definitions remain direct-only and unchanged. An arbitrary
argv or renderer-selected path cannot opt into the experimental override.

Production work still needs a supported installation/profile provisioning path,
the agreed binary/dependency trust boundary and lifetime, normal Gateway and
physical launch binding, real approval and cancellation consumers, source digest
publication, packaging and installed acceptance. These two observed binaries and
their local paths are evidence, not portable shipping defaults. The executable
hash and queried runtime version do not attest all PowerShell modules or .NET/OS
dependencies; this prototype does not claim a hermetic interpreter environment.

The current production adapter still reports shell unsupported. This closes only
the authorized platform prototype; it does not complete execute_shell, G3/G4/G5,
active installed shutdown or the overall C goal. T coordinates through this
shared report; no cross-chat message was sent to T.

## Round 71: Native Exit And Encoding Semantics

T's later tool-powershell-handoff.md explicitly requires native-child failures
and script errors to retain their actual meaning. The C70 cases did not prove
ordinary native-command output/exit propagation. New real probes on the same
pinned Windows PowerShell found that minimal.v1 lacks PATHEXT: an absolute Python
invocation did not supply its expected stdout or LASTEXITCODE, and the shell
returned 0. The same command with only PATHEXT=.EXE added returned the expected
output and native status. This is a missing prerequisite for the proposed
PowerShell environment, not evidence that the default shell capability is ready.

The independent experiment now accepts only the fixed optional .EXE extension
profile. It lives under powershell_exe_probe.v1, participates in the environment
digest, and is selected explicitly in the prepared spec. The original minimal.v1
dictionary and production environment allowlist remain unchanged. There is no
PATH lookup, inherited PATHEXT, arbitrary extension list or new backend API.

Actual outcomes with the pinned interpreter and original Job lifecycle:

| Exact script behavior | Interpreter exit | Captured facts |
| --- | --- | --- |
| exit 7 | 7 | No stdout/stderr |
| throw a fixed test error | 1 | Original stderr |
| Write-Error, then successful Console.Write | 0 | Original stderr plus later stdout |
| Python exits 7, as last command, with .EXE profile | 1 | Original Python stdout |
| Python exits 7, then successful Console.Write | 0 | Python stdout and LASTEXITCODE=7 |
| Python exits 7, then explicit exit LASTEXITCODE | 7 | Original Python stdout |

Each script is submitted unchanged. The last row is a distinct explicitly
requested script, not an error-handling suffix inserted after approval. A process
exit of 0 can establish only that interpreter's observed exit status. It cannot
establish that every statement/native command succeeded or that validation passed.
Raw stderr/stdout must remain separate evidence; absence of stderr is not a proof
of success either. Machine validation still needs the original trusted producer.

A separate encoding probe observed Console.OutputEncoding.CodePage=936 and raw
Chinese bytes d6d0cec4 in the default profile. They are not UTF-8. C70's Unicode
case explicitly selected UTF-8 inside its originally authorized command; it did
not prove default UTF-8 output. Preserve raw bytes and truthful decoding metadata;
do not silently prepend encoding changes to approved command text. Locale and
native-child encoding remain production-profile design/acceptance work.

The final complete experiment passed all 12 cases in 5.359 seconds, no skips
(5.656 seconds including the native version probe). Two new cases cover the
seven script/native outcomes above and the distinct environment binding; all
original startup, cancellation, output, identity and refusal checks still pass.
The first standalone subprocess diagnostic compared inherited and minimal
environments and hit WinError 32 removing its temporary root. A subsequent
read-only process inventory found no recent probe shell/Python processes; the
verified-empty test directory tmps4xbovrb was removed and absence checked. All
subsequent diagnostics and the final cases use the retained original Job and
verified cleanup. The initial cleanup failure is not counted as a passing run.

Production shell remains disabled. A/T/C must agree and publish the fixed
environment, output interpretation and new immutable approval binding; this
round changes only the independent experiment and C evidence, not existing
catalog digest sources or the installed application.
