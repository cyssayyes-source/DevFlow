"""Explicit source registration and per-use Windows root identity checks."""

import os
from pathlib import Path
import tempfile
import unittest

from devflow.infrastructure.skills import SkillSourceStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.skills.registry import SkillSourceRegistry


@unittest.skipUnless(os.name == "nt", "Uses rooted Windows file handles")
class SkillSourceRegistryTests(unittest.TestCase):
    def setUp(self):
        fixture_root = Path(".local/test-skill-registry").resolve()
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="fixture-", dir=fixture_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "skills"
        self.root.mkdir()
        self.database = SqliteDatabase(Path(self.temp.name) / "business.sqlite3")
        self.database.initialize()
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES (?,?,?,?,?)",
                       ("workspace_one", "one", "C:/one", "1:1", "2026-12-14T00:00:00Z"))
            tx.commit()
        self.registry = SkillSourceRegistry(SkillSourceStore(self.database))

    def test_only_registered_roots_are_discovered_and_disabled_roots_are_hidden(self):
        self.assertEqual(self.registry.discover_for("workspace_one").catalogs, ())
        registration = self.registry.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path=str(self.root), created_at="2026-12-14T00:00:00Z")
        (self.root / "repair").mkdir()
        (self.root / "repair" / "SKILL.md").write_text(
            "---\nname: repair-tests\ndescription: Repair tests\n---\nFollow project rules.\n",
            encoding="utf-8")

        discovered = self.registry.discover_for("workspace_one")

        self.assertEqual(discovered.registrations, (registration,))
        self.assertEqual(discovered.catalogs[0].descriptors[0].skill_id, "user-skills:repair-tests",
                         discovered.catalogs[0].descriptors)
        disabled = self.registry.set_enabled("user-skills", enabled=False, expected_version=1,
            updated_at="2026-12-14T00:01:00Z")
        self.assertFalse(disabled.enabled)
        self.assertEqual(self.registry.discover_for("workspace_one").catalogs, ())

    def test_replaced_root_identity_is_rejected(self):
        self.registry.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path=str(self.root), created_at="2026-12-14T00:00:00Z")
        moved = self.root.with_name("skills-old")
        self.root.rename(moved)
        self.root.mkdir()

        with self.assertRaises(WorkspaceError) as captured:
            self.registry.discover_for("workspace_one")
        self.assertEqual(captured.exception.code, "SKILL_ROOT_CHANGED")

    def test_frozen_snapshot_is_rejected_after_disable_or_configuration_change(self):
        registration = self.registry.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path=str(self.root), created_at="2026-12-14T00:00:00Z")
        package = self.root / "repair"
        package.mkdir()
        (package / "SKILL.md").write_bytes(
            b"---\nname: repair-tests\ndescription: Repair tests\n---\nBody.\n")
        snapshot = self.registry.discover_for("workspace_one").catalogs[0]

        self.registry.validate_snapshot(snapshot, workspace_id="workspace_one")
        disabled = self.registry.set_enabled("user-skills", enabled=False,
            expected_version=registration.config_version, updated_at="2026-12-14T00:01:00Z")
        with self.assertRaises(WorkspaceError) as captured:
            self.registry.validate_snapshot(snapshot, workspace_id="workspace_one")
        self.assertEqual(captured.exception.code, "SKILL_DISABLED")

        self.registry.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path=str(self.root),
            expected_version=disabled.config_version, created_at="2026-12-14T00:02:00Z")
        with self.assertRaises(WorkspaceError) as changed:
            self.registry.validate_snapshot(snapshot, workspace_id="workspace_one")
        self.assertEqual(changed.exception.code, "SKILL_SOURCE_CHANGED")


if __name__ == "__main__":
    unittest.main()
