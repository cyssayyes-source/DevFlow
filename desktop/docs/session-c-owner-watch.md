# Windows owner pipe prototype

Date: 2026-12-06. Run `node tests/owner-watch.integration.mjs` from desktop.
This is evidence for A's next owner-liveness protocol, not a change to frozen v1.

Actual Node stdio[3] is mapped into CPython CRT fd 3 on this Windows environment.
msvcrt.get_osfhandle(3) supplies a real handle; GetFileType returns FILE_TYPE_PIPE
(3). Destroying the original parent's pipe makes os.read(3, 1) return empty bytes.
No PID polling, public pipe name, renderer path or secret is used for this signal.

Two forced-parent-exit experiments retain an observer HANDLE to the exact child,
verify its creation time, then kill the original owned parent ChildProcess:

| Parent | Node | libuv | Result |
| --- | --- | --- | --- |
| Node | 24.22.1 | 1.52.1 | Child handle signaled; exit code 0; no EOF-handler evidence |
| Electron 45.6.1 | 24.23.0 | 1.52.1 | Child handle signaled; exit code 0; no EOF-handler evidence |

The missing EOF callback is significant. libuv's
[Windows process implementation](https://github.com/libuv/libuv/blob/v1.52.1/src/win/process.c)
places non-detached children in a kill-on-close Job. Forced parent death can kill
the child before it runs any EOF cleanup. The source also tolerates ACCESS_DENIED
when Job assignment is unavailable; spawn success is not proof of that guarantee.
The pipe provides an additional owner-loss signal for that path. Its standalone
EOF behavior is verified above; it does not prove that persistence always runs
after parent death. The test watchdog is not counted as a stop mechanism.

The first prototype incorrectly expected EOF-handler evidence after parent kill.
It failed on the missing file, leading to the source and retained-handle checks.
An Electron blank stdout line was also filtered in the test harness. Final checks
pass, with owned processes and temporary evidence files cleaned.

A accepted fixed --owner-fd 3 with pipe-type validation for desktop-v2. C will
retain the fourth parent pipe for the whole backend lifetime while preserving
stdin/stdout single-frame EOF. Default product startup remains gated until A's
validation, EOF emergency stop, persistent recovery and C consumption are tested.
Root exit, exit code zero and this prototype never establish business safe exit.
