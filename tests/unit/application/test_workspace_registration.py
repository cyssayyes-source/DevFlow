"""Workspace registration policy runs against its application persistence port."""

from contextlib import contextmanager
from dataclasses import dataclass
import unittest

from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.workspaces.models import FileIdentity, WorkspaceError, WorkspaceRoot


@dataclass(frozen=True)
class _Record:
    id: str
    name: str
    canonical_root: str
    root_identity: str
    created_at: str

    def __getitem__(self, key: str):
        return getattr(self, key)


class _Transaction:
    def __init__(self, store):
        self.store = store
        self.pending = list(store.records)

    def registered_roots(self):
        return tuple(self.pending)

    def insert(self, record):
        self.pending.append(_Record(**record))

    def commit(self):
        self.store.records = self.pending


class _Store:
    def __init__(self):
        self.records = []

    @contextmanager
    def transaction(self):
        yield _Transaction(self)

    def get(self, workspace_id):
        return next((row for row in self.records if row.id == workspace_id), None)


class WorkspaceRegistrationApplicationTests(unittest.TestCase):
    def setUp(self):
        self.roots = {
            "root": WorkspaceRoot("C:/projects/app", FileIdentity(1, 2)),
            "alias": WorkspaceRoot("C:/alias/app", FileIdentity(1, 2)),
            "child": WorkspaceRoot("C:/projects/app/child", FileIdentity(1, 3)),
            "sibling": WorkspaceRoot("C:/projects/other", FileIdentity(1, 4)),
        }
        self.service = WorkspaceRegistrationService(_Store(), observe_root=self.roots.__getitem__)

    def test_registers_observed_identity_and_returns_public_projection(self):
        record = self.service.create(name="Project", root="root")

        self.assertEqual(record["canonical_root"], "C:/projects/app")
        self.assertNotIn("root_identity", record)
        self.assertEqual(self.service.get(record["id"]), record)

    def test_duplicate_identity_and_overlapping_roots_are_rejected_atomically(self):
        self.service.create(name="Project", root="root")

        for root in ("alias", "child"):
            with self.subTest(root=root), self.assertRaises(WorkspaceError) as error:
                self.service.create(name="Other", root=root)
            self.assertEqual(error.exception.code, "WORKSPACE_CONFLICT")

        sibling = self.service.create(name="Sibling", root="sibling")
        self.assertEqual(self.service.get(sibling["id"]), sibling)


if __name__ == "__main__":
    unittest.main()
