"""Versioned, explicit Skill root configuration."""

from pathlib import Path
import tempfile
import unittest

from devflow.infrastructure.skills import SkillSourceConflict, SkillSourceStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.ports.workspace import FileIdentity


class SkillSourceStoreTests(unittest.TestCase):
    def setUp(self):
        fixture_root = Path(".local/test-skill-source").resolve()
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="fixture-", dir=fixture_root)
        self.addCleanup(self.temp.cleanup)
        self.database = SqliteDatabase(Path(self.temp.name) / "business.sqlite3")
        self.database.initialize()
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES (?,?,?,?,?)",
                       ("workspace_one", "one", "C:/one", "1:1", "2026-12-14T00:00:00Z"))
            tx.commit()
        self.store = SkillSourceStore(self.database)

    def test_register_is_explicit_and_enabled_projection_is_scope_limited(self):
        user = self.store.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path="C:/Users/test/skills", root_identity=FileIdentity(1, 10),
            created_at="2026-12-14T00:00:00Z")
        workspace = self.store.register(source_id="workspace-skills", scope="workspace",
            workspace_id="workspace_one", root_path="C:/one/.devflow/skills",
            root_identity=FileIdentity(1, 11), created_at="2026-12-14T00:00:00Z")

        self.assertEqual(user.config_version, 1)
        self.assertEqual(workspace.config_version, 1)
        self.assertEqual(tuple(item.source_id for item in self.store.enabled_for("workspace_one")),
                         ("user-skills", "workspace-skills"))
        self.assertEqual(tuple(item.source_id for item in self.store.enabled_for("workspace_other")),
                         ("user-skills",))

    def test_compare_and_set_disables_and_re_registers_without_lost_updates(self):
        initial = self.store.register(source_id="user-skills", scope="user", workspace_id=None,
            root_path="C:/Users/test/skills", root_identity=FileIdentity(1, 10),
            created_at="2026-12-14T00:00:00Z")
        disabled = self.store.set_enabled(initial.source_id, enabled=False, expected_version=1,
            updated_at="2026-12-14T00:01:00Z")

        self.assertFalse(disabled.enabled)
        self.assertEqual(disabled.config_version, 2)
        self.assertEqual(self.store.enabled_for("workspace_one"), ())
        self.assertEqual(self.store.for_workspace("workspace_one", include_disabled=True), (disabled,))
        with self.assertRaisesRegex(SkillSourceConflict, "SKILL_SOURCE_VERSION_CONFLICT"):
            self.store.set_enabled(initial.source_id, enabled=True, expected_version=1,
                updated_at="2026-12-14T00:02:00Z")
        refreshed = self.store.register(source_id=initial.source_id, scope="user", workspace_id=None,
            root_path="C:/Users/test/skills-next", root_identity=FileIdentity(1, 12),
            expected_version=2, created_at="2026-12-14T00:03:00Z")
        self.assertTrue(refreshed.enabled)
        self.assertEqual(refreshed.config_version, 3)

    def test_invalid_scope_identity_and_nonabsolute_root_are_rejected(self):
        cases = (
            dict(scope="workspace", workspace_id=None, root_path="C:/skills",
                 root_identity=FileIdentity(1, 1)),
            dict(scope="user", workspace_id="workspace_one", root_path="C:/skills",
                 root_identity=FileIdentity(1, 1)),
            dict(scope="user", workspace_id=None, root_path="skills",
                 root_identity=FileIdentity(1, 1)),
            dict(scope="user", workspace_id=None, root_path="C:/skills",
                 root_identity=FileIdentity(-1, 1)),
        )
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.store.register(source_id="invalid", **values,
                    created_at="2026-12-14T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
