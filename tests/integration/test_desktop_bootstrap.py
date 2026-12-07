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
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.storage import MigrationError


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
    async def test_actual_entrypoint_handshake_ready_single_instance_and_safe_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            startup = {"protocol_version": 1, "launch_id": "launch", "token": "a" * 64,
                       "supported_versions": {key: [value] for key, value in VERSIONS.items()},
                       "required_capabilities": ["desktop.lifecycle", "projection.read", "run.observe"]}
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
                self.assertEqual((await request("GET", "/workbench/v1/workspaces"))["items"], [workspace])
                self.assertEqual((await request("GET", "/api/v2/sessions"))["items"], [created])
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
