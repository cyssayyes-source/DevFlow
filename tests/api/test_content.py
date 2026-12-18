from pathlib import Path
import tempfile
import unittest

from contracts.validation import ContractError
from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopProtocolError
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded


NOW = "2026-12-06T00:00:00Z"


class Authorization:
    def __init__(self):
        self.active = True

    def authenticate(self, authorization):
        if not self.active or authorization != "test-only-token":
            raise DesktopProtocolError("AUTHENTICATION_REQUIRED")

    def require_run_access(self, run_id):
        if run_id != "run_one":
            raise ArtifactAccessDenied("Run access denied")


class ContentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = SqliteDatabase(self.root / "business.sqlite3")
        self.database.initialize()
        self.registry = SqliteArtifactRegistry(self.database)
        self.blobs = self.root / "blobs"
        self.blobs.mkdir()
        self.store = LocalArtifactStore(self.blobs, self.registry)
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace', 'one', 'C:/one', 'volume:one', ?)", (NOW,))
            for suffix in ("one", "two"):
                tx.execute("INSERT INTO sessions VALUES (?, 'workspace', ?, NULL, ?)", (f"session_{suffix}", suffix, NOW))
                tx.execute("""INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                              VALUES (?, ?, 'workspace', 'queued', ?, ?)""",
                           (f"run_{suffix}", f"session_{suffix}", f"devflow:run:run_{suffix}", NOW))
            tx.commit()
        self.authorization = Authorization()
        self.service = ProjectionContentService(self.authorization, self.registry, self.store)
        self.raw = self.store.publish_raw("run_one", b"private evidence")
        self.register(self.raw)

    def register(self, record):
        with self.database.transaction() as tx:
            self.registry.register(tx, record, kind="display", created_at=NOW)
            tx.commit()

    def projection(self, data, *, commit=True):
        record = self.store.publish_projection("run_one", data, source_artifact_id=self.raw.reference.artifact_id,
                                               projection_rule_version=1)
        if commit:
            self.register(record)
        return record

    def request(self, record, **changes):
        result = {"run_id": record.run_id, "artifact_id": record.reference.artifact_id,
                  "sha256": record.reference.sha256, "offset": 0, "limit": 2}
        return {**result, **changes}

    def test_unicode_pages_reconstruct_full_immutable_content(self):
        content = "a\U0001f600\u4e2d\nb"
        record = self.projection(content.encode())
        request = self.request(record)
        pages = []
        while True:
            page = self.service.read("test-only-token", request)
            pages.append(page["text"])
            self.assertEqual(page["total_code_points"], len(content))
            self.assertEqual(page["size_bytes"], len(content.encode()))
            if page["next_offset"] is None:
                break
            request["offset"] = page["next_offset"]
        self.assertEqual("".join(pages), content)
        last = self.service.read("test-only-token", self.request(record, offset=len(content)))
        self.assertEqual(last["text"], "")
        self.assertFalse(last["truncated"])

    def test_denies_unauthenticated_raw_foreign_and_uncommitted_content(self):
        record = self.projection(b"public")
        with self.assertRaises(DesktopProtocolError):
            self.service.read(None, self.request(record))
        for request in (self.request(self.raw), self.request(record, run_id="run_two"),
                        self.request(record, sha256="0" * 64), self.request(self.projection(b"pending", commit=False))):
            with self.subTest(request=request), self.assertRaises(ArtifactAccessDenied):
                self.service.read("test-only-token", request)

    def test_limits_paths_binary_and_tampered_projection(self):
        record = self.projection(b"abcdef")
        limited = ProjectionContentService(self.authorization, self.registry, self.store, maximum_artifact_bytes=5)
        with self.assertRaises(ArtifactLimitExceeded):
            limited.read("test-only-token", self.request(record))
        for changes in ({"artifact_id": "../secret"}, {"limit": 16385}, {"path": "C:/secret"}, {"offset": -1}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                self.service.read("test-only-token", self.request(record, **changes))
        with self.assertRaises(ValueError):
            self.service.read("test-only-token", self.request(record, offset=7))
        binary = self.projection(b"\xff\x00")
        with self.assertRaises(ArtifactIntegrityError):
            self.service.read("test-only-token", self.request(binary))
        (self.blobs / (record.reference.artifact_id + ".blob")).write_bytes(b"tamper")
        with self.assertRaises(ArtifactIntegrityError):
            self.service.read("test-only-token", self.request(record))

    def test_access_revocation_during_read_does_not_return_content(self):
        record = self.projection(b"display")
        store, authorization = self.store, self.authorization

        class RevokingReader:
            def read_projection(self, artifact_id, *, run_id):
                content = store.read_projection(artifact_id, run_id=run_id)
                authorization.active = False
                return content

        service = ProjectionContentService(self.authorization, self.registry, RevokingReader())
        with self.assertRaises(DesktopProtocolError):
            service.read("test-only-token", self.request(record))


if __name__ == "__main__":
    unittest.main()
