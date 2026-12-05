from contextlib import closing
import base64
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from contracts.desktop_v2 import desktop_to_json
from devflow.api.desktop import verify_listening
from devflow.bootstrap import VERSIONS
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from tests.runtime.support import RuntimeFixture


NODE_BACKEND_FIXTURE = r"""
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const http=require('node:http');
function request(binding,token,method,route,body){return new Promise((resolve,reject)=>{
 const payload=body===undefined?null:JSON.stringify(body);
 const headers={Authorization:`Bearer ${token}`};
 if(payload){headers['Content-Type']='application/json';headers['Content-Length']=Buffer.byteLength(payload);}
 const req=http.request({host:binding.host,port:binding.port,path:route,method,headers},res=>{
  let text='';res.on('data',part=>text+=part);res.on('end',()=>{
   if(res.statusCode!==200){reject(new Error(`HTTP ${res.statusCode}`));return;}
   try{resolve(JSON.parse(text));}catch(error){reject(error);}
  });
 });req.setTimeout(4000,()=>req.destroy(new Error('request timeout')));req.on('error',reject);req.end(payload);
});}
(async()=>{
const startup=JSON.parse(process.argv[4]);const mode=process.argv[5];
const child=spawn(process.argv[1],['-c',process.argv[2],'--desktop','--data-dir',process.argv[3],'--owner-fd','3'],
 {windowsHide:true,stdio:['pipe','pipe','pipe','pipe']});
const done=once(child,'exit');const timer=setTimeout(()=>child.kill(),20000);
let errors='';child.stderr.on('data',chunk=>errors+=chunk);const chunks=[];
child.stdout.on('data',chunk=>chunks.push(chunk));const ended=once(child.stdout,'end');
const bytes=Buffer.from(JSON.stringify(startup));const prefix=Buffer.alloc(4);prefix.writeUInt32BE(bytes.length);
child.stdin.end(Buffer.concat([prefix,bytes]));
let result={};
try{
 await ended;const frame=Buffer.concat(chunks);
 if(frame.length===0){result={empty:true};}
 else{
  if(frame.readUInt32BE(0)!==frame.length-4)throw new Error('frame length');
  const document=frame.subarray(4).toString('utf8');const listening=JSON.parse(document);
  const readiness=await request(listening,startup.token,'GET','/desktop/v1/readiness');
  result={document,readiness};
  if(mode==='normal'){
   let status=await request(listening,startup.token,'POST','/desktop/v1/shutdown',
    {protocol_version:1,request_id:'explicit_exit',action:'cancel_and_exit'});
   for(let count=0;!status.safe_to_exit&&count<100;count++){
    await new Promise(resolve=>setTimeout(resolve,20));
    status=await request(listening,startup.token,'GET','/desktop/v1/shutdown');
   }
   if(!status.safe_to_exit)throw new Error('not safe');result.shutdown=status;
  }else if(mode==='payload'){child.stdio[3].write('invalid');}
  else{child.stdio[3].destroy();}
 }
 const [code,signal]=await done;result={...result,code,signal,errors};
}finally{
 clearTimeout(timer);child.stdio[3].destroy();
 if(child.exitCode===null&&child.signalCode===null){child.kill();await done;}
}
console.log(JSON.stringify(result));
})().catch(error=>{console.error(String(error));process.exitCode=1});
"""


