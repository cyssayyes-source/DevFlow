"""Actual owner-pipe CLI registration and prepare, without a generation grant."""

import base64
from contextlib import closing
import http.client
import json
from pathlib import Path
import queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from contracts.desktop_generation_v1 import generation_from_json
from contracts.desktop_profiles_v1 import profiles_from_json
from contracts.desktop_v2 import desktop_to_json
from devflow.api.desktop import verify_listening
from devflow.bootstrap import VERSIONS
from devflow.infrastructure.sqlite.instance import DataDirectoryLease


_NODE_OWNER = r"""
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const readline=require('node:readline');
(async()=>{
 const args=['-c',process.argv[2],'--desktop','--data-dir',process.argv[3],'--owner-fd','3'];
 if(process.argv[5]==='readonly')args.push('--desktop-readonly-agent');
 if(process.argv[5]==='logical')args.push('--desktop-logical-agent');
 if(process.argv[5]==='compaction')args.push('--desktop-compaction-agent');
 const child=spawn(process.argv[1],args,{windowsHide:true,stdio:['pipe','pipe','pipe','pipe']});
 const exited=once(child,'exit');
 const timer=setTimeout(()=>child.kill(),90000);
 let errors='';const chunks=[];
 child.stderr.on('data',chunk=>{errors+=chunk;if(errors.length>65536)child.kill();});
 child.stdout.on('data',chunk=>chunks.push(chunk));
 const output=once(child.stdout,'end');
 const input=readline.createInterface({input:process.stdin});
 input.on('line',line=>{if(line==='kill')child.kill();else child.stdio[3].destroy();});
 input.on('close',()=>child.stdio[3].destroy());
 const document=Buffer.from(process.argv[4]);const length=Buffer.alloc(4);length.writeUInt32BE(document.length);
 child.stdin.end(Buffer.concat([length,document]));
 try{
  await output;
  console.log(JSON.stringify({kind:'listening',frame:Buffer.concat(chunks).toString('base64')}));
  const [code,signal]=await exited;
  console.log(JSON.stringify({kind:'exit',code,signal,errors}));
 }finally{
  clearTimeout(timer);child.stdio[3].destroy();input.close();process.stdin.destroy();
  if(child.exitCode===null&&child.signalCode===null){child.kill();await exited;}
 }
})().catch(error=>{console.error(String(error));process.exitCode=1;});
"""


