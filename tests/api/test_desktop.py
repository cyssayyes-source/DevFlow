from dataclasses import replace
import unittest

from contracts.desktop_v1 import desktop_to_json
from contracts.validation import ContractError
from devflow.api.desktop import (
    ActiveRun, DesktopProtocolError, DesktopSession, DrainFacts, HandshakeDecoder,
    ShutdownEvidence, StartupEvidence, encode_handshake, verify_listening,
)
from devflow.runtime.health import HealthGate


VERSIONS = {"api": 2, "event": 2, "hitl": 1, "question": 1, "tools": 2, "graph": 1}
TOKEN = "ab" * 32
HEADER = "Bearer " + TOKEN


def startup(**changes):
    value = {"protocol_version": 1, "launch_id": "launch_one", "token": TOKEN,
             "supported_versions": {key: [value] for key, value in VERSIONS.items()}, "required_capabilities": ["run.control"]}
    value.update(changes)
    return value


class Runtime:
    def __init__(self, health):
        self.health = health
        self.started = False
        self.requests = []
        self.active = (ActiveRun("run_waiting", "waiting_input", "paused"),)
        self.drain = DrainFacts(False, False, False, False, False, False, False)
        self.references = ()

    def startup_evidence(self):
        return StartupEvidence(self.health.snapshot().revision, True, True, True, self.started)

    def request_shutdown(self, request_id):
        self.requests.append(request_id)

    def shutdown_evidence(self, request_id):
        return ShutdownEvidence(request_id, self.active, self.drain, self.references)


