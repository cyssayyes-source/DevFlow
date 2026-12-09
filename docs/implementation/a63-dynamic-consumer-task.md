# A63 Dynamic Generation Consumer

Only write tests/integration/test_dynamic_desktop_generation.py. No commit.
Root production is ready; actual CLI prepare/reopen 3 tests already passed.
Add one actual blank-data run_desktop(readonly_agent=True) HTTP consumer:
capture original Listening like test_active_desktop_bootstrap, register nonsecret
choice through new API, create actual external workspace/session, generation
prepare/confirm with fake credential marker, reach the first real LangChain SDK
send via injected httpx.AsyncBaseTransport, keep original request blocked.
Update/revoke same config must be 409 DESKTOP_PROFILE_IN_USE, preserve original
profile/head. Cancel original bootstrap and verify original request cleanup,
single cancelled/not_run outcome, claim release, source stores/lease available
only after actual close. No paid/network outside the injected transport, no
five-request full Agent chain, no active clock fixture needed for one send.
Use explicit thread/task cleanup with bounded waits. Report test-only failures.
Reuse source helpers where safe, but don't inherit/import TestCase classes such
that unittest accidentally discovers their long tests. Do not change fixtures.