class _OwnedChild:
    def __init__(self, directory, startup, mode):
        self.token = startup["token"]
        self.messages = queue.Queue()
        # The real interpreter avoids Windows venv redirector pipe inheritance.
        # This audit guard observes only forbidden outbound connections, not secrets.
        program = (
            "import sys,runpy\n"
            "sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + "\n"
            "def guard(event,args):\n"
            " if event=='socket.connect' and args[1][0] not in ('127.0.0.1','::1'):\n"
            "  raise AssertionError('UNEXPECTED_OUTBOUND_CONNECTION')\n"
            " if event=='socket.getaddrinfo' and args[0] not in (None,'localhost','127.0.0.1','::1'):\n"
            "  raise AssertionError('UNEXPECTED_OUTBOUND_LOOKUP')\n"
            "sys.addaudithook(guard)\n"
            "runpy.run_module('devflow',run_name='__main__')\n"
        )
        self.process = subprocess.Popen([shutil.which("node"), "-e", _NODE_OWNER,
            sys._base_executable, program, str(directory), json.dumps(startup), mode],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8")
        self.reader = threading.Thread(target=self._read, name="readonly-owner-output")
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            try:
                self.messages.put(json.loads(line))
            except ValueError:
                self.messages.put({"kind": "invalid-output"})

    def receive(self, kind, timeout=20):
        value = self.messages.get(timeout=timeout)
        if value.get("kind") != kind:
            raise AssertionError("Unexpected CLI output kind: " + str(value.get("kind")))
        return value

    def cleanup(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.write("owner-eof\n")
                self.process.stdin.flush()
                self.process.wait(timeout=15)
            except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
                if self.process.poll() is None:
                    self.process.stdin.write("kill\n")
                    self.process.stdin.flush()
                    self.process.wait(timeout=10)
        self.reader.join(timeout=5)
        if self.reader.is_alive():
            raise AssertionError("Original CLI output reader did not stop")
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            pipe.close()


@unittest.skipUnless(sys.platform == "win32", "Actual Windows owner pipe and read-only desktop")
class ReadonlyDesktopBootstrapTests(unittest.TestCase):
    def launch(self, directory, *, readonly=True):
        startup = {"protocol_version": 2, "launch_id": "readonly_bootstrap", "token": "bc" * 32,
            "supported_versions": {key: [value] for key, value in VERSIONS.items()},
            "required_capabilities": ["desktop.lifecycle", "desktop.owner_watch"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}
        child = _OwnedChild(directory, startup, "readonly" if readonly else "metadata")
        self.addCleanup(child.cleanup)
        frame = base64.b64decode(child.receive("listening")["frame"], validate=True)
        if not frame:
            result = child.receive("exit")
            self.fail("CLI did not listen: " + json.dumps(result).replace(child.token, "[token]"))
        self.assertGreater(len(frame), 4, "CLI did not provide a listening frame")
        self.assertEqual(int.from_bytes(frame[:4], "big"), len(frame) - 4)
        child.binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:], protocol_version=2)
        child.listening = json.loads(frame[4:])
        self.assertTrue(child.binding.compatible)
        self.assertEqual(self.exchange(child, "GET", "/desktop/v1/readiness")["phase"], "ready")
        return child

    def exchange(self, child, method, route, body=None, *, status=200, kind=None):
        payload = None if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + child.token}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        with closing(http.client.HTTPConnection(child.binding.host, child.binding.port, timeout=15)) as connection:
            connection.request(method, route, payload, headers)
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data.decode(errors="replace").replace(child.token, "[token]"))
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertNotIn(child.token.encode(), data)
        if kind is not None:
            return (profiles_from_json if route.startswith("/desktop-profiles/") else generation_from_json)(kind, data)
        return json.loads(data)

    def profile(self, child, operation, body, kind):
        result = self.exchange(child, "POST", "/desktop-profiles/v1/" + operation,
            {"instance_id": child.listening["instance_id"], **body}, kind=kind)
        self.assertEqual(result["selection_mode"], "current_on_prepare")
        return result

    def stop(self, child, directory, request_id):
        status = self.exchange(child, "POST", "/desktop/v1/shutdown",
            {"protocol_version": 1, "request_id": request_id, "action": "cancel_and_exit"})
        deadline = time.monotonic() + 15
        while not status["safe_to_exit"] and time.monotonic() < deadline:
            time.sleep(0.02)
            status = self.exchange(child, "GET", "/desktop/v1/shutdown")
        self.assertTrue(status["safe_to_exit"])
        self.assertTrue(status["evidence_refs"])
        result = child.receive("exit")
        self.assertEqual((result["code"], result["signal"], result["errors"]), (0, None, ""))
        self.assertEqual(child.process.wait(timeout=5), 0)
        self.assertEqual(child.process.stderr.read(), "")
        child.cleanup()
        with DataDirectoryLease(Path(directory)):
            pass

    def assert_no_execution(self, directory, *, intent_count):
        with closing(sqlite3.connect(Path(directory) / "business.sqlite3")) as connection:
            for table in ("runs", "workspace_claims", "model_steps", "model_attempts", "tool_calls", "graph_segments"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope LIKE 'run_credential:%'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_creation_intents").fetchone()[0], intent_count)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_creation_intents WHERE status<>'revoked'").fetchone()[0], 0)

    def prepare(self, child, session_id, record, key):
        model = record["model_profile"]
        body = {"instance_id": child.listening["instance_id"], "session_id": session_id,
            "idempotency_key": key, "confirmation_scope": "original_native_window",
            "request": {"text": "Inspect the original workspace", "execution_mode": "controlled_local",
                "model": {name: model[name] for name in ("provider_id", "api_profile", "model_id")}
                    | {"configuration_ref": record["proposal"]["config_id"]},
                "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 50000,
                    "max_output_tokens_per_attempt": 4096, "max_active_seconds": 600,
                    "deadline_seconds": 1200, "max_graph_steps": 100}}}
        prepared = self.exchange(child, "POST", "/desktop-generation/v1/prepare", body, kind="PreparedGeneration")
        self.assertTrue(prepared["status"]["confirmable"])
        self.assertEqual(prepared["request"], body["request"])
        for key in ("profile_id", "profile_version", "profile_sha256", "provider_binding", "model_profile", "tool_catalog", "capabilities"):
            self.assertEqual(prepared[key], record[key], key)
        self.assertEqual((prepared["status"]["run"], prepared["status"]["credential_state"],
            prepared["status"]["authorization"], prepared["status"]["execution"]),
            (None, "absent", "unconsumed", "not_started"))
        revoked = self.exchange(child, "POST", "/desktop-generation/v1/revoke", {
            "instance_id": child.listening["instance_id"], "intent": prepared["intent"],
            "expected_run_version": None, "idempotency_key": "revoke_" + body["idempotency_key"]}, kind="GenerationStatus")
        self.assertEqual((revoked["state"], revoked["run"], revoked["credential_state"]), ("revoked", None, "absent"))
        self.assertFalse(revoked["confirmable"])
        return prepared

    def test_readonly_cli_registers_prepares_and_reopens_without_execution(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        project = self.enterContext(tempfile.TemporaryDirectory(prefix="devflow-readonly-project-"))
        marker = Path(project) / "original.txt"
        marker.write_bytes(b"No generated changes")
        child = self.launch(directory)
        self.assertTrue({"desktop-profiles.v1", "desktop-generation.v1"} <= set(child.listening["capabilities"]))
        self.assertIn("run.control", child.listening["capabilities"])
        self.assertNotIn("run.recover", child.listening["capabilities"])
        empty = self.profile(child, "list", {"after": "", "limit": 50}, "ProfilePage")
        self.assertEqual((empty["items"], empty["next_after"]), ([], None))
        command = {"idempotency_key": "original_configuration", "proposal": {
            "config_id": "readonly_config", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "intentionally_absent",
            "model_id": "readonly-test-model", "thinking": False, "streaming": False}}
        registered = self.profile(child, "register", command, "MutationResult")
        record = registered["record"]
        self.assertEqual(record["proposal"]["endpoint"], "https://example.invalid/v1")
        self.assertEqual(record["policy"]["max_output_tokens"], 4096)
        self.assertEqual(record["policy"]["policy_id"], "desktop-readonly-v2")
        self.assertEqual(record["model_profile"]["adapter_version"], "langchain_models_v1")
        get = {"config_id": "readonly_config", "version": None}
        self.assertEqual(self.profile(child, "get", get, "RecordResult")["record"], record)
        history = {"config_id": "readonly_config", "after_version": 0, "limit": 50}
        self.assertEqual(self.profile(child, "history", history, "ProfileHistory")["items"], [record])
        self.assertEqual(self.profile(child, "resolve-register", command, "MutationResult"), registered)
        workspace = self.exchange(child, "POST", "/api/v2/workspaces", {"name": "Original", "root": project}, status=201)
        session = self.exchange(child, "POST", "/api/v2/sessions", {"workspace_id": workspace["id"], "title": "No generation grant"}, status=201)
        first = self.prepare(child, session["id"], record, "first_intent")
        self.assert_no_execution(directory, intent_count=1)
        self.stop(child, directory, "first_exit")
        with closing(sqlite3.connect(Path(directory) / "business.sqlite3")) as connection:
            availability = connection.execute("SELECT * FROM tool_availability ORDER BY tool_id,version").fetchall()
            self.assertEqual({(row[1], row[3], row[4]) for row in availability},
                             {(record["tool_catalog"]["version"], "enabled", 2)})
            self.assertEqual(len(availability), 3)
        reopened = self.launch(directory)
        self.assertNotEqual(reopened.listening["instance_id"], child.listening["instance_id"])
        page = self.profile(reopened, "list", {"after": "", "limit": 50}, "ProfilePage")
        self.assertEqual(page["items"], [record])
        self.assertEqual(self.profile(reopened, "get", get, "RecordResult")["record"], record)
        self.assertEqual(self.profile(reopened, "resolve-register", command, "MutationResult")["receipt"], registered["receipt"])
        second = self.prepare(reopened, session["id"], record, "fresh_intent")
        self.assertNotEqual(second["intent"]["intent_id"], first["intent"]["intent_id"])
        self.assert_no_execution(directory, intent_count=2)
        self.stop(reopened, directory, "second_exit")
        with closing(sqlite3.connect(Path(directory) / "business.sqlite3")) as connection:
            self.assertEqual(connection.execute("SELECT * FROM tool_availability ORDER BY tool_id,version").fetchall(), availability)
        self.assertEqual(marker.read_bytes(), b"No generated changes")

    def test_metadata_default_does_not_advertise_or_enable_agent_routes(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        child = self.launch(directory, readonly=False)
        self.assertTrue({"desktop-profiles.v1", "desktop-generation.v1", "desktop-profiles.v2",
                         "desktop-generation.v2", "logical-observation.v1"}.isdisjoint(child.listening["capabilities"]))
        self.assertNotIn("run.control", child.listening["capabilities"])
        self.assertNotIn("run.recover", child.listening["capabilities"])
        for route in ("/desktop-profiles/v1/list", "/desktop-generation/v1/prepare",
                      "/desktop-profiles/v2/list", "/desktop-generation/v2/prepare"):
            self.assertEqual(self.exchange(child, "POST", route, {}, status=503), {"error_code": "SERVICE_UNAVAILABLE"})
        self.assert_no_execution(directory, intent_count=0)
        self.stop(child, directory, "metadata_exit")

    def test_readonly_cli_requires_original_owner_before_boot(self):
        with tempfile.TemporaryDirectory() as directory:
            program = "import sys,runpy;sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + ";runpy.run_module('devflow',run_name='__main__')"
            result = subprocess.run([sys._base_executable, "-c", program, "--desktop", "--data-dir", directory,
                "--desktop-readonly-agent"], input=b"", capture_output=True, timeout=15)
            self.assertEqual((result.returncode, result.stdout, result.stderr.splitlines()),
                (1, b"", [b"DEVFLOW_BACKEND_STARTUP_OR_RUNTIME_FAILED"]))
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
