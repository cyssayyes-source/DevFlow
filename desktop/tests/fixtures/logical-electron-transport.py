"""Test-owned SDK transport; production CLI, authentication and owners stay intact."""

import asyncio
import json
from pathlib import Path
import socket
import sys
import time

import httpx


def install(directory: str, *, question: bool = False, repair_transport=None, repair_live: bool = False) -> None:
    started = time.monotonic()
    from devflow import bootstrap
    from devflow.runtime import desktop_agent, desktop_readonly, desktop_execution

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
                        (desktop_agent, "prepare_desktop_agent"),
                        (desktop_execution, "compose_desktop_execution"), (bootstrap, "write_listening_pipe")):
        instrument(owner, name)

    if repair_transport is not None:
        from devflow.runtime.dispatch import GraphCoordinator
        from devflow.runtime.finalization import RunFinalizer

        def capture_error(method):
            async def record_failure(self, *args, **kwargs):
                try:
                    return await method(self, *args, **kwargs)
                except Exception as error:
                    (root / "repair-error.json").write_text(json.dumps({
                        "method": method.__name__, "type": type(error).__name__,
                        "code": ("LIVE_PROVIDER_ERROR" if repair_live else getattr(error, "code", str(error)))}), encoding="ascii")
                    raise

            return record_failure

        GraphCoordinator._execute_operation = capture_error(GraphCoordinator._execute_operation)
        RunFinalizer.complete = capture_error(RunFinalizer.complete)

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
            if question:
                if facts["requests"] != 1:
                    raise AssertionError("Question fixture permits one original model request")
                payload = {"kind": "ask_question", "prompt": "Choose the target", "response_schema": {
                    "type": "object", "additionalProperties": False, "required": ["target"], "properties": {
                        "target": {"type": "string", "title": "Target", "enum": ["Read original file", "Summarize workspace"]}}},
                    "allow_skip": True}
                return httpx.Response(200, json={"id": "response_question", "status": "completed",
                    "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": json.dumps(payload, separators=(",", ":"))}]}],
                    "usage": {"input_tokens": 13, "output_tokens": 7}})
            await asyncio.Future()

        async def aclose(self):
            facts["closes"] += 1
            publish()
            while not question and not (root / "release-close").exists():
                await asyncio.sleep(0.05)
            facts["released"] = True
            publish()

    original = bootstrap.run_desktop

    async def run(*args, **kwargs):
        kwargs["http_transport_factory"] = repair_transport or (lambda _: Transport())
        return await original(*args, **kwargs)

    bootstrap.run_desktop = run

    live_addresses = set()
    original_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host, port, *args, **kwargs):
        if host in (None, "localhost", "127.0.0.1", "::1"):
            return original_getaddrinfo(host, port, *args, **kwargs)
        if not repair_live or host != "api.deepseek.com" or port not in (443, "443", "https"):
            raise AssertionError("Unexpected outbound lookup")
        results = original_getaddrinfo(host, port, *args, **kwargs)
        live_addresses.update(item[4][0] for item in results)
        return results

    socket.getaddrinfo = guarded_getaddrinfo

    def network_guard(event, args):
        if event == "socket.connect" and args[1][0] not in ("127.0.0.1", "::1"):
            address = args[1]
            if (not repair_live or len(address) < 2 or address[1] != 443
                    or address[0] not in live_addresses):
                raise AssertionError("Unexpected outbound connection")
        allowed_hosts = (None, "localhost", "127.0.0.1", "::1") + (("api.deepseek.com",) if repair_live else ())
        if event == "socket.getaddrinfo" and (args[0] not in allowed_hosts
                or (args[0] == "api.deepseek.com" and args[1] not in (443, "443", "https"))):
            raise AssertionError("Unexpected outbound lookup")

    sys.addaudithook(network_guard)