class DesktopSessionTests(unittest.TestCase):
    def setUp(self):
        self.health = HealthGate()
        self.runtime = Runtime(self.health)
        self.session = DesktopSession(self.health, self.runtime, versions=VERSIONS, capabilities=("run.control",))
        self.request = desktop_to_json("StartupRequest", startup())
        self.listening = self.session.accept_startup(self.request, host="127.0.0.1", port=23456)

    def test_one_shot_fragmented_frame_and_replay_rejection(self):
        frame = encode_handshake("StartupRequest", startup())
        decoder = HandshakeDecoder()
        result = None
        for byte in frame:
            result = decoder.feed(bytes([byte]))
        self.assertEqual(result, self.request)
        decoder.finish()
        with self.assertRaises(DesktopProtocolError):
            decoder.feed(frame)
        with self.assertRaises(DesktopProtocolError):
            self.session.accept_startup(self.request, host="127.0.0.1", port=23456)

    def test_frame_bounds_trailing_data_and_eof(self):
        for frame in (b"\0\0\0\0", (16385).to_bytes(4, "big"), b"\0\0\0\1{}"):
            with self.subTest(frame=frame), self.assertRaises(DesktopProtocolError):
                HandshakeDecoder().feed(frame)
        decoder = HandshakeDecoder()
        self.assertIsNone(decoder.feed(b"\0\0"))
        with self.assertRaises(DesktopProtocolError):
            decoder.finish()

    def test_handshake_binding_verifies_every_signed_field(self):
        response = desktop_to_json("Listening", self.listening)
        binding = verify_listening(self.request, response)
        self.assertEqual(binding.host, "127.0.0.1")
        self.assertEqual(binding.token, TOKEN)
        self.assertNotIn(TOKEN, repr(binding))
        for changes in ({"launch_id": "other"}, {"port": 23457}, {"instance_id": "other"}):
            with self.subTest(changes=changes), self.assertRaises(DesktopProtocolError):
                verify_listening(self.request, desktop_to_json("Listening", {**self.listening, **changes}))
        for host in ("localhost", "https://example.com", "0.0.0.0"):
            session = DesktopSession(self.health, self.runtime, versions=VERSIONS, capabilities=())
            with self.subTest(host=host), self.assertRaises(ContractError):
                session.accept_startup(self.request, host=host, port=23456)

    def test_authentication_and_revocation_do_not_echo_token(self):
        self.session.authenticate(HEADER)
        for header in (None, "Bearer " + "00" * 32, HEADER + "\n", "Basic " + TOKEN):
            with self.subTest(header=header), self.assertRaises(DesktopProtocolError) as error:
                self.session.authenticate(header)
            self.assertNotIn(TOKEN, str(error.exception))
        self.session.revoke()
        with self.assertRaises(DesktopProtocolError):
            self.session.authenticate(HEADER)

    def test_ready_requires_current_health_and_completed_startup(self):
        self.assertEqual(self.listening["phase"], "listening")
        self.assertFalse(self.session.readiness(HEADER)["admission_open"])
        self.health.finish_reconcile(self.health.snapshot().revision)
        self.assertFalse(self.session.readiness(HEADER)["admission_open"])
        self.runtime.started = True
        self.assertEqual(self.session.readiness(HEADER)["phase"], "ready")
        old = self.runtime.startup_evidence()
        self.runtime.startup_evidence = lambda: old
        self.health.storage_fault("INJECTED")
        self.assertFalse(self.session.readiness(HEADER)["admission_open"])
        self.health.finish_reconcile(self.health.begin_reconcile())
        self.assertFalse(self.session.readiness(HEADER)["admission_open"])

    def test_incompatible_control_version_never_opens_admission(self):
        request = startup(supported_versions={**startup()["supported_versions"], "hitl": [2]})
        session = DesktopSession(self.health, self.runtime, versions=VERSIONS, capabilities=("run.control",))
        response = session.accept_startup(desktop_to_json("StartupRequest", request), host="127.0.0.1", port=23456)
        self.assertFalse(response["compatible"])
        self.health.finish_reconcile(self.health.snapshot().revision)
        self.runtime.started = True
        self.assertFalse(session.readiness(HEADER)["admission_open"])

    def test_shutdown_includes_paused_wait_and_requires_verified_drain(self):
        command = desktop_to_json("ShutdownRequest", {"protocol_version": 1, "request_id": "stop_one", "action": "cancel_and_exit"})
        result = self.session.request_shutdown(HEADER, command)
        self.assertEqual(result["active_runs"][0]["pause_status"], "paused")
        self.assertFalse(result["safe_to_exit"])
        self.assertIn("desktop_shutdown", self.health.snapshot().maintenance_reasons)
        self.runtime.active = ()
        self.assertFalse(self.session.shutdown_status(HEADER)["safe_to_exit"])
        self.runtime.drain = DrainFacts(True, True, True, True, True, True, True)
        self.assertFalse(self.session.shutdown_status(HEADER)["safe_to_exit"])
        self.runtime.references = ("evidence_drain",)
        self.assertTrue(self.session.shutdown_status(HEADER)["safe_to_exit"])
        self.assertFalse(self.session.readiness(HEADER)["admission_open"])
        self.session.request_shutdown(HEADER, command)
        other = desktop_to_json("ShutdownRequest", {"protocol_version": 1, "request_id": "stop_other", "action": "cancel_and_exit"})
        with self.assertRaises(DesktopProtocolError):
            self.session.request_shutdown(HEADER, other)

    def test_failed_stop_request_retains_admission_hold_and_mismatched_evidence_fails(self):
        def fail(request_id):
            raise RuntimeError("storage unavailable")
        self.runtime.request_shutdown = fail
        command = desktop_to_json("ShutdownRequest", {"protocol_version": 1, "request_id": "stop_one", "action": "cancel_and_exit"})
        with self.assertRaises(RuntimeError):
            self.session.request_shutdown(HEADER, command)
        self.assertIn("desktop_shutdown", self.health.snapshot().maintenance_reasons)
        original = self.runtime.shutdown_evidence("stop_one")
        self.runtime.shutdown_evidence = lambda _: replace(original, request_id="wrong_request")
        with self.assertRaises(DesktopProtocolError):
            self.session.shutdown_status(HEADER)


if __name__ == "__main__":
    unittest.main()
