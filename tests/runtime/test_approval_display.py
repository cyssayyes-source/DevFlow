from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
import tempfile
import unittest

from contracts.approval_display_v1 import (
    approval_display_from_json, approval_display_to_json, validate_approval_display,
)
from contracts.validation import ContractError
from devflow.api.content import ProjectionContentService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.application.common.artifacts import ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded
from devflow.tools.validation import canonical_bytes


NOW = "2026-12-06T00:00:00Z"


class ApprovalDisplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.db = SqliteDatabase(root / "business.sqlite3")
        self.db.initialize()
        self.registry = SqliteArtifactRegistry(self.db)
        blobs = root / "blobs"
        blobs.mkdir()
        self.store = LocalArtifactStore(blobs, self.registry)
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace','name','C:/workspace','volume:root',?)", (NOW,))
            tx.execute("INSERT INTO sessions VALUES ('session','workspace','title',NULL,?)", (NOW,))
            tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at) "
                       "VALUES ('run','session','workspace','queued','devflow:run:run',?)", (NOW,))
            tx.commit()
        self.policy = ApprovalRedactionPolicy("approval-policy-v1", 1,
            known_secrets=("secret-do-not-display",), classified_pointers=(("/private", "project_secret"),))
        self.service = ApprovalDisplayService(self.db, self.store, self.store, policy=self.policy)

    def raw(self, arguments, *, register=True):
        record = self.store.publish_raw("run", canonical_bytes(arguments))
        if register:
            with self.db.transaction() as tx:
                self.registry.register(tx, record, kind="tool_arguments", created_at=NOW)
                tx.commit()
        return record

    def register(self, prepared):
        with self.db.transaction() as tx:
            display = self.service.register(tx, prepared, created_at=NOW)
            tx.commit()
        return display

    def test_typed_inline_fields_redact_secrets_without_mutating_original(self):
        arguments = {"operations": [{"path": "a~/b", "patch": "keep\nsecret-do-not-display\n"}],
                     "enabled": True, "count": 3, "none": None, "private": {"note": "hidden"},
                     "nested": {"api_key": "different-sensitive-value"}, "x/y~": "plain"}
        raw = self.raw(arguments)
        prepared = self.service.prepare("run", raw.reference)
        display = self.register(prepared)
        self.assertEqual(display["mode"], "inline")
        fields = {item["path"]: item["value"] for item in display["fields"]}
        self.assertEqual(fields["/operations/0/patch"], {"type": "redacted", "reason": "credential"})
        self.assertEqual(fields["/private"], {"type": "redacted", "reason": "project_secret"})
        self.assertEqual(fields["/nested/api_key"], {"type": "redacted", "reason": "credential"})
        self.assertEqual(fields["/enabled"], {"type": "boolean", "value": True})
        self.assertEqual(fields["/none"], {"type": "null"})
        self.assertEqual(fields["/x~1y~0"], {"type": "text", "value": "plain"})
        self.assertEqual(self.store.read_internal(raw.reference, run_id="run"), canonical_bytes(arguments))
        self.assertNotIn(b"hidden", canonical_bytes(display))
        display["fields"].clear()
        self.assertTrue(prepared.arguments_display["fields"])

    def test_long_patch_reference_is_complete_same_source_and_readable_through_content_api(self):
        patch = "--- a/file\n+++ b/file\n" + "+\u4e2d\U0001f600\n" * 1800
        raw = self.raw({"operations": [{"patch": patch}], "empty": []})
        prepared = self.service.prepare("run", raw.reference)
        self.assertEqual(prepared.arguments_display["mode"], "reference")
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_projection(prepared.projection.reference.artifact_id, run_id="run")
        self.register(prepared)
        record = self.registry.get_artifact(prepared.projection.reference.artifact_id)
        self.assertEqual(record.source_artifact_id, raw.reference.artifact_id)

        class Authorization:
            def authenticate(self, header):
                if header != "internal-test":
                    raise ArtifactAccessDenied("Invalid credential")

            def require_run_access(self, run_id):
                if run_id != "run":
                    raise ArtifactAccessDenied("Wrong Run")

        api = ProjectionContentService(Authorization(), self.registry, self.store)
        request = {"run_id": "run", "artifact_id": record.reference.artifact_id,
                   "sha256": record.reference.sha256, "offset": 0, "limit": 500}
        pages = []
        while True:
            page = api.read("internal-test", request)
            pages.append(page["text"])
            if page["next_offset"] is None:
                break
            request["offset"] = page["next_offset"]
        content = "".join(pages).encode()
        self.assertEqual(hashlib.sha256(content).hexdigest(), record.reference.sha256)
        document = approval_display_from_json(content)
        self.assertEqual(document["arguments_hash"], raw.reference.sha256)
        self.assertEqual(document["redaction_policy_version"], self.policy.version)
        self.assertEqual(document["fields"][0]["value"]["value"], patch)
        self.assertIn({"path": "/empty", "type": "array", "size": 0}, document["containers"])

    def test_field_overflow_empty_objects_and_secret_keys_use_complete_reference(self):
        for arguments in ({str(index): index for index in range(129)}, {}, {"empty": {}},
                          {"secret-do-not-display": "hidden"}, {"nested": {"secret-do-not-display": "hidden"}}):
            with self.subTest(kind=len(arguments)):
                raw = self.raw(arguments)
                prepared = self.service.prepare("run", raw.reference)
                display = self.register(prepared)
                self.assertEqual(display["mode"], "reference" if "nested" not in arguments else "inline")
                if prepared.projection:
                    content = self.store.read_projection(prepared.projection.reference.artifact_id, run_id="run")
                    self.assertNotIn(b"secret-do-not-display", content)
                    self.assertNotIn(b"hidden", content)
                    self.assertTrue(approval_display_from_json(content)["complete"])

    def test_bad_source_and_forged_or_uncommitted_projection_are_rejected(self):
        record = self.raw({"patch": "x" * 5000})
        for reference, run_id in ((record.reference, "other"), (replace(record.reference, sha256="0" * 64), "run"),
                                  (self.raw({"pending": True}, register=False).reference, "run")):
            with self.subTest(run_id=run_id), self.assertRaises(ArtifactAccessDenied):
                self.service.prepare(run_id, reference)
        prepared = self.service.prepare("run", record.reference)
        other_service = ApprovalDisplayService(self.db, self.store, self.store, policy=self.policy)
        for forged in (replace(prepared, _display=b'{"mode":"inline","fields":[]}'),
                       replace(prepared, redaction_policy_version="other-policy"),
                       replace(prepared, projection=replace(prepared.projection, source_artifact_id="other"))):
            with self.assertRaises(ArtifactIntegrityError), self.db.transaction() as tx:
                self.service.register(tx, forged, created_at=NOW)
        with self.assertRaises(ArtifactIntegrityError), self.db.transaction() as tx:
            other_service.register(tx, prepared, created_at=NOW)
        with self.db.transaction() as tx:
            self.service.register(tx, prepared, created_at=NOW)
        self.assertIsNone(self.registry.get_artifact(prepared.projection.reference.artifact_id))
        self.register(prepared)
        with self.assertRaises(ArtifactAccessDenied):
            self.service.prepare("run", prepared.projection.reference)

    def test_source_limits_noncanonical_json_and_numbers_are_not_silently_changed(self):
        raw = self.store.publish_raw("run", b'{ "patch": "value" }')
        with self.db.transaction() as tx:
            self.registry.register(tx, raw, kind="tool_arguments", created_at=NOW)
            tx.commit()
        with self.assertRaises(ArtifactIntegrityError):
            self.service.prepare("run", raw.reference)
        with self.assertRaises(ArtifactLimitExceeded):
            self.service.prepare("run", replace(raw.reference, size_bytes=1048577))
        unsafe = self.raw({"value": 9007199254740992})
        with self.assertRaises(ContractError):
            self.service.prepare("run", unsafe.reference)


