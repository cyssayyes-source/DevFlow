"""Explicit, low-volume target acceptance. Never collected by normal tests.

Only the capture mode runs the real local graph fixture; its model HTTP is
controlled. Other modes use an explicitly supplied Langfuse project secret.
No secret, raw server body, prompt or local path enters the generated report.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

import httpx
from langfuse.api.client import AsyncLangfuseAPI

from devflow.integrations.telemetry.sdk import (
    LangfuseSdkExporter, SDK_VERSION, _bounded_transport, _validate_configuration,
)
from devflow.runtime.telemetry import decode_event, event_document, event_id, observation_id, trace_id


OPTIONS = {"max_retries": 0, "timeout_in_seconds": 10}


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def load_events(path: Path):
    if path.stat().st_size > 512 * 1024:
        raise ValueError("capture_limit")
    data = json.loads(path.read_text(encoding="utf-8"))
    initial = [decode_event(json.dumps(value).encode()) for value in data["initial"]]
    correction = decode_event(json.dumps(data["correction"]).encode())
    if not 1 <= len(initial) <= 16 or len({event.run_id for event in initial}) != 1:
        raise ValueError("capture_scope")
    if correction.run_id != initial[0].run_id or correction.kind != "model":
        raise ValueError("correction_scope")
    return data, initial, correction


def capture(path: Path) -> None:
    from tests.integrations.telemetry.test_runtime_consumer import OpenAIRuntimeTelemetryTests

    if path.exists():
        raise ValueError("capture_already_exists")

    class Capture(OpenAIRuntimeTelemetryTests):
        snapshots = ()

        async def assert_actual_sdk_payloads(self):
            await super().assert_actual_sdk_payloads()
            type(self).snapshots = tuple(self.collector.sink.events)

    test = Capture("test_original_success_late_usage_and_reconstruction_are_metadata_only")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([test]))
    if not result.wasSuccessful() or result.skipped:
        raise RuntimeError("runtime_capture_failed")
    events = Capture.snapshots
    latest = {(event.kind, event.entity_id): event for event in events}
    models = [event for event in events if event.kind == "model" and event.revision == 1]
    tools = [event for event in latest.values() if event.kind == "tool"]
    roots = [event for event in latest.values() if event.kind == "run"]
    segments = {event.graph_segment_id for event in models + tools}
    graphs = [event for event in latest.values() if event.kind == "graph" and event.entity_id in segments]
    corrections = [event for event in events if event.kind == "model" and event.revision == 2]
    if len(roots) != 1 or roots[0].phase != "succeeded" or len(models) != 5 or len(tools) != 1 or len(corrections) != 1:
        raise AssertionError("capture_facts")
    initial = roots + graphs + models + tools
    if len(initial) > 16 or None in segments:
        raise AssertionError("capture_bound")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    artifact = {
        "schema_version": 1, "captured_at": datetime.now(timezone.utc).isoformat(),
        "runtime_commit": commit, "model_transport": "controlled-offline-sdk", "model_requests": 5,
        "tool_calls": 1, "run_status": "succeeded", "initial_total_tokens": 100,
        "corrected_total_tokens": 106, "initial": [event_document(event) for event in initial],
        "correction": event_document(corrections[0]),
    }
    save(path, artifact)
    print(json.dumps({"capture": "passed", "observations": len(initial), "model_requests": 5, "tool_calls": 1}))


def key_from_file(path: Path) -> str:
    if not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("invalid_secret_file")
    values = re.findall(r"sk-lf-[A-Za-z0-9_-]+", path.read_text(encoding="utf-8-sig"))
    if len(values) != 1:
        raise ValueError("ambiguous_secret_file")
    return values[0]


def client(endpoint: str, public: str, secret: str):
    _validate_configuration(endpoint, public, secret, 10)
    transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1))
    http = httpx.AsyncClient(transport=_bounded_transport(transport), timeout=10,
        follow_redirects=False, trust_env=False, headers={"Accept-Encoding": "identity"})
    api = AsyncLangfuseAPI(base_url=endpoint, username=public, password=secret,
        x_langfuse_sdk_name="python", x_langfuse_sdk_version=SDK_VERSION,
        timeout=10, httpx_client=http, follow_redirects=False)
    return http, api


async def probe(args, api):
    async with asyncio.timeout(15):
        health = await api.health.health(request_options=OPTIONS)
    await asyncio.sleep(1)
    async with asyncio.timeout(15):
        projects = await api.projects.get(request_options=OPTIONS)
    if health.version.lstrip("v") != args.version or health.status.lower() not in {"ok", "healthy"}:
        raise AssertionError("target_health_version_mismatch")
    if len(projects.data) != 1 or projects.data[0].name != args.project:
        raise AssertionError("target_project_mismatch")
    return {"version": health.version, "health": health.status,
            "project_id": projects.data[0].id, "project_name": projects.data[0].name}


def metadata_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            pass
    return value


def compare(rows, expected, *, partial=False):
    expected_ids = {observation_id(event.run_id, event.kind, event.entity_id): event for event in expected}
    actual_ids = [row.id for row in rows]
    if (len(actual_ids) != len(set(actual_ids)) or not set(actual_ids) <= set(expected_ids)
            or (not partial and set(actual_ids) != set(expected_ids))):
        return {"matched": False, "reason": "observation_identity", "count": len(rows)}
    total = 0
    summaries = []
    for row in rows:
        event = expected_ids[row.id]
        data = row.model_dump(mode="json", by_alias=True)
        metadata = {key: metadata_value(value) for key, value in (data.get("metadata") or {}).items()}
        fields = event_document(event)
        for key, value in fields.items():
            if key != "usage" and value is not None and metadata.get(key) != value:
                return {"matched": False, "reason": "metadata_" + key, "count": len(rows)}
        if metadata.get("event_id") != event_id(event) or metadata.get("cost_quality") != "unknown":
            return {"matched": False, "reason": "metadata_identity_or_cost", "count": len(rows)}
        if data.get("input") not in (None, "", "null") or data.get("output") not in (None, "", "null"):
            raise AssertionError("remote_body_present")
        parent = observation_id(event.run_id, event.parent_kind, event.parent_id) if event.parent_id else None
        if data["traceId"] != trace_id(event.run_id) or data.get("parentObservationId") != parent:
            raise AssertionError("remote_parent_mismatch")
        expected_type = {"model": "GENERATION", "tool": "TOOL"}.get(event.kind, "SPAN")
        if data["type"] != expected_type:
            raise AssertionError("remote_observation_type_mismatch")
        actual_start = datetime.fromisoformat(data["startTime"].replace("Z", "+00:00"))
        expected_start = datetime.fromisoformat(event.identity_at.replace("Z", "+00:00"))
        # The query API may serialize Date values at millisecond precision.
        if actual_start not in (expected_start, expected_start.replace(microsecond=expected_start.microsecond // 1000 * 1000)):
            raise AssertionError("remote_identity_time_mismatch")
        if event.usage:
            usage = data.get("usageDetails") or {}
            if (usage.get("input") != event.usage.input_tokens or usage.get("output") != event.usage.output_tokens
                    or usage.get("total") != event.usage.input_tokens + event.usage.output_tokens):
                return {"matched": False, "reason": "absolute_usage", "count": len(rows)}
            for key in ("input_tokens", "output_tokens", "cached_input_tokens", "measurement_quality"):
                if metadata.get("usage_" + key) != getattr(event.usage, key):
                    return {"matched": False, "reason": "usage_metadata", "count": len(rows)}
            total += event.usage.input_tokens + event.usage.output_tokens
        summaries.append({"id": row.id, "type": data["type"], "kind": event.kind,
            "entity_id": event.entity_id, "parent_id": parent, "phase": event.phase,
            "revision": event.revision, "start_time": data["startTime"],
            "exact_start_time": actual_start == expected_start,
            "usage": data.get("usageDetails"), "duration_ms": metadata.get("duration_ms")})
    return {"matched": True, "count": len(rows), "total_tokens": total, "empty_input_output": True,
            "observations": summaries}


async def query(api, expected, report, *, partial=False):
    starts = [datetime.fromisoformat(event.identity_at.replace("Z", "+00:00")) for event in expected]
    report["read_requests"] += 1
    async with asyncio.timeout(15):
        response = await api.observations.get_many(trace_id=trace_id(expected[0].run_id),
            fields="core,basic,metadata,usage,io", limit=32,
            from_start_time=min(starts) - timedelta(seconds=1),
            to_start_time=max(starts) + timedelta(seconds=1), request_options=OPTIONS)
    if response.meta.cursor:
        raise AssertionError("unexpected_observation_pagination")
    return compare(response.data, expected, partial=partial)


async def wait_visible(api, expected, report, stage):
    for delay in (5, 15, 30):
        await asyncio.sleep(delay)
        checked = await query(api, expected, report)
        report["checks"].append({"stage": stage, **checked})
        print(json.dumps({"stage": stage, **{key: value for key, value in checked.items() if key != "observations"}}), flush=True)
        if checked["matched"]:
            return
    raise RuntimeError("target_visibility_not_verified")


async def live(args):
    secret = key_from_file(args.secret_file)
    http, api = client(args.endpoint, args.public_key, secret)
    report = {"endpoint": args.endpoint, "sdk_version": SDK_VERSION, "write_requests": 0,
              "write_attempts": 0, "read_requests": 0, "checks": [], "scope": "metadata-v1",
              "started_at": datetime.now(timezone.utc).isoformat(), "complete": False}
    try:
        report.update(await probe(args, api))
        report["read_requests"] = 2
        print(json.dumps({"probe": "passed", **report}), flush=True)
        if args.mode == "probe":
            report["complete"] = True
            return
        data, initial, correction = load_events(args.capture)
        report.update(runtime_commit=data["runtime_commit"], run_id=initial[0].run_id,
            trace_id=trace_id(initial[0].run_id), observation_count=len(initial),
            capture_sha256=hashlib.sha256(args.capture.read_bytes()).hexdigest())
        corrected = [correction if event.entity_id == correction.entity_id and event.kind == "model" else event
                     for event in initial]
        if args.mode == "inspect":
            report["checks"].append(await query(api, corrected, report))
            report["complete"] = report["checks"][-1]["matched"]
            if not report["complete"]:
                raise RuntimeError("target_visibility_not_verified")
            return
        pending = initial
        if args.mode == "resume":
            existing = await query(api, initial, report, partial=True)
            report["checks"].append({"stage": "resume", **existing})
            if not existing["matched"]:
                raise AssertionError("preexisting_observations_mismatch")
            present_ids = {row["id"] for row in existing["observations"]}
            pending = [event for event in initial if observation_id(event.run_id, event.kind, event.entity_id) not in present_ids]
            report["preexisting_observation_count"] = len(present_ids)
        if args.report.exists():
            raise ValueError("report_exists_do_not_resend")
        save(args.report, report)
        exporter = LangfuseSdkExporter(endpoint=args.endpoint, public_key=args.public_key,
                                      secret_key=secret, request_timeout=10)
        try:
            for event in pending:
                await asyncio.sleep(1)
                report["write_attempts"] += 1
                save(args.report, report)
                async with asyncio.timeout(15):
                    await exporter.export(event)
                report["write_requests"] += 1
                save(args.report, report)
            await wait_visible(api, initial, report, "initial")
            for stage in ("late_usage", "duplicate"):
                await asyncio.sleep(1)
                report["write_attempts"] += 1
                save(args.report, report)
                async with asyncio.timeout(15):
                    await exporter.export(correction)
                report["write_requests"] += 1
                save(args.report, report)
                await wait_visible(api, corrected, report, stage)
        finally:
            async with asyncio.timeout(5):
                await exporter.aclose()
            report["exporter_closed"] = True
        report["complete"] = True
    except Exception as error:
        report["error_type"] = type(error).__name__
        code = getattr(error, "status_code", None)
        if isinstance(code, int):
            report["http_status"] = code
        # Only our own fixed diagnostic messages may be surfaced.
        if type(error) in (ValueError, AssertionError, RuntimeError) and re.fullmatch(r"[a-z_]+", str(error)):
            report["reason"] = str(error)
        print(json.dumps({"verification": "failed", **report}), flush=True)
        raise SystemExit(1) from None
    finally:
        async with asyncio.timeout(5):
            await http.aclose()
        report["query_client_closed"] = True
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save(args.report, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "capture", "verify", "resume", "inspect"))
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--endpoint")
    parser.add_argument("--public-key")
    parser.add_argument("--secret-file", type=Path)
    parser.add_argument("--project")
    parser.add_argument("--version")
    args = parser.parse_args()
    if args.mode == "capture":
        if not args.capture:
            parser.error("capture requires --capture")
        capture(args.capture)
        return
    if not all((args.report, args.endpoint, args.public_key, args.secret_file, args.project, args.version)):
        parser.error("live mode requires explicit target, project, credential file and report")
    if args.mode != "probe" and not args.capture:
        parser.error("verification requires an existing successful capture")
    if args.report.exists():
        parser.error("report already exists; preserve the receipt and use a new report for read-only inspection")
    asyncio.run(live(args))


if __name__ == "__main__":
    main()
