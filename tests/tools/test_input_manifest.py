from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.validation_facts import (
    EvidenceDocument, ManifestSelection, ValidationFactsError, ValidationLimits,
)
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.input_manifest import ManifestCollector, validate_input_manifest
from devflow.tools.validation_documents import canonical_document, read_document


@unittest.skipUnless(os.name == "nt", "Real Windows input manifest collection")
class InputManifestTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.workspace = WindowsWorkspace(self.root, max_file_bytes=1024)

    def collector(self, selection=None, **options):
        return ManifestCollector(self.workspace,
                                 selection=selection or ManifestSelection("tests", (".",)),
                                 access_guard=options.pop("access_guard", lambda path, operation: True),
                                 checkpoint=options.pop("checkpoint", lambda: None),
                                 limits=options.pop("limits", ValidationLimits(max_file_bytes=1024)), **options)

    def test_untracked_bytes_and_explicit_exclusion_are_bound_without_gitignore(self):
        (self.root / ".gitignore").write_bytes(b"untracked.bin\n")
        (self.root / "untracked.bin").write_bytes(b"\x00\xff\r\n")
        (self.root / "empty").write_bytes(b"")
        (self.root / "output").mkdir()
        (self.root / "output" / "report").write_bytes(b"not-input")
        selection = ManifestSelection("tests", (".",), ("absent",), ("output",))
        result = self.collector(selection).capture()
        entries = {entry.path: entry for entry in result.entries}
        self.assertEqual(set(entries), {".gitignore", "untracked.bin", "empty", "absent"})
        self.assertEqual(entries["untracked.bin"].sha256, hashlib.sha256(b"\x00\xff\r\n").hexdigest())
        self.assertEqual((entries["absent"].state, entries["absent"].sha256), ("absent", None))
        self.assertEqual((entries["empty"].state, entries["empty"].sha256),
                         ("present", hashlib.sha256(b"").hexdigest()))
        self.assertEqual(result.coverage, "complete")
        self.assertFalse(json.loads(result.document.content)["atomic_snapshot"])
        self.assertEqual(result.input_fingerprint, self.collector(selection).capture().input_fingerprint)
        validate_input_manifest(result)

    def test_exact_files_can_be_captured_without_recursive_roots(self):
        (self.root / "selected.py").write_bytes(b"print('test')")
        (self.root / "outside.py").write_bytes(b"not-selected")
        result = self.collector(ManifestSelection("exact", (), ("missing.py", "selected.py"))).capture()
        self.assertEqual([entry.path for entry in result.entries], ["missing.py", "selected.py"])
        self.assertEqual(result.coverage, "complete")

    def test_selection_canonical_rules_aliases_and_required_exclusions_rejected(self):
        selections = [ManifestSelection("tests", ("..",)), ManifestSelection("tests", ("b", "a")),
                      ManifestSelection("tests", (".", "a")), ManifestSelection("tests", ("a", "A")),
                      ManifestSelection("tests", (".",), ("out/config.py",), ("out",)),
                      ManifestSelection("tests", ("src",), (), ("out",)),
                      ManifestSelection("tests", (".",), version="other"), ManifestSelection("tests", ())]
        for selection in selections:
            with self.subTest(selection=selection), self.assertRaises((ValidationFactsError, WorkspaceError)):
                self.collector(selection)

    def test_limit_and_denial_remain_sticky_on_later_clean_capture(self):
        (self.root / "a").write_bytes(b"a")
        (self.root / "b").write_bytes(b"b")
        denied = {"b"}
        collector = self.collector(access_guard=lambda path, operation: path not in denied)
        first = collector.capture()
        self.assertEqual(first.coverage, "incomplete")
        self.assertEqual(next(entry for entry in first.entries if entry.path == "b").state, "unknown")
        denied.clear()
        second = collector.capture()
        self.assertEqual(second.coverage, "incomplete")
        self.assertIn("ACCESS_DENIED:b", second.uncertainty_reasons)
        bounded = self.collector(limits=ValidationLimits(max_entries=1, max_file_bytes=1024)).capture()
        self.assertEqual(bounded.coverage, "incomplete")
        self.assertTrue(any(reason.startswith("ENTRY_LIMIT:") for reason in bounded.uncertainty_reasons))

    def test_detected_transient_restore_cannot_be_erased_by_equal_bytes(self):
        target = self.root / "input.py"
        target.write_bytes(b"original")
        baseline = self.collector().capture()
        collector = self.collector()
        inspect = self.workspace.inspect_file
        changed = False
        def restore_after_read(path):
            nonlocal changed
            observation = inspect(path)
            if not changed:
                changed = True
                old = target.stat()
                target.write_bytes(b"temporary")
                target.write_bytes(b"original")
                os.utime(target, ns=(old.st_atime_ns, old.st_mtime_ns + 10_000_000))
            return observation
        with patch.object(self.workspace, "inspect_file", side_effect=restore_after_read):
            result = collector.capture()
        self.assertEqual(result.input_fingerprint, baseline.input_fingerprint)
        self.assertEqual(result.observed_changes, ("input.py",))
        self.assertIn("CHANGED_DURING_CAPTURE", result.uncertainty_reasons)
        self.assertEqual(collector.capture().observed_changes, ("input.py",))
        self.assertEqual(collector.capture().coverage, "incomplete")

    def test_change_observed_between_captures_survives_restored_bytes(self):
        target = self.root / "input.py"
        target.write_bytes(b"original")
        collector = self.collector()
        baseline = collector.capture()
        target.write_bytes(b"temporary")
        middle = collector.capture()
        target.write_bytes(b"original")
        final = collector.capture()
        self.assertEqual(final.input_fingerprint, baseline.input_fingerprint)
        for observed in (middle, final):
            self.assertEqual(observed.observed_changes, ("input.py",))
            self.assertEqual(observed.coverage, "incomplete")

    def test_initial_sample_is_validated_and_changes_cannot_be_removed(self):
        (self.root / "input.py").write_bytes(b"original")
        manifest = self.collector().capture()
        for update in (
            {"path": "../outside"}, {"sha256": "invalid"}, {"size_bytes": False},
            {"identity": {"volume": True, "file_id": 1}}, {"sha256": "a" * 64},
        ):
            document = read_document(manifest.document)
            document["initial_entries"][0].update(update)
            with self.subTest(update=update), self.assertRaises((ValidationFactsError, WorkspaceError)):
                validate_input_manifest(replace(manifest, document=canonical_document(document)))

    def test_added_and_removed_files_between_samples_are_retained(self):
        (self.root / "old.py").write_bytes(b"old")
        collector = self.collector()
        sample = collector._sample
        called = 0
        def sample_then_change(*args):
            nonlocal called
            value = sample(*args)
            called += 1
            if called == 1:
                (self.root / "old.py").unlink()
                (self.root / "new.py").write_bytes(b"new")
            return value
        with patch.object(collector, "_sample", side_effect=sample_then_change):
            result = collector.capture()
        entries = {entry.path: entry for entry in result.entries}
        self.assertEqual(entries["old.py"].state, "absent")
        self.assertEqual(entries["new.py"].state, "present")
        self.assertEqual(set(result.observed_changes), {"old.py", "new.py"})
        self.assertEqual(result.coverage, "incomplete")

    def test_byte_limit_is_unknown_and_hardlinks_are_not_read(self):
        (self.root / "large").write_bytes(b"a" * 1025)
        (self.root / "linked").write_bytes(b"secret")
        os.link(self.root / "linked", self.root / "alias")
        result = self.collector().capture()
        self.assertTrue(all(entry.state == "unknown" for entry in result.entries))
        self.assertEqual(result.coverage, "incomplete")
        self.assertIn("FILE_BYTE_LIMIT:large", result.uncertainty_reasons)
        self.assertIn("UNSUPPORTED_INPUT:alias", result.uncertainty_reasons)

    def test_total_limit_refuses_read_before_consuming_oversized_input(self):
        (self.root / "input").write_bytes(b"12345")
        collector = self.collector(limits=ValidationLimits(max_file_bytes=1024, max_total_bytes=4))
        with patch.object(self.workspace, "inspect_file", side_effect=AssertionError("Must not read")):
            result = collector.capture()
        self.assertEqual(result.entries[0].state, "unknown")
        self.assertEqual(result.coverage, "incomplete")

    def test_cancellation_does_not_return_partial_success(self):
        def cancelled():
            raise RuntimeError("cancelled")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.collector(checkpoint=cancelled).capture()

    def test_document_and_hash_bindings_are_recomputed(self):
        (self.root / "input").write_bytes(b"input")
        result = self.collector().capture()
        altered = replace(result, entries=(replace(result.entries[0], sha256="0" * 64),))
        with self.assertRaisesRegex(ValidationFactsError, "MISMATCH"):
            validate_input_manifest(altered)
        with self.assertRaises(ValidationFactsError):
            validate_input_manifest(replace(result, document=EvidenceDocument(result.document.content + b" ")))


if __name__ == "__main__":
    unittest.main()
