"""Opt-in model.v2 protocol probe using a native catalog and exact file read.

Run/step/attempt allocation and artifact registration are explicit probe fixtures.
This is not Gateway admission, production AgentRuntime or G3 task acceptance.
Only synthetic text and the installed read_file schema leave this process.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import httpx

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.artifacts.store import LocalArtifactStore
from devflow.infrastructure.credentials.resolver import TrustedCredentialResolver
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.request_projection import project_wire_request
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.models.tool_projection import FixedToolProjection
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.ports.context import ToolExposureSnapshot
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.model import ModelBinding
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.registry import ToolRegistry
from tests.models.live_probe import ProbeRegistry, read_probe_secret
from tests.models.provider_fixtures import wrapper


async def run_probe(args, *, http_transport_factory=None) -> dict:
    if os.name != "nt":
        raise ValueError("The native probe requires Windows file identity checks")
    endpoint = "https://api.openai.com/v1" if args.provider == "openai" else "https://api.deepseek.com"
    api_profile = "openai.responses.v1" if args.provider == "openai" else "deepseek.chat-completions.v1"
    secret = read_probe_secret(args.credential_file, args.provider)
    directory = Path(tempfile.mkdtemp(prefix="devflow-b-generic-probe-"))
    artifact_root, workspace = directory / "artifacts", directory / "workspace"
    artifact_root.mkdir()
    workspace.mkdir()
    registry_path = directory / "registry.json"
    run_id, marker = "run_probe_" + uuid4().hex, "DEVFLOW_" + uuid4().hex
    (workspace / "probe.txt").write_bytes((marker + "\n").encode())
    profile = {
        "provider_id": args.provider, "model_id": args.model, "config_version": 1,
        "adapter_version": "session_b_generic_v1", "capability_version": "native_read_probe_v1",
        "api_profile": api_profile,
    }
    binding = ModelBinding(endpoint, "credential_probe", profile, thinking=args.thinking)
    trusted = ProviderBinding("config_probe", 1, args.provider, api_profile, endpoint, binding.credential_ref)
    credentials = BoundModelCredentials(trusted, binding,
        TrustedCredentialResolver([trusted], secret_reader=lambda _: secret))
    implementation = GenericOpenAIProvider if args.provider == "openai" else GenericDeepSeekProvider
    maximum = 1024 if args.thinking else 256
    context = {"run_id": run_id, "workspace_id": "workspace_probe", "execution_epoch": 1,
               "context_revision": 0, "based_input_seq": 0}
    messages = [wrapper(content=(
        "Call native_read_exact once with path probe.txt, start_line 1, max_lines 1. "
        "Omit the optional expected_sha256 because the file hash is not known yet. "
        "Do not guess the file content. After its result, answer with only the exact marker in that file."
    ))]
    report = {
        "scope": "generic_provider_native_read_protocol_only", "provider": args.provider, "model": args.model,
        "api_profile": api_profile, "thinking": args.thinking, "streaming": True,
        "started_at": datetime.now(timezone.utc).isoformat(), "status": "failed", "requests": [],
        "tool_reads": 0, "artifact_directory": str(directory), "continuation_reopened": False,
    }
    with DataDirectoryLease(directory):
        database = SqliteDatabase(directory / "catalog.sqlite3")
        database.initialize()
        catalog_registry = SqliteCatalogArtifactRegistry(database)
        try:
            registry = ProbeRegistry(registry_path)
            store = LocalArtifactStore(artifact_root, registry, catalog_registry=catalog_registry)
            native = NativeReadCatalog(database, store)
            installed = native.install(created_at=report["started_at"])
            catalog, tool = installed.snapshot, installed.tools["read_file"]
            tools = ToolRegistry(native.metadata.read_artifact, native.metadata.availability)
            tools.register(tool)
            definition = tools.definition(tool)
            projection = FixedToolProjection(profile, tools.schemas)
            artifacts = RunModelArtifacts(run_id, reader=store, writer=store, register=registry.register)
            schema_ref = await artifacts.write(canonical_bytes(projection.project("native_read_exact", definition)),
                                               classification="restricted_raw")
            exposure = {"catalog": catalog, "role": "actor", "profile_digest": projection.profile_digest,
                        "entries": [{"provider_name": "native_read_exact", "tool": tool,
                                     "provider_schema_ref": schema_ref}]}
            exposure_bytes = canonical_bytes(exposure)
            exposure_ref = await artifacts.write(exposure_bytes, classification="restricted_raw")
            boundary = {"contract_version": "model.v2", "role": "actor", "tool_catalog": catalog,
                        "tool_exposure_ref": exposure_ref, "tool_exposure_digest": exposure_ref["sha256"]}
            report.update(tool=tool, tool_catalog=catalog, exposure_ref=exposure_ref)

            for index in (1, 2):
                registry = ProbeRegistry(registry_path)
                store = LocalArtifactStore(artifact_root, registry, catalog_registry=catalog_registry)
                artifacts = RunModelArtifacts(run_id, reader=store, writer=store, register=registry.register)
                material = {ref["artifact_id"]: native.metadata.read_artifact(ref, 1048576) for ref in (
                    catalog["manifest_ref"], tool["definition_ref"], definition["input_schema"]["document_ref"],
                    definition["output_schema"]["document_ref"],
                )}
                for ref in (schema_ref, exposure_ref):
                    material[ref["artifact_id"]] = await artifacts.read(ref)
                continuations = {}
                for message in messages:
                    continuation = message.get("continuation_ref")
                    if continuation is not None:
                        ref = continuation["artifact"]
                        content = await artifacts.read(ref)
                        continuations[ref["artifact_id"]] = content
                        raw = loads(content).get("transport", {}).get("raw_ref")
                        if raw is not None:
                            continuations[raw["artifact_id"]] = await artifacts.read(raw)
                bundle = {**boundary, "schema_version": 2, "context": context,
                          "model_profile": profile, "messages": messages}
                ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
                request = {"contract_version": "model.v2", "step": {
                    **boundary, "context": context, "model_step_id": f"step_probe_{index}",
                    "expected_step_version": 1, "input_ref": ref, "input_hash": ref["sha256"],
                    "model_profile": profile, "max_output_tokens": maximum, "timeout_seconds": 60},
                    "attempt_id": f"attempt_probe_{index}", "attempt_no": 1, "execution_epoch": 1,
                    "request_id": f"request_probe_{index}", "budget_reservation_id": f"probe_fixture_{index}",
                    "credential_ref": binding.credential_ref}
                measured = None
                expected_wire = None
                sent = []

                class CheckedHTTPTransport(httpx.AsyncBaseTransport):
                    def __init__(self):
                        self.inner = (httpx.AsyncHTTPTransport(retries=0) if http_transport_factory is None
                                      else http_transport_factory())
                        self.closed = False

                    async def handle_async_request(self, http_request):
                        content = await http_request.aread()
                        if (measured is None or len(content) != measured.request_bytes
                                or canonical_bytes(loads(content)) != expected_wire or sent):
                            report["failure"] = "PROBE_WIRE_MISMATCH"
                            raise ValueError("Probe dispatch does not match its single measured request")
                        sent.append({"request_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()})
                        return await self.inner.handle_async_request(http_request)

                    async def aclose(self):
                        if not self.closed:
                            self.closed = True
                            await self.inner.aclose()

                transport = CheckedHTTPTransport()
                adapter = None
                try:
                    adapter = implementation(binding, artifacts=artifacts, credentials=credentials,
                        tool_artifacts=material, transport=OpenAISDKTransport(streaming=True, http_transport=transport))
                    meter = GenericRequestMeter(adapter, model_profile=profile, role="actor", tool_catalog=catalog,
                        tool_exposure_ref=exposure_ref, tool_exposure_digest=exposure_ref["sha256"],
                        max_output_tokens=maximum, thinking=args.thinking, streaming=True, artifacts=continuations,
                        policy=ByteEstimatePolicy(projection.profile_digest, "native-probe-v1", 1, 1024, 32, 64))
                    measured = meter.measure(bundle, ToolExposureSnapshot(exposure_bytes, exposure_ref["sha256"]))
                    expected_wire = canonical_bytes(project_wire_request(adapter.project_request(
                        bundle, artifacts=continuations, max_output_tokens=maximum), streaming=True),
                    )
                    result = await adapter.request(request)
                finally:
                    try:
                        if adapter is not None:
                            await adapter.aclose()
                    finally:
                        await transport.aclose()
                report["requests"].append({"result": result, "wire": sent,
                                           "counter_version": measured.counter_version})
                if not result["response_complete"] or result["status"] != "completed":
                    break
                output = loads(await artifacts.read(result["response_ref"]))
                message = output["message"]["message"]
                if index == 1:
                    calls = message["tool_calls"]
                    expected = {"tool": tool, "arguments": {"path": "probe.txt", "start_line": 1, "max_lines": 1}}
                    if len(calls) != 1 or calls[0]["provider_name"] != "native_read_exact" or calls[0]["invocation"] != expected:
                        report["failure"] = "PROBE_TOOL_PLAN_MISMATCH"
                        break
                    reader = ReadOnlyTools(WindowsWorkspace(workspace),
                        access_guard=lambda path, operation: path == "probe.txt" and operation == "read",
                        checkpoint=lambda: None)
                    observation = await asyncio.to_thread(reader.read_file, expected["arguments"])
                    if observation.truncated or observation.data["lines"] != [marker]:
                        raise ValueError("Probe native read did not return the exact synthetic file")
                    report.update(tool_reads=1, tool_content_sha256=observation.data["sha256"])
                    messages += [output["message"], wrapper("tool", content=canonical_bytes(observation.data).decode(),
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
            content = json.dumps(report, indent=2, ensure_ascii=False).encode()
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
