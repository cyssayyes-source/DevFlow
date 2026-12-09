# A63 Bootstrap Consumer Task

Only edit tests/integration/test_readonly_desktop_bootstrap.py. Root owns
bootstrap, CLI, composition and server. No commits, package builds or model
requests. Read desktop-profile-api-task.md for wire. Codec agent is writing it.

New production entry: python -m devflow --desktop --data-dir ABSOLUTE
--owner-fd 3 --desktop-readonly-agent. Original owner/stdin handshake and all
framing stay unchanged; missing owner flag rejects before boot. Default still
metadata. Trusted Python run_desktop(..., readonly_agent=True) uses same mode.
New fixed preparer installs read@5 and enables only pristine disabled revision1;
later disabled/revoked state refuses. No tool module edits/version changes.
DesktopExecutionOptions permits empty profiles only with original registry
supplied to compose; fresh prepare reads registry.snapshot, receipt replay
keeps original profile. No secrets read on register/prepare.

Please implement focused actual native bootstrap/socket tests, preferably one
real CLI child (reuse owner-bootstrap private pipe mechanics, no fake parser or
service). Empty mode -> capability profiles+generation -> empty list -> register
-> get/history/resolve -> generation prepare original canonical profile, output
budget >=4096 -> unused revoke or original shutdown; never confirm/send SDK.
Reopen same data, list original config/profile and prepare fresh choice. Check
metadata default doesn't declare profiles/generation; missing owner rejects.
Do not repeat prior active SDK shutdown long tests. Capture and report stdout
without exposing auth token. Always stop/join child and release private pipes
before directory cleanup. Verify no model attempts/claims or credentials.
If genuine CLI machinery cannot be reused promptly, report the exact blocker
and test run_desktop real sockets while root decides the CLI fixture follow-up.
