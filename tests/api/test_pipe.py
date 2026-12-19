import asyncio
import os
import sys
import time
import unittest

from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import DesktopProtocolError, DesktopSession, encode_handshake, verify_listening
from devflow.api.pipe import read_startup_pipe, write_listening_pipe
from devflow.runtime.health import HealthGate
from tests.api.test_desktop import VERSIONS, Runtime, startup


class PipeTests(unittest.TestCase):
    def pipe_with(self, frame, *, close_writer=True):
        reader, writer = os.pipe()
        os.write(writer, frame)
        if close_writer:
            os.close(writer)
        else:
            self.addCleanup(os.close, writer)
        return os.fdopen(reader, "rb", buffering=0)

    def test_read_requires_exact_frame_and_eof(self):
        frame = encode_handshake("StartupRequest", startup())
        stream = self.pipe_with(frame)
        self.assertEqual(read_startup_pipe(stream), desktop_to_json("StartupRequest", startup()))
        self.assertTrue(stream.closed)
        for invalid in (frame + frame, frame[:-1], b"\0\0\0\0", b"\xff\xff\xff\xff", b"\0\0\0\2{}"):
            with self.subTest(frame=invalid[:8]), self.assertRaises(ValueError):
                read_startup_pipe(self.pipe_with(invalid))

    def test_complete_frame_without_eof_times_out_and_closes_owned_descriptor(self):
        stream = self.pipe_with(encode_handshake("StartupRequest", startup()), close_writer=False)
        started = time.monotonic()
        with self.assertRaisesRegex(DesktopProtocolError, "HANDSHAKE_TIMEOUT"):
            read_startup_pipe(stream, timeout=0.05)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(stream.closed)

    def test_stdout_frame_is_closed_after_write(self):
        health = HealthGate()
        session = DesktopSession(health, Runtime(health), versions=VERSIONS, capabilities=())
        response = session.accept_startup(desktop_to_json("StartupRequest", startup()), host="127.0.0.1", port=12345)
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        stream = os.fdopen(writer, "wb", buffering=0)
        write_listening_pipe(stream, response)
        document = os.read(reader, 20000)
        self.assertEqual(document, encode_handshake("Listening", response))
        self.assertEqual(os.read(reader, 1), b"")
        self.assertTrue(stream.closed)

    def test_full_output_pipe_times_out_without_background_writer(self):
        health = HealthGate()
        session = DesktopSession(health, Runtime(health), versions=VERSIONS, capabilities=())
        response = session.accept_startup(desktop_to_json("StartupRequest", startup()), host="127.0.0.1", port=12345)
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        os.set_blocking(writer, False)
        while True:
            try:
                if os.write(writer, b"x" * 4096) == 0:
                    break
            except BlockingIOError:
                break
        stream = os.fdopen(writer, "wb", buffering=0)
        started = time.monotonic()
        with self.assertRaisesRegex(DesktopProtocolError, "HANDSHAKE_TIMEOUT"):
            write_listening_pipe(stream, response, timeout=0.05)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(stream.closed)


class OwnedChildPipeTests(unittest.IsolatedAsyncioTestCase):
    async def test_inherited_stdin_and_stdout_eof_while_owned_child_remains_alive(self):
        program = """
import sys, time
from contracts.validation import registry
from devflow.api.pipe import read_startup_pipe, write_listening_pipe
from devflow.api.desktop import DesktopSession
from devflow.runtime.health import HealthGate
registry()
print("ready", file=sys.stderr, flush=True)
document = read_startup_pipe(sys.stdin.buffer, timeout=2)
session = DesktopSession(HealthGate(), object(), versions={'api':2,'event':2,'hitl':1,'question':1,'tools':2,'graph':1}, capabilities=['run.control'])
response = session.accept_startup(document, host='127.0.0.1', port=12345)
write_listening_pipe(sys.stdout.buffer, response, timeout=2)
time.sleep(5)
"""
        # Windows venv redirectors may retain a duplicate inherited pipe handle.
        # Test the actual owned interpreter, retaining this environment's imports.
        executable = sys._base_executable if os.name == "nt" else sys.executable
        program = "import sys; sys.path = " + repr([os.path.abspath("backend/src"), *sys.path]) + "\n" + program
        request = encode_handshake("StartupRequest", startup())
        child = await asyncio.create_subprocess_exec(executable, "-c", program,
                                                     stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.PIPE)
        try:
            # Keep interpreter startup outside the bounded pipe exchange.
            self.assertEqual((await asyncio.wait_for(child.stderr.readline(), 30)).strip(), b"ready")
            child.stdin.write(request)
            await child.stdin.drain()
            child.stdin.close()
            await child.stdin.wait_closed()
            response = await asyncio.wait_for(child.stdout.read(), 4)
            self.assertIsNone(child.returncode)
            self.assertEqual(int.from_bytes(response[:4], "big"), len(response) - 4)
            binding = verify_listening(desktop_to_json("StartupRequest", startup()), response[4:])
            self.assertEqual(binding.port, 12345)
        finally:
            if child.returncode is None:
                child.terminate()
            await asyncio.wait_for(child.wait(), 3)
            errors = await child.stderr.read()
            self.assertEqual(errors, b"", errors.decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
