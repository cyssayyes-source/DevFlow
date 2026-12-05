# Owned backend launcher

Date: 2026-12-06. `src/main/backend/ownedBackend.ts` consumes A's agreed desktop
entry shape. It provides a main-only process owner; it does not select a program
from renderer input or establish application readiness by itself.

## Launch and Ownership

Main first selects the trusted installed executable/application directory and
its application data directory. `resolveTrustedBackendTarget` requires absolute
existing paths, resolves their identities and fixes the arguments:

- Python: `<executable> -m devflow --desktop --data-dir <directory>`.
- Packaged backend: `<executable> --desktop --data-dir <directory>`.

It does not accept an argument list, shell flag, arbitrary working directory
override or renderer proxy. `OwnedBackend.launch(target, negotiation, options)`
uses `shell: false`, `windowsHide: true`, no detached process, and exactly three
pipes. Main's trusted installer must still guarantee executable/package integrity
and directory ownership; `realpath`/`stat` do not turn an arbitrary path into a
trusted installation or provide a file-identity lock against replacement.

The environment contains only selected OS/path/locale variables, excluding Python
and Node startup injection and all unrelated credentials. K8's trusted backend
credential resolver must provide configured credentials; this launcher does not
read model configuration or forward arbitrary environment entries. The handshake
secret is sent only through stdin, never argv or environment.

Before creating any startup token, Python targets run one fixed isolated probe:
`<executable> -I -c <fixed identity script>`. The script reports only
`sys.executable` and `sys._base_executable`. Its strict UTF-8 JSON output has exactly
those two fields, with a 16 KiB output limit, bounded discarded stderr and a
default five-second deadline (maximum 30 seconds). Both reported real paths and
their file device/inode identities must match the trusted executable identity
recorded before probing. A different base executable rejects the target with
`BACKEND_PYTHON_REDIRECTOR_UNSUPPORTED`; main must select the trusted actual base
interpreter. Windows venv redirectors can retain the stdout handle and prevent
the required handshake EOF. The probe does not load `devflow`, receive a token or
change the product command shown above. Packaged targets do not run this probe.

Probe failures keep only a stable error code and observed root-exit fact, attempt
bounded cleanup of the retained probe process, and destroy its pipes. Neither a
probe exit nor its cleanup proves that a descendant or runtime stopped.

The original `ChildProcess` is retained privately, with its spawn and exit
observations registered immediately. The startup verifier checks that exact
object, its original PID and its current exit/signal state. It does not probe a
renderer-supplied PID or re-find a later process by number. The existing K7
handshake owns one stdin frame/EOF and one stdout frame/EOF; the backend can then
continue serving HTTP while its handshake stdout is closed.

After the separate identity probe, startup has one deadline covering spawn plus
handshake, default 10 seconds.
Caller cancellation or malformed startup fails the launch. Failure cleanup first
waits briefly for a child whose pipe closed before its exit event, preserving the
real exit code. It may then signal only the retained startup child and wait within
the configured cleanup deadline. The returned failure keeps the `backend` owner
and states `root_exit_observed` or `root_exit_unverified`. Neither is process-tree
or business safety evidence. A launcher shim can create another interpreter;
root-only cleanup cannot prove that descendant stopped. Production installation
should use the actual bundled backend/interpreter, and Windows Job supervision
remains a separate required integration gate.

## Established Process

Success returns `backend.connection`, the verified `DesktopLifecycleClient`.
`listening` does not imply `ready`; main must consume readiness and maintain the
normal admission controls. This owner exposes no method that kills an established
backend. Managed cancellation, all seven drain facts, and server termination
coordination remain the existing lifecycle protocol's responsibility.

`state`, `subscribe` and bounded `waitForExit` expose only root-process facts and
stable error codes. Every root-exit record explicitly says
`scope=backend_process_only`, `runtimeSafety=unverified`. Unexpected exit revokes
the in-memory client and derived transports. Exit code zero, root disappearance
and pipe closure never become `safe_to_exit`. Root exit retires the client: it
rejects new requests, clears its token and disconnects business transport, while
an already-started lifecycle response can finish within its original deadline.
This preserves a safe response flushed immediately before backend exit.
`disposeAfterExit` rejects while the
owned root is still running and releases observers only after observed exit.

stderr is continuously drained to avoid blocking backend progress, but never
decoded, retained or forwarded to the UI/logs. Only a saturating byte counter and
limit flag are available (64 KiB by default, maximum 1 MiB); diagnostics cannot
echo a child-written token or secret. This bounds retention and notification
volume, not the amount an independently running backend may attempt to write.

## Verification

```powershell
npm run build:electron
node --test tests/owned-backend.test.mjs
```

The component tests launch a real Python executable with a controlled temporary
`devflow` module and real inherited pipes. They verify fixed arguments including
spaces/metacharacters, actual venv redirector rejection before token creation,
identity-probe deadline cleanup, absent token in argv/environment, excluded PYTHONPATH,
pre-retained fast-exit evidence, invalid proof, timeout/cancellation cleanup,
bounded secret-safe stderr, abnormal established exit and removable bounded wait
subscriptions. Test fixtures use the underlying interpreter rather than a venv
launcher shim so root cleanup does not strand a fixture interpreter.

At this component handoff, all 14 launcher tests and the complete Electron build
pass, including both generated contract freshness checks. This launcher round
does not overwrite shared or generated files.

The actual A `python -m devflow` production server entry is now present, with
`desktop.lifecycle` and `projection.read` capabilities. These component tests do
not prove that entry, persistent reconciliation, Windows Job/tree
drain, application quit, packaged installation or upgrade recovery. Main/preload
and renderer were not modified in this component round.
