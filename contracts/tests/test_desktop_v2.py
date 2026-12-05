import copy
import unittest

from contracts import desktop_v1, desktop_v2
from contracts.validation import ContractError


def startup():
    return {"protocol_version": 2, "launch_id": "launch", "token": "ab" * 32,
            "supported_versions": {key: [1] for key in ("api", "event", "hitl", "question", "tools", "graph")},
            "required_capabilities": ["desktop.lifecycle", "desktop.owner_watch"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}


class DesktopV2Tests(unittest.TestCase):
    def test_roundtrip_and_frozen_v1_remains_separate(self):
        request = startup()
        encoded = desktop_v2.desktop_to_json("StartupRequest", request)
        self.assertEqual(desktop_v2.desktop_from_json("StartupRequest", encoded), request)
        with self.assertRaises(ContractError):
            desktop_v2.desktop_from_json("StartupRequest", encoded.decode().encode("utf-16"))
        with self.assertRaises(ContractError):
            desktop_v1.desktop_from_json("StartupRequest", encoded)
        request.pop("owner_watch")
        request["protocol_version"] = 1
        encoded = desktop_v1.desktop_to_json("StartupRequest", request)
        with self.assertRaises(ContractError):
            desktop_v2.desktop_from_json("StartupRequest", encoded)

    def test_fixed_pipe_exact_integers_and_required_attestation(self):
        cases = []
        for descriptor in (0, 1, 2, 4, True, 3.0, "3"):
            value = startup()
            value["owner_watch"]["descriptor"] = descriptor
            cases.append(value)
        for version in (True, 2.0, "2", 1):
            value = startup()
            value["protocol_version"] = version
            cases.append(value)
        value = startup()
        value["required_capabilities"] = ["desktop.lifecycle"]
        cases.append(value)
        value = startup()
        value["owner_watch"]["verified"] = True
        cases.append(value)
        value = startup()
        value["supported_versions"]["api"] = [1.0]
        cases.append(value)
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ContractError):
                desktop_v2.desktop_to_json("StartupRequest", value)
        encoded = desktop_v2.desktop_to_json("StartupRequest", startup())
        for replacement in (b'"descriptor":3.0', b'"descriptor":3e0'):
            with self.assertRaises(ContractError):
                desktop_v2.desktop_from_json("StartupRequest", encoded.replace(b'"descriptor":3', replacement))

    def test_listening_requires_verified_owner_and_bound_schema(self):
        request = startup()
        response = {"protocol_version": 2, "launch_id": request["launch_id"], "instance_id": "instance",
                    "host": "127.0.0.1", "port": 12345, "phase": "listening", "compatible": True,
                    "versions": {key: 1 for key in request["supported_versions"]},
                    "capabilities": request["required_capabilities"], "proof": "0" * 64,
                    "owner_watch": {**request["owner_watch"], "verified": True}}
        desktop_v2.desktop_to_json("Listening", response)
        for field, value in (("verified", False), ("descriptor", 4), ("transport", "pid")):
            changed = copy.deepcopy(response)
            changed["owner_watch"][field] = value
            with self.assertRaises(ContractError):
                desktop_v2.desktop_to_json("Listening", changed)
        with self.assertRaises(ContractError):
            desktop_v2.desktop_from_json("StartupRequest", b'{"protocol_version":2,"protocol_version":2}')
