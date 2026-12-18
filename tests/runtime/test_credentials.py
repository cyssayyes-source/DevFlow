from dataclasses import FrozenInstanceError, replace
import pickle
from threading import Event, Thread
import unittest

from devflow.infrastructure.credentials import TrustedCredentialResolver
from devflow.application.common.credentials import (
    CredentialBindingRejected, CredentialUnavailable, ProviderBinding,
    SecretValue, canonicalize_endpoint,
)


def binding(**changes):
    values = {
        "config_id": "provider_config_1", "config_version": 1,
        "provider_id": "openai", "api_profile": "openai.responses.v1",
        "endpoint": "https://api.openai.com/v1", "credential_ref": "vault:openai_1",
    }
    return ProviderBinding(**(values | changes))


class CredentialBindingTests(unittest.TestCase):
    def setUp(self):
        self.reads = []
        self.binding = binding()

        def read(reference):
            self.reads.append(reference)
            return "fake-test-secret"

        self.resolver = TrustedCredentialResolver([self.binding], secret_reader=read)

    def test_immutable_non_secret_binding_and_canonical_endpoint(self):
        current = binding(endpoint="HTTPS://API.OPENAI.COM:443/v1/")
        self.assertEqual(self.binding, current)
        with self.assertRaises(FrozenInstanceError):
            current.config_version = 2
        self.assertNotIn("fake-test-secret", repr(current))
        self.assertEqual("fake-test-secret", self.resolver.resolve(current).reveal())
        self.assertEqual(["vault:openai_1"], self.reads)

    def test_all_binding_substitutions_fail_before_secret_read(self):
        substitutions = [
            {"config_id": "unknown"}, {"config_version": 2},
            {"endpoint": "https://other.example/v1"}, {"endpoint": "https://api.openai.com/other"},
            {"credential_ref": "vault:other"}, {"trusted_local_development": True},
            {"provider_id": "deepseek", "api_profile": "deepseek.chat-completions.v1"},
        ]
        for changes in substitutions:
            with self.subTest(changes=changes):
                with self.assertRaises(CredentialBindingRejected):
                    self.resolver.resolve(replace(self.binding, **changes))
        self.assertEqual([], self.reads)

    def test_revoke_and_config_change_invalidate_old_binding(self):
        self.resolver.revoke(self.binding.config_id, expected_version=1)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.resolve(self.binding)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.register(self.binding)
        newer = replace(self.binding, config_version=2, credential_ref="vault:replacement")
        self.resolver.register(newer)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.resolve(self.binding)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.revoke(newer.config_id, expected_version=1)
        self.assertEqual("fake-test-secret", self.resolver.resolve(newer).reveal())
        self.assertEqual(["vault:replacement"], self.reads)

    def test_same_version_definition_cannot_be_replaced(self):
        self.resolver.register(self.binding)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.register(replace(self.binding, credential_ref="vault:other"))
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.revoke("unknown", expected_version=1)
        with self.assertRaises(CredentialBindingRejected):
            self.resolver.revoke(self.binding.config_id, expected_version=True)

    def test_provider_profiles_and_purpose_are_explicit(self):
        for changes in (
            {"provider_id": "anthropic"}, {"api_profile": "openai.chat-completions.v1"},
            {"provider_id": "deepseek"}, {"purpose": "probe"}, {"purpose": "models-list"},
            {"config_version": True}, {"config_version": 0}, {"config_version": 9007199254740992},
            {"config_id": "bad\nidentity"}, {"credential_ref": "a b"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                binding(**changes)

    def test_malformed_and_credential_bearing_urls_are_rejected(self):
        endpoints = [
            " https://api.example/v1", "https://api.example/v1\n", "https://api.example/\tpath",
            "https://user:password@api.example/v1", "https://user@api.example/v1",
            "https://api.example/v1?key=secret", "https://api.example/v1?",
            "https://api.example/v1#fragment", "https://api.example/v1#",
            "https://api.example\\@evil.example/v1", "https://api.example/%2e%2e/v1",
            "https://api.example/../v1", "https://api.example/./v1", "https://api.example//v1",
            "https://api.example:0/v1", "https://api.example:65536/v1", "https://api.example:/v1",
            "https://api.example:bad/v1", "file:///test", "https:///v1", "https://",
            "https://127.1/v1", "https://2130706433/v1", "https://0x7f000001/v1",
            "https://api..example/v1", "https://api.example./v1", "https://-api.example/v1",
            "https://[::1]evil/v1", "https://[::1", "https://[::1%25en0]/v1",
            "https://api.example/\u2603", "https://api.example;evil/v1",
        ]
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                binding(endpoint=endpoint)

    def test_http_is_only_explicit_local_development(self):
        for endpoint in ("http://localhost:8000/v1", "http://127.0.0.1:8000", "http://[::1]:8000/v1"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    binding(endpoint=endpoint)
                self.assertEqual(endpoint, binding(endpoint=endpoint, trusted_local_development=True).endpoint)
        for endpoint in ("http://api.example/v1", "http://192.168.1.2/v1", "http://localhost.evil/v1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                binding(endpoint=endpoint, trusted_local_development=True)
        with self.assertRaises(ValueError):
            binding(trusted_local_development=1)

    def test_canonical_ipv6_and_root_endpoints(self):
        self.assertEqual("https://[::1]/v1", canonicalize_endpoint("https://[0:0:0:0:0:0:0:1]:443/v1/"))
        self.assertEqual("https://api.example", canonicalize_endpoint("https://api.example/"))
        self.assertEqual("https://api.example:8443/v1", canonicalize_endpoint("https://api.example:8443/v1"))

    def test_reader_failure_does_not_leak_secret_in_error(self):
        def broken(reference):
            raise RuntimeError("secret-reader-private-value")

        resolver = TrustedCredentialResolver([self.binding], secret_reader=broken)
        with self.assertRaises(CredentialUnavailable) as result:
            resolver.resolve(self.binding)
        self.assertNotIn("secret-reader-private-value", str(result.exception))
        self.assertTrue(result.exception.__suppress_context__)

    def test_missing_and_header_unsafe_secrets_fail(self):
        for value in (None, b"fake", "", "fake\nheader", "fake secret", "\u2603", "a" * 65537):
            with self.subTest(type=type(value).__name__):
                resolver = TrustedCredentialResolver([self.binding], secret_reader=lambda ref: value)
                with self.assertRaises(CredentialUnavailable):
                    resolver.resolve(self.binding)

    def test_secret_formatting_and_serialization_are_redacted(self):
        secret = SecretValue("fake-test-secret")
        for formatted in (repr(secret), str(secret), f"{secret}", repr({"key": secret})):
            self.assertNotIn("fake-test-secret", formatted)
            self.assertIn("redacted", formatted)
        with self.assertRaises(TypeError):
            pickle.dumps(secret)

    def test_reader_reentrant_revocation_is_rechecked(self):
        def read(reference):
            resolver.revoke(self.binding.config_id, expected_version=1)
            return "fake-test-secret"

        resolver = TrustedCredentialResolver([self.binding], secret_reader=read)
        with self.assertRaises(CredentialBindingRejected):
            resolver.resolve(self.binding)

    def test_read_and_revocation_have_serialized_order(self):
        entered, release, revoke_started, revoke_finished = (Event() for _ in range(4))
        results, failures = [], []

        def read(reference):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test barrier timed out")
            return "fake-test-secret"

        resolver = TrustedCredentialResolver([self.binding], secret_reader=read)

        def resolve():
            try:
                results.append(resolver.resolve(self.binding))
            except Exception as exc:
                failures.append(exc)

        def revoke():
            revoke_started.set()
            resolver.revoke(self.binding.config_id, expected_version=1)
            revoke_finished.set()

        reader = Thread(target=resolve)
        revoker = Thread(target=revoke)
        reader.start()
        try:
            self.assertTrue(entered.wait(5))
            revoker.start()
            self.assertTrue(revoke_started.wait(5))
            self.assertFalse(revoke_finished.is_set())
        finally:
            release.set()
            reader.join(5)
            if revoker.ident is not None:
                revoker.join(5)
        self.assertFalse(reader.is_alive())
        self.assertFalse(revoker.is_alive())
        self.assertEqual([], failures)
        self.assertEqual(1, len(results))
        self.assertTrue(revoke_finished.is_set())
        with self.assertRaises(CredentialBindingRejected):
            resolver.resolve(self.binding)
