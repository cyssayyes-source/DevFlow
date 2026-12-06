import base64
import csv
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from devflow.runtime.ports.validation_facts import EnvironmentSelection, EvidenceDocument, ValidationFactsError, ValidationLimits
from devflow.tools.validation_documents import canonical_document, read_document
from devflow.tools.validation_environment import PythonEnvironmentCollector, environment_from_document, verify_environment
from devflow.tools.validation_environment import _Capture


@unittest.skipUnless(os.name == "nt", "Actual Windows environment file identity")
class ValidationEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.metadata = self.root / "demo_package-1.0.dist-info"
        self.metadata.mkdir()
        (self.root / "demo_package").mkdir()
        (self.root / "demo_package" / "__init__.py").write_bytes(b"VALUE = 1\n")
        (self.metadata / "METADATA").write_bytes(b"Metadata-Version: 2.1\nName: demo-package\nVersion: 1.0\n\n")
        self.record()

    def record(self, extra=()):
        rows = []
        for relative in ("demo_package/__init__.py", f"{self.metadata.name}/METADATA", *extra):
            content = (self.root / relative).read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            rows.append((relative, "sha256=" + digest, len(content)))
        rows.append((f"{self.metadata.name}/RECORD", "", ""))
        output = io.StringIO(newline="")
        csv.writer(output, lineterminator="\n").writerows(rows)
        (self.metadata / "RECORD").write_bytes(output.getvalue().encode())

    def capture(self, selection=None, limits=None):
        with patch.object(sys, "path", [str(self.root)]):
            return PythonEnvironmentCollector(selection=selection or EnvironmentSelection(distributions=("demo-package",)),
                                              limits=limits).capture_current()

    def test_current_process_identity_and_actual_runtime_are_captured(self):
        facts = self.capture(EnvironmentSelection(environment_names=("PYTHONUTF8",), configuration=(("runner.mode", "unittest"),)))
        document = read_document(facts.document)
        self.assertEqual(facts.process.pid, os.getpid())
        self.assertEqual(facts.executable, sys.executable)
        self.assertEqual(facts.version, sys.version)
        self.assertEqual(document["runtime"]["sys_path"], [str(self.root)])
        self.assertEqual(document["runtime"]["prefix"], sys.prefix)
        self.assertEqual(document["runtime"]["flags"]["optimize"], sys.flags.optimize)
        self.assertIs(document["runtime"]["flags"]["dev_mode"], sys.flags.dev_mode)
        self.assertIs(document["runtime"]["flags"]["safe_path"], sys.flags.safe_path)
        self.assertEqual(document["runtime"]["cwd"], os.getcwd())
        self.assertEqual(document["selection"]["configuration"], [["runner.mode", "unittest"]])
        self.assertEqual(document["omitted_distributions"][0]["name"], "demo-package")
        self.assertIn("selected_distributions_only", document["limitations"])
        self.assertEqual(environment_from_document(facts.document), facts)
        verify_environment(facts)

    def test_full_selected_install_bytes_and_record_are_verified(self):
        facts = self.capture()
        dependency = read_document(facts.document)["distributions"][0]
        self.assertEqual(dependency["status"], "verified")
        self.assertEqual(dependency["version"], "1.0")
        self.assertEqual(len(dependency["files"]), 3)
        self.assertEqual(dependency["uncertainty_reasons"], [])
        file = next(item for item in dependency["files"] if item["record_path"] == "demo_package/__init__.py")
        self.assertEqual(file["sha256"], hashlib.sha256(b"VALUE = 1\n").hexdigest())
        self.assertEqual(read_document(facts.document)["omitted_distributions"], [])

    def test_changed_install_is_not_accepted_from_unchanged_version_metadata(self):
        before = self.capture()
        (self.root / "demo_package" / "__init__.py").write_bytes(b"VALUE = 2\n")
        after = self.capture()
        dependency = read_document(after.document)["distributions"][0]
        self.assertEqual(dependency["version"], "1.0")
        self.assertEqual(dependency["status"], "unknown")
        self.assertIn("DISTRIBUTION_RECORD_MISMATCH", after.uncertainty_reasons)
        self.assertNotEqual(before.fingerprint.sha256, after.fingerprint.sha256)

    def test_metadata_change_between_inventory_and_record_reads_is_uncertain(self):
        original_read = _Capture.read
        changed = False

        def read_and_change(capture, path):
            nonlocal changed
            result = original_read(capture, path)
            if path == self.metadata / "METADATA" and not changed:
                changed = True
                path.write_bytes(b"Metadata-Version: 2.1\nName: demo-package\nVersion: 2.0\n\n")
                self.record()
            return result

        collector = PythonEnvironmentCollector(selection=EnvironmentSelection(distributions=("demo-package",)))
        with patch.object(sys, "path", [str(self.root)]), patch.object(_Capture, "read", new=read_and_change):
            observed = collector.capture_current()
        dependency = read_document(observed.document)["distributions"][0]
        self.assertEqual(dependency["version"], "1.0")
        self.assertEqual(dependency["status"], "unknown")
        self.assertIn("DISTRIBUTION_METADATA_CHANGED", observed.uncertainty_reasons)
        with patch.object(sys, "path", [str(self.root)]):
            self.assertIn("DISTRIBUTION_METADATA_CHANGED", collector.capture_current().uncertainty_reasons)

    def test_missing_record_distribution_and_editable_are_uncertain(self):
        (self.metadata / "RECORD").unlink()
        facts = self.capture(EnvironmentSelection(distributions=("demo-package", "missing")))
        self.assertIn("DISTRIBUTION_RECORD_MISSING", facts.uncertainty_reasons)
        self.assertIn("DISTRIBUTION_MISSING", facts.uncertainty_reasons)
        (self.metadata / "direct_url.json").write_text('{"dir_info":{"editable":true},"url":"file:///ignored"}')
        self.record((f"{self.metadata.name}/direct_url.json",))
        facts = self.capture()
        self.assertIn("DISTRIBUTION_EDITABLE", facts.uncertainty_reasons)
        self.assertNotIn("file:///ignored", facts.document.content.decode())

    def test_duplicate_record_paths_and_outside_install_are_rejected(self):
        original = (self.metadata / "RECORD").read_bytes()
        (self.metadata / "RECORD").write_bytes(original + original.splitlines()[0] + b"\n")
        facts = self.capture()
        self.assertIn("DISTRIBUTION_RECORD_INVALID", facts.uncertainty_reasons)
        (self.metadata / "RECORD").write_bytes(b"../outside.txt,,\n")
        facts = self.capture()
        self.assertIn("DISTRIBUTION_RECORD_INVALID", facts.uncertainty_reasons)

    def test_byte_and_entry_limits_cannot_claim_complete_install(self):
        for limits in (ValidationLimits(max_file_bytes=8), ValidationLimits(max_entries=1),
                       ValidationLimits(max_total_bytes=1)):
            with self.subTest(limits=limits):
                facts = self.capture(limits=limits)
                self.assertTrue(set(facts.uncertainty_reasons) & {"FILE_BYTE_LIMIT", "ENTRY_LIMIT", "TOTAL_BYTE_LIMIT", "DISTRIBUTION_MISSING"})
                self.assertNotEqual(read_document(facts.document)["distributions"][0]["status"], "verified")

    def test_secret_environment_names_and_configuration_are_refused(self):
        for selection in (EnvironmentSelection(environment_names=("API_KEY",)),
                          EnvironmentSelection(environment_names=("PATH", "PATH")),
                          EnvironmentSelection(configuration=(("api_key", "secret"),)),
                          EnvironmentSelection(distributions=("Demo-Package", "demo_package")),
                          EnvironmentSelection(version="other")):
            with self.subTest(selection=selection), self.assertRaises(ValidationFactsError):
                PythonEnvironmentCollector(selection=selection)
        with patch.dict(os.environ, {"API_KEY": "do-not-capture", "PYTHONUTF8": "1"}):
            facts = self.capture(EnvironmentSelection(environment_names=("PYTHONUTF8",)))
        self.assertNotIn(b"do-not-capture", facts.document.content)
        self.assertEqual(read_document(facts.document)["environment"], [{"name": "PYTHONUTF8", "state": "present", "value": "1"}])

    def test_intermediate_environment_change_is_sticky_when_restored(self):
        collector = PythonEnvironmentCollector(selection=EnvironmentSelection(distributions=("demo-package",)))
        with patch.object(sys, "path", [str(self.root)]):
            before = collector.capture_current()
            (self.root / "demo_package" / "__init__.py").write_bytes(b"VALUE = 2\n")
            changed = collector.capture_current()
            (self.root / "demo_package" / "__init__.py").write_bytes(b"VALUE = 1\n")
            restored = collector.capture_current()
        self.assertIn("ENVIRONMENT_CHANGED", changed.uncertainty_reasons)
        self.assertIn("ENVIRONMENT_CHANGED", restored.uncertainty_reasons)
        self.assertIn("DISTRIBUTION_RECORD_MISMATCH", restored.uncertainty_reasons)
        self.assertEqual(before.fingerprint, restored.fingerprint)
        self.assertNotEqual(before.document, restored.document)

    def test_decoder_rejects_unknown_fields_bad_counts_and_naked_hash_tampering(self):
        facts = self.capture()
        with self.assertRaises(ValidationFactsError):
            verify_environment(replace(facts, executable_sha256="a" * 64))
        with self.assertRaises(ValidationFactsError):
            verify_environment(replace(facts, fingerprint=EvidenceDocument(b"{}")))
        for mutate in (
            lambda doc: doc.update(extra=True),
            lambda doc: doc.update(fingerprint_sha256="a" * 64),
            lambda doc: doc["process"].update(pid=True),
            lambda doc: doc["runtime"]["flags"].update(optimize=1.0),
            lambda doc: doc["distributions"][0].update(files=[]),
            lambda doc: doc["selection"].update(environment_names=["API_KEY"]),
        ):
            document = json.loads(facts.document.content)
            mutate(document)
            with self.subTest(document=document.keys()), self.assertRaises(ValueError):
                environment_from_document(canonical_document(document))


if __name__ == "__main__":
    unittest.main()
