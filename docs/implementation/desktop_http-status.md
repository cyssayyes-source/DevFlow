# Desktop HTTP and Pipe Handoff

Status: implemented, uncommitted; root owns integration and commit.

Owned files: `api/server.py`, `api/pipe.py`, `tests/api/test_server.py`,
`tests/api/test_pipe.py`, desktop-v1 schema/codec/tests and
`session-a-desktop-protocol.md`.

Construction:

1. `read_startup_pipe(sys.stdin.buffer, timeout=10)` synchronously consumes one
   StartupRequest frame and requires EOF, then closes the inherited input handle.
2. Construct the real `DesktopSession` and optional `ProjectionContentService`.
3. `await DesktopHttpServer(session, content, on_safe_response=exit_event.set).start()`.
4. `session.accept_startup(document, host=server.host, port=server.port)`.
5. `write_listening_pipe(sys.stdout.buffer, response, timeout=10)` writes one frame
   and closes the actual OS descriptor, giving C EOF while the child stays alive.
6. Root awaits its lifecycle owner/event; after safe response flush it calls
   `await server.close()`. Never call close from the notification itself.

Only four desktop-v1 method/path combinations exist. All success uses 200 JSON
and no-store; Error document and exact HTTP statuses now live in schema metadata.
Only literal 127.0.0.1 ephemeral binding. Strict framing/auth/Host/Origin; bounded
connections/header/body/query/deadlines; full projection reads serialized and
dispatched synchronous work tracked through close. No background pipe worker;
Python 3.12 Windows nonblocking os.pipe verified on this host. CPython standard
stream closefd=False was caught by owned-child regression and explicitly handled.

Verified: Python 3.12 API 28 tests passed, strict mypy for both new production
modules passed; desktop contract 6 tests passed. Python 3.13 new HTTP/pipe tests
plus desktop contract 22 tests passed. Initial 3.13 invocation needed backend/src
import path; owned-child check identified Anaconda venv Scripts/python.exe as a
redirector retaining duplicate stdout. Actual sys._base_executable passed on
3.12/3.13 with trusted environment imports. C launcher must choose the actual
packaged interpreter (no venv redirector/wrapper that holds pipe handles). No
public baseline was modified; C must regenerate lifecycle schema.

Still root-owned: __main__/bootstrap, real startup and drain callbacks, business
19 routes, supervisor/process/graph shutdown. No fake runtime or advertised
execution capabilities are supplied here. Do not claim full K7 lifecycle complete.