class ApprovalDisplayContractTests(unittest.TestCase):
    def valid(self):
        return {"format": "devflow.approval-display.v1", "arguments_hash": "a" * 64,
                "redaction_policy_version": "policy-v1", "complete": True,
                "containers": [{"path": "", "type": "object", "size": 1},
                               {"path": "/a", "type": "array", "size": 1}],
                "fields": [{"path": "/a/0", "value": {"type": "text", "value": "complete"}}]}

    def test_codec_roundtrip_and_structural_ambiguities_reject(self):
        original = self.valid()
        self.assertEqual(approval_display_from_json(approval_display_to_json(original)), original)
        changes = [lambda value: value.update(complete=False),
                   lambda value: value["fields"].append(deepcopy(value["fields"][0])),
                   lambda value: value["fields"][0].update(path="/a/1"),
                   lambda value: value["fields"][0].update(path="/orphan/0"),
                   lambda value: value["containers"][0].update(size=1.0),
                   lambda value: value["containers"][0].update(size=True),
                   lambda value: value["containers"][1].update(size=0),
                   lambda value: value["containers"][0].update(type="array"),
                   lambda value: value["containers"].pop(0)]
        for change in changes:
            invalid = deepcopy(original)
            change(invalid)
            with self.subTest(value=invalid), self.assertRaises(ContractError):
                validate_approval_display(invalid)
        hidden = self.valid()
        hidden["containers"].pop()
        hidden["fields"].append({"path": "/a", "value": {"type": "redacted", "reason": "credential"}})
        with self.assertRaises(ContractError):
            validate_approval_display(hidden)
        for content in (b'\xff', b'{"format":"one","format":"two"}'):
            with self.assertRaises(ContractError):
                approval_display_from_json(content)


if __name__ == "__main__":
    unittest.main()
