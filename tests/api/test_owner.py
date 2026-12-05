import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from contracts import desktop_v2
from contracts.validation import ContractError
from devflow.api.desktop import DesktopProtocolError, DesktopSession, encode_handshake, verify_listening
from devflow.api.owner import OwnerPipeError, OwnerWatch
from devflow.runtime.health import HealthGate
from tests.api.test_desktop import Runtime, VERSIONS, TOKEN, HEADER


def startup():
    return {"protocol_version": 2, "launch_id": "launch_owner", "token": TOKEN,
            "supported_versions": {key: [value] for key, value in VERSIONS.items()},
            "required_capabilities": ["desktop.owner_watch"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}


class OwnerSessionTests(unittest.TestCase):
    def test_verified_object_required_mixed_versions_and_domain_rejected(self):
        health = HealthGate()
        runtime = Runtime(health)
        with self.assertRaises(DesktopProtocolError):
            DesktopSession(health, runtime, versions=VERSIONS, capabilities=("desktop.owner_watch",))
        with patch("devflow.api.owner._verify_windows_pipe"), patch("os.set_inheritable"), patch("os.set_blocking"), \
                patch("os.read", side_effect=BlockingIOError), patch("os.close"):
            owner = OwnerWatch(3)
            session = DesktopSession(health, runtime, versions=VERSIONS,
                                     capabilities=("desktop.owner_watch",), owner_watch=owner)
            request = desktop_v2.desktop_to_json("StartupRequest", startup())
            response = session.accept_startup(request, host="127.0.0.1", port=12345)
            document = desktop_v2.desktop_to_json("Listening", response)
            self.assertTrue(verify_listening(request, document, protocol_version=2).compatible)
            self.assertEqual(encode_handshake("Listening", response, protocol_version=2)[4:], document)
            with self.assertRaises(ContractError):
                verify_listening(request, document)
            unsigned = {key: value for key, value in response.items() if key != "proof"}
            canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()
            response["proof"] = hmac.new(bytes.fromhex(TOKEN), b"devflow-desktop-listening-v1\0" + canonical, hashlib.sha256).hexdigest()
            with self.assertRaises(DesktopProtocolError):
                verify_listening(request, desktop_v2.desktop_to_json("Listening", response), protocol_version=2)
            owner.close()

    def test_loss_preserves_existing_shutdown_identity_and_fences_admission(self):
        health = HealthGate()
        runtime = Runtime(health)
        session = DesktopSession(health, runtime, versions=VERSIONS, capabilities=())
        request = {key: value for key, value in startup().items() if key != "owner_watch"}
        request.update(protocol_version=1, required_capabilities=[])
        from contracts.desktop_v1 import desktop_to_json
        session.accept_startup(desktop_to_json("StartupRequest", request), host="127.0.0.1", port=12345)
        session.request_shutdown(HEADER, desktop_to_json("ShutdownRequest", {
            "protocol_version": 1, "request_id": "existing_exit", "action": "cancel_and_exit"}))
        session.owner_lost()
        self.assertEqual(runtime.requests, ["existing_exit", "existing_exit"])
        self.assertIn("desktop_owner_lost", health.snapshot().maintenance_reasons)


class OwnerWatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_error_notifies_once_and_ordinary_cancel_leaves_no_task(self):
        with patch("devflow.api.owner._verify_windows_pipe"), patch("os.set_inheritable"), patch("os.set_blocking"), \
                patch("os.read", side_effect=BlockingIOError), patch("os.close") as close:
            owner = OwnerWatch(3)
            callbacks = []
            task = asyncio.create_task(owner.wait_lost(lambda: callbacks.append("lost")))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(callbacks, [])
            with patch("os.read", side_effect=OSError):
                self.assertEqual(await owner.wait_lost(lambda: callbacks.append("lost")), "OWNER_PIPE_FAILED")
            self.assertEqual(callbacks, ["lost"])
            owner.close()
            owner.close()
            close.assert_called_once_with(3)

    def test_wrong_descriptor_rejected_before_io(self):
        for descriptor in (0, 1, 2, 4, True, 3.0):
            with self.subTest(descriptor=descriptor), self.assertRaises(OwnerPipeError):
                OwnerWatch(descriptor)


NODE_PIPE_FIXTURE = r"""
const {spawn}=require('node:child_process');
const {once}=require('node:events');
(async()=>{
const child=spawn(process.argv[1],['-c',process.argv[2],...process.argv.slice(4)],
 {windowsHide:true,stdio:['pipe','pipe','pipe','pipe']});
const done=once(child,'exit'); let output='', errors=''; let fired=false;
child.stderr.on('data',chunk=>errors+=chunk);
child.stdout.on('data',chunk=>{output+=chunk;if(!fired && /READY\r?\n/.test(output)){
 fired=true;if(process.argv[3]==='eof')child.stdio[3].destroy();
 if(process.argv[3]==='payload')child.stdio[3].write('x');
}});
child.stdin.end(); const timer=setTimeout(()=>child.kill(),10000);
const [code,signal]=await done;clearTimeout(timer);child.stdio[3].destroy();
console.log(JSON.stringify({code,signal,output,errors}));
})().catch(error=>{console.error(String(error));process.exitCode=1});
"""


@unittest.skipUnless(sys.platform == "win32", "Actual inherited Windows CRT pipe")
class WindowsOwnerPipeTests(unittest.TestCase):
    def run_child(self, source, mode="normal", *arguments):
        program = "import sys; sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + "\n" + source
        result = subprocess.run([shutil.which("node"), "-e", NODE_PIPE_FIXTURE, sys._base_executable,
                                 program, mode, *arguments], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_real_inherited_pipe_eof_payload_and_noninheritability(self):
        source = """
import asyncio,os,threading
from devflow.api.owner import OwnerWatch
async def main():
 owner=OwnerWatch(3)
 assert not os.get_inheritable(3)
 print('READY',flush=True)
 calls=[]
 result=await owner.wait_lost(lambda:calls.append('loss'))
 assert calls==['loss']
 owner.close()
 assert len(threading.enumerate())==1
 print(result,flush=True)
asyncio.run(main())
"""
        for mode, expected in (("eof", "OWNER_PIPE_EOF"), ("payload", "OWNER_PIPE_PAYLOAD_FORBIDDEN")):
            with self.subTest(mode=mode):
                result = self.run_child(source, mode)
                self.assertEqual(result["code"], 0, result)
                self.assertIn(expected, result["output"])

    def test_real_standard_alias_regular_file_and_invalid_handle_rejected(self):
        source = """
import os,sys
from devflow.api.owner import OwnerWatch,OwnerPipeError
if sys.argv[1]=='alias': os.dup2(0,3)
elif sys.argv[1]=='file':
 descriptor=os.open(sys.argv[2],os.O_RDONLY)
 os.dup2(descriptor,3)
 if descriptor!=3:os.close(descriptor)
else: os.close(3)
try: OwnerWatch(3)
except OwnerPipeError as error: print(error.code,flush=True)
else: raise AssertionError('invalid owner accepted')
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ordinary.txt"
            path.touch()
            for kind in ("alias", "file", "invalid"):
                with self.subTest(kind=kind):
                    result = self.run_child(source, "normal", kind, str(path))
                    self.assertEqual(result["code"], 0, result)
                    expected = {"alias": "OWNER_PIPE_STANDARD_ALIAS", "file": "OWNER_PIPE_REQUIRED",
                                "invalid": "OWNER_PIPE_UNAVAILABLE"}[kind]
                    self.assertEqual(result["output"].strip(), expected)

    def test_normal_shutdown_cancels_watcher_with_parent_writer_still_open(self):
        result = self.run_child("""
import asyncio,os,threading
from devflow.api.owner import OwnerWatch
async def main():
 owner=OwnerWatch(3)
 task=asyncio.create_task(owner.wait_lost(lambda:None))
 await asyncio.sleep(0.05)
 task.cancel()
 try:await task
 except asyncio.CancelledError:pass
 owner.close()
 assert len(threading.enumerate())==1
 print('CLOSED',flush=True)
asyncio.run(main())
""")
        self.assertEqual(result["code"], 0, result)
        self.assertIn("CLOSED", result["output"])