@unittest.skipUnless(sys.platform == "win32", "Real Windows owner pipe and supervisor")
class OwnerBootstrapTests(RuntimeFixture, unittest.TestCase):
    def startup(self):
        return {"protocol_version": 2, "launch_id": "owner_integration", "token": "ab" * 32,
                "supported_versions": {key: [value] for key, value in VERSIONS.items()},
                "required_capabilities": ["desktop.lifecycle", "projection.read", "desktop.owner_watch"],
                "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}

    def program(self):
        return "import sys,runpy; sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + "; runpy.run_module('devflow',run_name='__main__')"

    def launch(self, directory, mode, *, legacy=False):
        startup = self.startup()
        if legacy:
            startup["protocol_version"] = 1
            startup.pop("owner_watch")
            startup["required_capabilities"].remove("desktop.owner_watch")
        # This test loads workspace code; C owns the separate installed-wheel test.
        program = self.program()
        completed = subprocess.run([shutil.which("node"), "-e", NODE_BACKEND_FIXTURE,
                                    sys._base_executable, program, str(directory), json.dumps(startup), mode],
                                   capture_output=True, text=True, timeout=25)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        if not legacy:
            binding = verify_listening(desktop_to_json("StartupRequest", startup),
                                       result["document"].encode(), protocol_version=2)
            self.assertTrue(binding.compatible)
            self.assertEqual(result["readiness"]["phase"], "ready")
            self.assertEqual(result["readiness"]["protocol_version"], 1)
        return result

    def test_owner_eof_and_payload_stop_actual_backend_then_restart(self):
        for mode in ("eof", "payload"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                result = self.launch(directory, mode)
                self.assertEqual((result["code"], result["errors"]), (0, ""))
                with closing(sqlite3.connect(Path(directory) / "business.sqlite3")) as connection:
                    evidence = connection.execute("SELECT request_id,document FROM backend_lifecycle_evidence WHERE kind='shutdown'").fetchall()
                    self.assertEqual(len(evidence), 1)
                    self.assertTrue(evidence[0][0].startswith("owner_"))
                    self.assertTrue(json.loads(evidence[0][1])["reservations_settled"])
                with DataDirectoryLease(Path(directory)):
                    pass
                restarted = self.launch(directory, "normal")
                self.assertEqual(restarted["code"], 0)
                self.assertTrue(restarted["shutdown"]["safe_to_exit"])

    def test_safe_shutdown_closes_reader_without_owner_eof(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.launch(directory, "normal")
            self.assertEqual((result["code"], result["errors"]), (0, ""))
            self.assertTrue(result["shutdown"]["safe_to_exit"])
            self.assertEqual(result["shutdown"]["request_id"], "explicit_exit")

    def test_started_run_retains_claim_and_requires_restart_reconciliation(self):
        self.setup_runtime()
        identity = self.scheduler.schedule(self.new_run()["id"])
        self.lease.close()
        result = self.launch(self.root, "eof")
        self.assertEqual(result["code"], 0)
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT status,result_message_id FROM runs WHERE id=?", (identity.run_id,)).fetchone()
            self.assertEqual(tuple(run), ("cancelling", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (identity.run_id,)).fetchone()[0], 1)
            evidence = connection.execute("SELECT document FROM backend_lifecycle_evidence WHERE kind='shutdown'").fetchone()
            self.assertFalse(json.loads(evidence[0])["reservations_settled"])
        second = self.launch(self.root, "eof")
        self.assertEqual(second["code"], 0)
        with self.db.snapshot() as connection:
            transitions = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM run_events WHERE type='run.status_changed'")]
            self.assertTrue(any(item["to"] == "recovery_required" for item in transitions))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    def test_v2_entry_rejects_legacy_handshake_without_downgrade(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.launch(directory, "eof", legacy=True)
            self.assertTrue(result["empty"])
            self.assertEqual(result["code"], 1)
            self.assertNotIn("ab" * 32, result["errors"])
            self.assertFalse((Path(directory) / "business.sqlite3").exists())

    def test_owner_loss_during_database_lock_stops_without_fabricated_evidence(self):
        script = r"""
const {spawn}=require('node:child_process');const {once}=require('node:events');
(async()=>{
const child=spawn(process.argv[1],['-c',process.argv[2],'--desktop','--data-dir',process.argv[3],'--owner-fd','3'],
 {windowsHide:true,stdio:['pipe','pipe','pipe','pipe']});
const done=once(child,'exit');const timer=setTimeout(()=>child.kill(),18000);
let errors='';child.stderr.on('data',part=>errors+=part);let chunks=[];child.stdout.on('data',part=>chunks.push(part));
const end=once(child.stdout,'end');const document=Buffer.from(process.argv[4]);const size=Buffer.alloc(4);size.writeUInt32BE(document.length);
child.stdin.end(Buffer.concat([size,document]));await end;
console.log(Buffer.concat(chunks).toString('base64'));
process.stdin.once('data',()=>child.stdio[3].destroy());process.stdin.resume();
const [code,signal]=await done;clearTimeout(timer);child.stdio[3].destroy();process.stdin.pause();
console.log(JSON.stringify({code,signal,errors}));
})().catch(error=>{console.error(String(error));process.exitCode=1});
"""
        with tempfile.TemporaryDirectory() as directory:
            startup = self.startup()
            node = subprocess.Popen([shutil.which("node"), "-e", script, sys._base_executable,
                                     self.program(), directory, json.dumps(startup)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                frame = base64.b64decode(node.stdout.readline().strip())
                verify_listening(desktop_to_json("StartupRequest", startup), frame[4:], protocol_version=2)
                with closing(sqlite3.connect(Path(directory) / "business.sqlite3", isolation_level=None)) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    node.stdin.write("close\n")
                    node.stdin.flush()
                    output, error = node.communicate(timeout=14)
                    result = json.loads(output.strip())
                    self.assertEqual((node.returncode, error, result["code"]), (0, "", 0))
                    self.assertEqual(result["errors"], "")
                    self.assertEqual(connection.execute("SELECT count(*) FROM backend_lifecycle_evidence WHERE kind='shutdown'").fetchone()[0], 0)
                    with DataDirectoryLease(Path(directory)):
                        pass
                    connection.execute("ROLLBACK")
                self.assertEqual(self.launch(directory, "normal")["code"], 0)
            finally:
                if node.poll() is None:
                    node.kill()
                    node.communicate(timeout=5)
