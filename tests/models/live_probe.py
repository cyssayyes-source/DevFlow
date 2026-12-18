"""Opt-in two-request protocol probe; never part of offline test discovery.

Uses the production Provider, SDK, credential binding and artifact store. The
registry and single-file tool below are probe fixtures, not Model/ToolGateway.
Only synthetic probe text is sent to the configured provider.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from contracts.validation import loads
from devflow.infrastructure.artifacts.store import LocalArtifactStore
from devflow.infrastructure.credentials.resolver import TrustedCredentialResolver
from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.application.common.artifacts import ArtifactRecord, ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from tests.models.provider_fixtures import Schemas, wrapper


class ProbeRegistry:
    def __init__(self, path: Path):
        self.path = path
        self.records = {}
        if path.exists():
            for document in loads(path.read_bytes()):
                document["reference"] = ArtifactRef(**document["reference"])
                record = ArtifactRecord(**document)
                self.records[record.reference.artifact_id] = record

    def get_artifact(self, artifact_id):
        return self.records.get(artifact_id)

    async def register(self, record):
        self.records[record.reference.artifact_id] = record
        content = json.dumps([asdict(item) for item in self.records.values()], sort_keys=True).encode()
        await asyncio.to_thread(self.path.write_bytes, content)


def read_probe_secret(path: Path, provider: str) -> str:
    if path.stat().st_size > 8192:
        raise ValueError("Probe credential file exceeds limit")
    matches = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        normalized = re.sub(r"[^a-z]", "", name.lower())
        if separator and normalized in {provider, provider + "apikey", provider + "key"}:
            matches.append(value.strip())
    if len(matches) != 1 or not matches[0] or any(char.isspace() for char in matches[0]):
        raise ValueError("Exactly one valid provider credential is required")
    return matches[0]


async def run_probe(args) -> dict:
    endpoint = "https://api.openai.com/v1" if args.provider == "openai" else "https://api.deepseek.com"
    api_profile = "openai.responses.v1" if args.provider == "openai" else "deepseek.chat-completions.v1"
    secret = read_probe_secret(args.credential_file, args.provider)
    directory = Path(tempfile.mkdtemp(prefix="devflow-b-provider-probe-"))
    artifact_root = directory / "artifacts"
    artifact_root.mkdir()
    registry_path = directory / "registry.json"
    run_id = "run_probe_" + uuid4().hex
    marker = "DEVFLOW_" + uuid4().hex
    source = directory / "probe.txt"
    source.write_text(marker + "\n", encoding="utf-8")
    profile = {
        "provider_id": args.provider, "model_id": args.model, "config_version": 1,
        "adapter_version": "session_b_stream_v1", "capability_version": "live_probe_v1",
        "api_profile": api_profile,
    }
    binding = ModelBinding(endpoint, "credential_probe", profile, thinking=args.thinking)
    trusted = ProviderBinding("config_probe", 1, args.provider, api_profile, endpoint, binding.credential_ref)
    resolver = TrustedCredentialResolver([trusted], secret_reader=lambda _: secret)
    credentials = BoundModelCredentials(trusted, binding, resolver)
    implementation = OpenAIProvider if args.provider == "openai" else DeepSeekProvider
    context = {"run_id": run_id, "workspace_id": "workspace_probe", "execution_epoch": 1,
               "context_revision": 0, "based_input_seq": 0}
    messages = [wrapper(content=(
        "Call frozen_read once with path probe.txt, start_line 1, max_lines 1. "
        "Do not guess the file content. After its result, answer with only the exact marker in that file."
    ))]
    report = {
        "scope": "provider_protocol_only", "provider": args.provider, "model": args.model,
        "api_profile": api_profile, "thinking": args.thinking, "streaming": True,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "failed", "requests": [], "tool_reads": 0,
        "artifact_directory": str(directory), "continuation_reopened": False,
    }
    try:
        for index in (1, 2):
            # Reopen disk evidence and create a new adapter before continuation.
            registry = ProbeRegistry(registry_path)
            store = LocalArtifactStore(artifact_root, registry)
            artifacts = RunModelArtifacts(run_id, reader=store, writer=store, register=registry.register)
            bundle = {"schema_version": 2, "context": context, "model_profile": profile, "messages": messages}
            ref = await artifacts.write(json.dumps(bundle, ensure_ascii=False).encode("utf-8"), classification="restricted_raw")
            request = {
                "step": {"context": context, "model_step_id": f"step_probe_{index}",
                         "expected_step_version": 1, "input_ref": ref, "input_hash": ref["sha256"],
                         "model_profile": profile, "max_output_tokens": 1024 if args.thinking else 256,
                         "timeout_seconds": 60, "tools": [{"name": "read_file", "version": 1}]},
                "attempt_id": f"attempt_probe_{index}", "attempt_no": 1, "execution_epoch": 1,
                "request_id": f"request_probe_{index}", "budget_reservation_id": f"probe_fixture_{index}",
                "credential_ref": binding.credential_ref,
            }
            adapter = implementation(binding, artifacts=artifacts, credentials=credentials,
                                     tool_schemas=Schemas(), transport=OpenAISDKTransport(streaming=True))
            try:
                result = await adapter.request(request)
            finally:
                await adapter.aclose()
            report["requests"].append(result)
            if not result["response_complete"] or result["status"] != "completed":
                break
            output = loads(await artifacts.read(result["response_ref"]))
            message = output["message"]["message"]
            if index == 1:
                calls = message["tool_calls"]
                expected = {"name": "read_file", "version": 1,
                            "arguments": {"path": "probe.txt", "start_line": 1, "max_lines": 1}}
                if len(calls) != 1 or calls[0]["invocation"] != expected:
                    report["failure"] = "PROBE_TOOL_PLAN_MISMATCH"
                    break
                content = await asyncio.to_thread(source.read_text, encoding="utf-8")
                report["tool_reads"] = 1
                report["tool_content_sha256"] = hashlib.sha256(content.encode()).hexdigest()
                messages += [output["message"], wrapper("tool", content=content,
                    tool_call_id=calls[0]["provider_call_id"], tool_outcome="succeeded")]
            else:
                report["continuation_reopened"] = True
                if message["content"].strip() == marker and not message["tool_calls"] and output["finish_reason"] == "stop":
                    report["status"] = "passed"
                else:
                    report["failure"] = "PROBE_FINAL_RESULT_MISMATCH"
    except Exception as exc:
        report["failure"] = type(exc).__name__
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        content = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
        if secret.encode() in content:
            raise ValueError("Secret detected in probe report")
        (directory / "report.json").write_bytes(content)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("openai", "deepseek"), required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--thinking", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,128}", args.model) or (args.thinking and args.provider != "deepseek"):
        parser.error("Unsupported model identity or thinking mode")
    try:
        report = asyncio.run(run_probe(args))
    except Exception as exc:
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
