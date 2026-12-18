import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

from contracts.api import validate_http_response
from contracts.workbench_v1 import validate_workbench
from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import encode_handshake, verify_listening
from devflow.bootstrap import VERSIONS, _checkpoint_preflight
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.errors import MigrationError
from devflow.application.runs.queued_cancellation import cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger


class CheckpointPreflightTests(unittest.IsolatedAsyncioTestCase):
    def test_foreign_checkpoint_rejected_without_wal_or_schema_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoints.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE unrelated(id INTEGER)")
                connection.commit()
            before = path.read_bytes()
            with self.assertRaises(MigrationError):
                _checkpoint_preflight(path)
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(Path(str(path) + "-wal").exists())

    async def test_real_saver_schema_accepts_and_shape_only_impostors_fail_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.sqlite3"
            async with open_checkpoint_store(reference):
                pass
            _checkpoint_preflight(reference)
            with closing(sqlite3.connect(reference)) as connection:
                definitions = [row[0] for row in connection.execute("SELECT sql FROM sqlite_master WHERE type='table' ORDER BY name")]
            for variant in ("missing_primary_key", "wrong_default", "nullable_identity", "extra_trigger", "extra_index", "nocase", "check_constraint", "conflict_policy"):
                with self.subTest(variant=variant):
                    path = Path(directory) / (variant + ".sqlite3")
                    with closing(sqlite3.connect(path)) as connection:
                        for sql in definitions:
                            if variant == "missing_primary_key":
                                sql = sql[:sql.index(",\n                    PRIMARY KEY")] + ")"
                            elif variant == "wrong_default":
                                sql = sql.replace("DEFAULT ''", "DEFAULT 'other'")
                            elif variant == "nullable_identity":
                                sql = sql.replace("thread_id TEXT NOT NULL", "thread_id TEXT")
                            elif variant == "nocase":
                                sql = sql.replace("thread_id TEXT NOT NULL", "thread_id TEXT COLLATE NOCASE NOT NULL")
                            elif variant == "check_constraint":
                                sql = sql.replace("checkpoint BLOB,", "checkpoint BLOB CHECK (0),")
                            elif variant == "conflict_policy":
                                sql = sql.replace("thread_id TEXT NOT NULL", "thread_id TEXT NOT NULL ON CONFLICT REPLACE")
                            connection.execute(sql)
                        if variant == "extra_trigger":
                            connection.execute("CREATE TRIGGER rewrite AFTER INSERT ON checkpoints BEGIN DELETE FROM writes; END")
                        if variant == "extra_index":
                            connection.execute("CREATE INDEX unexpected ON writes(channel)")
                        connection.commit()
                    before = path.read_bytes()
                    with self.assertRaises(MigrationError):
                        _checkpoint_preflight(path)
                    self.assertEqual(path.read_bytes(), before)
                    with closing(sqlite3.connect(path)) as connection:
                        self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "delete")


