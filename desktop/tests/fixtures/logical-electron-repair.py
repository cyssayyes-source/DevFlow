"""Deterministic Responses transport for a real local Python repair."""

from hashlib import sha256
import json
from pathlib import Path

import httpx


BEFORE = b"# User note: retain this comment.\ndef add(a, b):\n    return a - b\n"
AFTER = BEFORE.replace(b"return a - b", b"return a + b")
REPORT = "Fixed add() in calculator.py. The configured project test passed."


def install(directory: str, scenario: str):
    root = Path(directory)
    if scenario == "live":
        return live_transport(root)
    request_roles = ["planner", "actor", "actor"]
    if scenario != "deny":
        request_roles += ["actor", "actor", "evaluator", "reporter"]
    facts = {"roles": [], "closes": 0, "errors": []}

    def publish():
        temporary = root / "repair-transport.tmp"
        temporary.write_text(json.dumps(facts), encoding="ascii")
        temporary.replace(root / "transport.json")

    def call(name, args):
        return {"type": "function_call", "name": name, "call_id": "call_r2_" + name,
                "arguments": json.dumps(args), "status": "completed"}

    def decision(body):
        return {"type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(body)}]}

    def response(index, request):
        if index == 0:
            return decision({"kind": "plan_proposal", "steps": [{"step_id": "repair", "ordinal": 1,
                "objective": "Read calculator.py, correct add(), and run the required project test",
                "goal_ids": ["original_request"], "depends_on": [], "required": True,
                "acceptance": [{"criterion_id": "request_addressed", "kind": "semantic",
                                "requirement_ref": "original_request"}], "constraints": [],
                "capabilities": ["workspace_read", "workspace_write", "process_execute"]}]})
        if index == 1:
            return call("read_file", {"path": "calculator.py", "start_line": 1, "max_lines": 20})
        if index == 2:
            outputs = [item for item in json.loads(request.content)["input"]
                       if item.get("type") == "function_call_output" and item.get("call_id") == "call_r2_read_file"]
            assert len(outputs) == 1 and "return a - b" in outputs[0]["output"], "Read evidence did not reach actor"
            return call("apply_patch", {"operations": [{"path": "calculator.py", "operation": "modify",
                "before": {"exists": True, "sha256": sha256(BEFORE).hexdigest()},
                "patch": "--- a/calculator.py\n+++ b/calculator.py\n@@ -2,2 +2,2 @@\n"
                         " def add(a, b):\n-    return a - b\n+    return a + b\n"}]})
        if index == 3:
            return call("execute_process", {"command": {"mode": "direct",
                "executable": str(root / "workspace" / ".venv" / "Scripts" / "python.exe"),
                "argv": ["-m", "unittest", "discover", "-s", ".", "-t", ".", "-p", "test_calculator.py"]},
                "cwd": ".", "timeout_seconds": 30, "max_output_bytes": 65536})
        if index == 4:
            return decision({"kind": "step_candidate", "rationale": "Inspected the repair and test result",
                             "evidence_ids": []})
        if index == 5:
            return decision({"kind": "accept_step", "rationale": "Checked the requested change",
                             "criterion_ids": ["request_addressed"], "evidence_ids": []})
        return decision({"kind": "final_report", "report": REPORT, "evidence_ids": []})

    class Transport(httpx.AsyncBaseTransport):
        def __init__(self, spec):
            self.role = spec.document()["role"]

        async def handle_async_request(self, request):
            index = len(facts["roles"])
            facts["roles"].append(self.role)
            try:
                assert str(request.url) == "https://example.invalid/v1/responses"
                assert request.headers.get("authorization") == "Bearer c110-offline-key"
                assert self.role == request_roles[index], (index, self.role)
                item = response(index, request)
                return httpx.Response(200, json={"id": f"response_r2_{index}", "status": "completed",
                    "output": [item], "usage": {"input_tokens": 40, "output_tokens": 25}})
            except Exception as error:
                facts["errors"].append(str(error))
                raise
            finally:
                publish()

        async def aclose(self):
            facts["closes"] += 1
            publish()

    return Transport


def live_transport(root: Path):
    """Forward one authorized DeepSeek repair run while persisting metadata only."""
    facts = {"requests": 0, "closes": 0, "errors": [], "observations": []}
    upstream = httpx.AsyncHTTPTransport(retries=0, trust_env=False)

    def publish():
        temporary = root / "repair-transport.tmp"
        temporary.write_text(json.dumps(facts, separators=(",", ":")), encoding="ascii")
        temporary.replace(root / "transport.json")

    class LiveTransport(httpx.AsyncBaseTransport):
        def __init__(self, spec):
            # The SDK factory contract supplies its immutable role specification.
            self.role = spec.document().get("role")

        async def handle_async_request(self, request):
            if (request.method != "POST"
                    or str(request.url) != "https://api.deepseek.com/v1/chat/completions"
                    or not request.headers.get("authorization", "").startswith("Bearer ")):
                raise AssertionError("Unexpected live provider request target")
            if facts["requests"] >= 10:
                raise AssertionError("Live provider request limit exceeded")
            facts["requests"] += 1
            request_bytes = await request.aread()
            request_hash = sha256(request_bytes).hexdigest()
            publish()
            try:
                response = await upstream.handle_async_request(request)
                response_bytes = await response.aread()
                try:
                    payload = json.loads(response_bytes)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = {}
                usage = payload.get("usage") if isinstance(payload, dict) else None
                usage = usage if isinstance(usage, dict) else {}
                facts["observations"].append({
                    "request_bytes": len(request_bytes), "request_sha256": request_hash,
                    "status": response.status_code, "response_bytes": len(response_bytes),
                    "response_sha256": sha256(response_bytes).hexdigest(),
                    "input_tokens": usage.get("prompt_tokens", usage.get("input_tokens")),
                    "output_tokens": usage.get("completion_tokens", usage.get("output_tokens")),
                })
                result = httpx.Response(response.status_code, headers=response.headers,
                                        content=response_bytes, request=request)
                await response.aclose()
                return result
            except Exception as error:
                # Never persist exception text because HTTP libraries may include request details.
                facts["errors"].append(type(error).__name__)
                raise
            finally:
                publish()

        async def aclose(self):
            await upstream.aclose()
            facts["closes"] += 1
            publish()

    return LiveTransport
