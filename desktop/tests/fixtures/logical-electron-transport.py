"""Test-owned SDK transport; production CLI, authentication and owners stay intact."""

import asyncio
import json
from pathlib import Path
import sys
import time

import httpx


def install(directory: str) -> None:
    started = time.monotonic()
    from devflow import bootstrap
    from devflow.runtime import desktop_readonly, desktop_execution

    root = Path(directory)
    facts = {"requests": 0, "closes": 0, "released": False}
    stages = []

    def record(name):
        stages.append({"stage": name, "ms": round((time.monotonic() - started) * 1000)})
        (root / "startup.json").write_text(json.dumps(stages), encoding="ascii")

    def instrument(owner, name):
        original = getattr(owner, name)
        def measured(*args, **kwargs):
            record(name + ":start")
            result = original(*args, **kwargs)
            record(name + ":end")
            return result
        setattr(owner, name, measured)

    record("imports")
    for owner, name in ((bootstrap, "_checkpoint_preflight"), (bootstrap.SqliteDatabase, "initialize"),
                        (desktop_readonly, "prepare_desktop_readonly"),
                        (desktop_execution, "compose_desktop_execution"), (bootstrap, "write_listening_pipe")):
        instrument(owner, name)

    def publish() -> None:
        temporary = root / "transport.tmp"
        temporary.write_text(json.dumps(facts), encoding="ascii")
        temporary.replace(root / "transport.json")

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if (str(request.url) != "https://example.invalid/v1/responses"
                    or request.headers.get("authorization") != "Bearer c110-offline-key"):
                raise AssertionError("Unexpected test model target")
            facts["requests"] += 1
            publish()
            await asyncio.Future()

        async def aclose(self):
            facts["closes"] += 1
            publish()
            while not (root / "release-close").exists():
                await asyncio.sleep(0.05)
            facts["released"] = True
            publish()

    original = bootstrap.run_desktop

    async def run(*args, **kwargs):
        kwargs["http_transport_factory"] = lambda _: Transport()
        return await original(*args, **kwargs)

    bootstrap.run_desktop = run

    def network_guard(event, args):
        if event == "socket.connect" and args[1][0] not in ("127.0.0.1", "::1"):
            raise AssertionError("Unexpected outbound connection")
        if event == "socket.getaddrinfo" and args[0] not in (None, "localhost", "127.0.0.1", "::1"):
            raise AssertionError("Unexpected outbound lookup")

    sys.addaudithook(network_guard)