@unittest.skipUnless(os.name == "nt", "Windows supervisor composition")
class OwnedBackendTests(unittest.IsolatedAsyncioTestCase):
    async def check_memory_candidates(self, memory, directory, project, workspace_id, session_id):
        database = SqliteDatabase(Path(directory) / "business.sqlite3")
        run_id = "memory_review_run"
        timestamp = "2026-12-11T00:00:00Z"
        with database.transaction() as tx:
            tx.execute("""INSERT INTO runs(id, session_id, workspace_id, status, graph_thread_id, created_at)
                       VALUES (?, ?, ?, 'queued', ?, ?)""",
                       (run_id, session_id, workspace_id, "devflow:run:" + run_id, timestamp))
            tx.commit()
        scope = {"scope": "workspace", "workspace_id": workspace_id}
        proposal = {
            "run_id": run_id, "source_paths": ["unchanged.txt"], "user_intent": True,
            "details": {"title": "Isolated unittest fixture", "content": "Keep the project fixture intact."},
        }
        await memory("candidate-propose", status=404, **scope, **proposal)
        with database.transaction() as tx:
            run = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            terminal = cancel_queued(SqliteQueuedCancellationLedger(tx, MessageRepository(database)), run, timestamp)
            tx.commit()

        await memory("candidate-propose", status=401, token="b" * 64, **scope, **proposal)
        await memory("candidate-propose", status=422, workspace_sha256="a" * 64, **scope, **proposal)
        for path in ("../outside.txt", ".env"):
            await memory("candidate-propose", status=422, **scope, **(proposal | {"source_paths": [path]}))
        candidate = (await memory("candidate-propose", **scope, **proposal))["candidate"]
        self.assertEqual(candidate["source"]["run_status"], "cancelled")
        self.assertEqual(candidate["source"]["result_message_id"], terminal["result_message_id"])
        self.assertEqual(candidate["source_paths"], ["unchanged.txt"])
        self.assertEqual((await memory("candidate-propose", **scope, **proposal))["candidate"], candidate)
        self.assertEqual((await memory("candidate-list", **scope))["candidates"], [candidate])
        await memory("candidate-list", scope="workspace", workspace_id="absent_workspace", status=404)
        await memory("candidate-list", scope="user", status=404)
        self.assertEqual((await memory("search", query="unittest", **scope))["records"], [])

        review = {"candidate_id": candidate["id"], "action": "accept", "user_intent": True,
                  "idempotency_key": "review_candidate", "edited": proposal["details"] | {"applies_when": "For fixture tests"}}
        marker = Path(project) / "unchanged.txt"
        marker.write_bytes(b"changed fixture")
        await memory("candidate-review", status=409, **scope, **review)
        marker.write_bytes(b"original bytes")
        rule = Path(project) / "AGENTS.md"
        rule.write_text("Workspace rule changed.", encoding="utf-8")
        await memory("candidate-review", status=409, **scope, **review)
        rule.unlink()
        marker.unlink()
        await memory("candidate-review", status=409, **scope, **review)
        marker.write_bytes(b"original bytes")
        self.assertEqual((await memory("candidate-list", **scope))["candidates"], [candidate])
        record = (await memory("candidate-review", **scope, **review))["record"]
        self.assertEqual(record["applies_when"], "For fixture tests")
        self.assertEqual((await memory("candidate-review", **scope, **review))["record"], record)
        self.assertEqual((await memory("candidate-list", **scope))["candidates"], [])
        self.assertEqual((await memory("search", query="unittest", **scope))["records"], [record])
        origin = {"memory_id": record["memory_id"], "revision": record["revision"]}
        self.assertEqual((await memory("candidate-origin", **scope, **origin))["origin"], candidate["source"])
        await memory("forget", memory_id=record["memory_id"], user_intent=True, **scope)
        await memory("candidate-review", status=404, **scope, **review)
        self.assertIsNone((await memory("candidate-origin", **scope, **origin))["origin"])
        replay = (await memory("candidate-propose", **scope, **proposal))["candidate"]
        self.assertEqual((replay["status"], replay["details"], replay["source_paths"]), ("accepted", None, []))

    async def test_actual_entrypoint_handshake_ready_single_instance_and_safe_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            startup = {"protocol_version": 1, "launch_id": "launch", "token": "a" * 64,
                       "supported_versions": {key: [value] for key, value in VERSIONS.items()},
                       "required_capabilities": ["desktop.lifecycle", "projection.read", "run.observe",
                                                 "memory.v1", "memory-candidates.v1"]}
            # Use the real interpreter, since Windows venv redirectors retain pipes.
            program = "import sys,runpy; sys.path=" + repr([os.path.abspath("backend/src"), *sys.path]) + "; runpy.run_module('devflow',run_name='__main__')"

            async def launch():
                child = await asyncio.create_subprocess_exec(sys._base_executable, "-c", program,
                    "--desktop", "--data-dir", directory, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                child.stdin.write(encode_handshake("StartupRequest", startup))
                await child.stdin.drain()
                child.stdin.close()
                await child.stdin.wait_closed()
                return child

            child = await launch()
            try:
                frame = await asyncio.wait_for(child.stdout.read(), 15)
                self.assertGreater(len(frame), 4)
                self.assertEqual(int.from_bytes(frame[:4], "big"), len(frame) - 4)
                binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:])
                self.assertIsNone(child.returncode)
                self.assertIn("run.observe", json.loads(frame[4:])["capabilities"])
                self.assertIn("workbench.read", json.loads(frame[4:])["capabilities"])
                self.assertIn("workbench.create", json.loads(frame[4:])["capabilities"])
                self.assertIn("artifacts.read", json.loads(frame[4:])["capabilities"])
                self.assertNotIn("validation.read", json.loads(frame[4:])["capabilities"])
                self.assertNotIn("run.control", json.loads(frame[4:])["capabilities"])

                async def request(method, route, body=None, status=200, token=None):
                    reader, writer = await asyncio.open_connection(binding.host, binding.port)
                    payload = b"" if body is None else json.dumps(body).encode()
                    headers = (f"{method} {route} HTTP/1.1\r\nHost: {binding.host}:{binding.port}\r\n"
                               f"Authorization: Bearer {binding.token if token is None else token}\r\nContent-Length: {len(payload)}\r\n")
                    if body is not None:
                        headers += "Content-Type: application/json\r\n"
                    writer.write(headers.encode() + b"\r\n" + payload)
                    await writer.drain()
                    data = await asyncio.wait_for(reader.read(), 5)
                    writer.close()
                    await writer.wait_closed()
                    head, content = data.split(b"\r\n\r\n", 1)
                    self.assertTrue(head.startswith(f"HTTP/1.1 {status} ".encode()), data)
                    self.assertIn(b"Cache-Control: no-store", head)
                    return json.loads(content)

                ready = await request("GET", "/desktop/v1/readiness")
                self.assertEqual(ready["phase"], "ready")
                initial_instance = ready["instance_id"]

                async def memory(operation, *, instance=initial_instance, scope="user", status=200, token=None, **fields):
                    return await request("POST", f"/memory/v1/{operation}",
                        {"instance_id": instance, "scope": scope, **fields}, status=status, token=token)

                preference = {"kind": "user_preference", "user_intent": True, "idempotency_key": "save_pref",
                    "details": {"title": "Test notes", "content": "Prefer unittest summaries."}}
                self.assertEqual((await memory("save", token="b" * 64, status=401, **preference))["error_code"],
                                 "AUTHENTICATION_REQUIRED")
                self.assertEqual((await memory("save", status=422, **(preference | {"user_intent": False})))["error_code"],
                                 "MEMORY_INTENT_REQUIRED")
                self.assertEqual((await memory("save", status=422, user_id="forged", **preference))["error_code"],
                                 "INVALID_REQUEST")
                self.assertEqual((await memory("list"))["records"], [])
                saved = (await memory("save", status=201, **preference))["record"]
                self.assertEqual((await memory("save", status=201, **preference))["record"], saved)
                conflict = await memory("save", status=409,
                    **(preference | {"details": {"title": "Other preference", "content": "Prefer pytest."}}))
                self.assertEqual(conflict["error_code"], "MEMORY_CONFLICT")
                rejected = await memory("save", status=422,
                    **(preference | {"details": {"title": "Test notes", "content": "password=private-value"}}))
                self.assertEqual(rejected, {"error_code": "SENSITIVE_MEMORY"})
                for route in ("/api/v2/runs/missing", "/api/v2/runs/missing/inputs", "/api/v2/runs/missing/events",
                              "/api/v2/runs/missing/artifacts"):
                    failure = await request("GET", route, status=404)
                    self.assertEqual(failure["error"]["code"], "RUN_NOT_FOUND")
                denied = await request("GET", "/api/v2/runs/missing", status=401, token="b" * 64)
                self.assertEqual(denied["error"]["code"], "AUTHENTICATION_REQUIRED")
                with tempfile.TemporaryDirectory(prefix="devflow-workbench-") as project:
                    marker = Path(project) / "unchanged.txt"
                    marker.write_bytes(b"original bytes")
                    protected = await request("POST", "/api/v2/workspaces", {
                        "name": "Backend data", "root": directory}, status=403)
                    self.assertEqual(protected["error"]["code"], "WORKSPACE_ROOT_PROTECTED")
                    workspace = await request("POST", "/api/v2/workspaces", {
                        "name": "Project", "root": project}, status=201)
                    validate_http_response("createWorkspace", 201, workspace, version=2)
                    await request("POST", "/api/v2/workspaces", {"name": "Again", "root": project}, status=409)
                    created = await request("POST", "/api/v2/sessions", {
                        "workspace_id": workspace["id"], "title": "Repair"}, status=201)
                    self.assertIsNone(created["current_run"])
                    self.assertEqual(marker.read_bytes(), b"original bytes")
                    project_fields = {"scope": "workspace", "workspace_id": workspace["id"]}
                    self.assertEqual((await memory("search", query="unittest", **project_fields))["records"], [])
                    await memory("get", memory_id=saved["memory_id"], status=404, **project_fields)
                    await memory("list", scope="workspace", workspace_id="absent_workspace", status=404)
                    project_record = (await memory("save", status=201, **project_fields, user_intent=True,
                        kind="project_convention", idempotency_key="save_project",
                        details={"title": "Project tests", "content": "Use unittest discovery. " + "\U0001f4dd" * 1400}))["record"]
                    self.assertEqual((await memory("search", query="unittest"))["records"], [saved])
                    self.assertEqual((await memory("search", query="unittest", **project_fields))["records"], [project_record])
                    revised = (await memory("revise", memory_id=project_record["memory_id"], expected_revision=1,
                        user_intent=True, idempotency_key="revise_project", **project_fields,
                        details={"title": "Project tests", "content": "Use the focused unittest suite."}))["record"]
                    self.assertEqual(revised["revision"], 2)
                    await memory("revoke", memory_id=revised["memory_id"], expected_revision=1,
                        user_intent=True, status=409, **project_fields)
                    await memory("revoke", memory_id=revised["memory_id"], expected_revision=2,
                        user_intent=True, **project_fields)
                    self.assertEqual((await memory("search", query="unittest", **project_fields))["records"], [])
                    for _ in range(2):
                        await memory("forget", memory_id=revised["memory_id"], user_intent=True, **project_fields)
                    self.assertEqual((await memory("list", include_inactive=True, **project_fields))["records"], [])
                # Registration is a persistent identity fact, not an ongoing filesystem read.
                page = await request("GET", "/workbench/v1/workspaces")
                validate_workbench("WorkspacePage", page)
                self.assertEqual(page["items"], [workspace])
                sessions = await request("GET", "/api/v2/sessions")
                self.assertEqual(sessions["items"], [created])
                await request("POST", "/api/v2/sessions/" + created["id"] + "/runs", {}, status=405)
                duplicate = await launch()
                try:
                    await asyncio.wait_for(duplicate.wait(), 10)
                    self.assertEqual(duplicate.returncode, 1)
                    self.assertEqual(await duplicate.stdout.read(), b"")
                    self.assertNotIn(startup["token"].encode(), await duplicate.stderr.read())
                finally:
                    if duplicate.returncode is None:
                        duplicate.kill()
                        await duplicate.wait()
                shutdown = await request("POST", "/desktop/v1/shutdown", {
                    "protocol_version": 1, "request_id": "exit", "action": "cancel_and_exit"})
                for _ in range(50):
                    if shutdown["safe_to_exit"]:
                        break
                    await asyncio.sleep(0.02)
                    shutdown = await request("GET", "/desktop/v1/shutdown")
                self.assertTrue(shutdown["safe_to_exit"])
                self.assertTrue(shutdown["evidence_refs"])
                await asyncio.wait_for(child.wait(), 10)
                self.assertEqual(child.returncode, 0)
                self.assertEqual(await child.stderr.read(), b"")
                child = await launch()
                frame = await asyncio.wait_for(child.stdout.read(), 15)
                binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:])
                restarted_instance = (await request("GET", "/desktop/v1/readiness"))["instance_id"]
                self.assertNotEqual(restarted_instance, initial_instance)
                self.assertEqual((await memory("list", status=409))["error_code"], "MEMORY_INSTANCE_CHANGED")
                self.assertEqual((await memory("search", instance=restarted_instance, query="unittest"))["records"], [saved])
                await memory("set-recall", instance=restarted_instance, enabled=False,
                    idempotency_key="disable_pref", user_intent=True)
                self.assertEqual((await memory("search", instance=restarted_instance, query="unittest"))["records"], [])
                self.assertEqual((await memory("get", instance=restarted_instance, memory_id=saved["memory_id"]))["record"],
                                 saved)
                self.assertEqual((await request("GET", "/workbench/v1/workspaces"))["items"], [workspace])
                self.assertEqual((await request("GET", "/api/v2/sessions"))["items"], [created])
                with tempfile.TemporaryDirectory(prefix="devflow-memory-candidates-") as project:
                    (Path(project) / "unchanged.txt").write_bytes(b"original bytes")
                    candidate_workspace = await request("POST", "/api/v2/workspaces",
                        {"name": "Memory project", "root": project}, status=201)
                    candidate_session = await request("POST", "/api/v2/sessions",
                        {"workspace_id": candidate_workspace["id"], "title": "Memory run"}, status=201)

                    async def restarted_memory(operation, **fields):
                        return await memory(operation, instance=restarted_instance, **fields)

                    await self.check_memory_candidates(restarted_memory, directory, project,
                                                       candidate_workspace["id"], candidate_session["id"])
                shutdown = await request("POST", "/desktop/v1/shutdown", {
                    "protocol_version": 1, "request_id": "exit_reopened", "action": "cancel_and_exit"})
                for _ in range(50):
                    if shutdown["safe_to_exit"]:
                        break
                    await asyncio.sleep(0.02)
                    shutdown = await request("GET", "/desktop/v1/shutdown")
                self.assertTrue(shutdown["safe_to_exit"])
                await asyncio.wait_for(child.wait(), 10)
                self.assertEqual(child.returncode, 0)
            finally:
                if child.returncode is None:
                    child.kill()
                await asyncio.wait_for(child.wait(), 5)


if __name__ == "__main__":
    unittest.main()
