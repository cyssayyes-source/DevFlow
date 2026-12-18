"""Real-filesystem artifact integrity and publication boundary tests."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import validate
from contracts.runtime_v2 import validate_artifact_projection
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactError, ArtifactIntegrityError,
    ArtifactLimitExceeded, ArtifactRecord,
)


class Registry:
    def __init__(self) -> None:
        self.records: dict[str, ArtifactRecord] = {}

    def get_artifact(self, artifact_id: str) -> ArtifactRecord | None:
        return self.records.get(artifact_id)

    def register(self, record: ArtifactRecord) -> None:
        self.records[record.reference.artifact_id] = record


class ArtifactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.registry = Registry()
        self.store = LocalArtifactStore(self.root, self.registry, max_bytes=1024)

    def path(self, record: ArtifactRecord) -> Path:
        return self.root / (record.reference.artifact_id + ".blob")

    def raw(self, content: bytes = b"private-project-secret\x00\xff\r\n") -> ArtifactRecord:
        record = self.store.publish_raw("run_1", content)
        self.registry.register(record)
        return record

    def test_binary_roundtrip_matches_frozen_wire_reference(self) -> None:
        content = bytes(range(256)) + b"test-secret\x00\r\n"
        record = self.raw(content)
        self.assertEqual(hashlib.sha256(content).hexdigest(), record.reference.sha256)
        self.assertEqual(content, self.store.read_internal(record.reference, run_id="run_1"))
        validate("tools.schema.json", asdict(record.reference), "ArtifactRef")
        self.assertNotIn("path", asdict(record.reference))

    def test_publication_requires_business_registration_before_read(self) -> None:
        record = self.store.publish_raw("run_1", b"not-registered")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(record.reference, run_id="run_1")

    def test_projection_separate_identity_and_raw_display_denied(self) -> None:
        raw = self.raw()
        projection = self.store.publish_projection(
            "run_1", b"[redacted]", projection_rule_version=1,
            source_artifact_id=raw.reference.artifact_id,
        )
        self.registry.register(projection)
        def metadata(record: ArtifactRecord) -> dict:
            return {
                "id": record.reference.artifact_id, "run_id": record.run_id,
                "content_hash": record.reference.sha256, "size": record.reference.size_bytes,
                "classification": record.reference.classification,
                "source_artifact_id": record.source_artifact_id,
                "projection_rule_version": record.projection_rule_version,
            }
        validate_artifact_projection(metadata(raw), metadata(projection))
        self.assertNotEqual(raw.reference.artifact_id, projection.reference.artifact_id)
        self.assertEqual(b"[redacted]", self.store.read_projection(projection.reference.artifact_id, run_id="run_1"))
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_projection(raw.reference.artifact_id, run_id="run_1")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(replace(raw.reference, classification="redacted_projection"), run_id="run_1")

    def test_wrong_run_and_unregistered_ids_denied(self) -> None:
        raw = self.raw()
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(raw.reference, run_id="run_other")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_projection("missing", run_id="run_1")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.publish_projection("run_other", b"text", projection_rule_version=1, source_artifact_id=raw.reference.artifact_id)

    def test_missing_and_corrupt_content_fail_explicitly(self) -> None:
        raw = self.raw(b"original")
        self.path(raw).write_bytes(b"tampered")
        with self.assertRaises(ArtifactIntegrityError):
            self.store.read_internal(raw.reference, run_id="run_1")
        self.path(raw).unlink()
        with self.assertRaises(ArtifactIntegrityError):
            self.store.read_internal(raw.reference, run_id="run_1")

    def test_reference_substitution_is_not_authorization(self) -> None:
        raw = self.raw()
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(replace(raw.reference, sha256="0" * 64), run_id="run_1")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(replace(raw.reference, size_bytes=0), run_id="run_1")

    def test_byte_limits_and_empty_artifact(self) -> None:
        with self.assertRaises(ArtifactLimitExceeded):
            self.store.publish_raw("run_1", b"x" * 1025)
        with self.assertRaises(TypeError):
            self.store.publish_raw("run_1", bytearray(b"mutable"))
        raw = self.raw(b"")
        self.assertEqual(b"", self.store.read_internal(raw.reference, run_id="run_1"))
        self.assertEqual(1024, self.raw(b"x" * 1024).reference.size_bytes)

    def test_traversal_rejected_before_registry_lookup(self) -> None:
        for identity in ("../raw", "a/b", "a\\b", "C:raw", "a\x00b"):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.store.read_projection(identity, run_id="run_1")

    def test_concurrent_publication_keeps_distinct_immutable_objects(self) -> None:
        barrier = threading.Barrier(8)
        content = b"same bytes"

        def publish(_: int) -> ArtifactRecord:
            barrier.wait(timeout=5)
            return self.store.publish_raw("run_1", content)

        with ThreadPoolExecutor(max_workers=8) as pool:
            records = list(pool.map(publish, range(8)))
        self.assertEqual(8, len({record.reference.artifact_id for record in records}))
        for record in records:
            self.registry.register(record)
            self.assertEqual(content, self.store.read_internal(record.reference, run_id="run_1"))
        self.assertEqual(8, len(list(self.root.iterdir())))

    def test_fsync_failure_does_not_publish_or_leave_temporary_content(self) -> None:
        with patch("devflow.infrastructure.artifacts.store.os.fsync", side_effect=OSError("injected")):
            with self.assertRaises(ArtifactError):
                self.store.publish_raw("run_1", b"content")
        self.assertEqual([], list(self.root.iterdir()))

    def test_id_collision_never_replaces_original(self) -> None:
        with patch("devflow.infrastructure.artifacts.store.uuid4") as identifier:
            identifier.return_value.hex = "a" * 32
            first = self.raw(b"first")
            with self.assertRaises(ArtifactError):
                self.store.publish_raw("run_1", b"second")
        self.assertEqual(b"first", self.store.read_internal(first.reference, run_id="run_1"))
        self.assertEqual(1, len(list(self.root.iterdir())))

    def test_extra_hardlink_is_not_private_artifact(self) -> None:
        raw = self.raw()
        os.link(self.path(raw), self.root / "unexpected-link")
        with self.assertRaises(ArtifactIntegrityError):
            self.store.read_internal(raw.reference, run_id="run_1")

    def test_invalid_projection_metadata_and_missing_source(self) -> None:
        raw = self.raw()
        with self.assertRaises(ValueError):
            self.store.publish_projection("run_1", b"text", projection_rule_version=0, source_artifact_id=raw.reference.artifact_id)
        with self.assertRaises(ArtifactAccessDenied):
            self.store.publish_projection("run_1", b"text", projection_rule_version=1, source_artifact_id="missing")
        self.assertEqual([self.path(raw)], list(self.root.iterdir()))

    def test_symlink_blob_is_rejected(self) -> None:
        raw = self.raw()
        target = self.root / "target"
        self.path(raw).rename(target)
        try:
            self.path(raw).symlink_to(target)
        except OSError as error:
            self.skipTest(f"Host does not permit test symlinks: {error.winerror if hasattr(error, 'winerror') else error.errno}")
        with self.assertRaises(ArtifactIntegrityError):
            self.store.read_internal(raw.reference, run_id="run_1")


if __name__ == "__main__":
    unittest.main()
