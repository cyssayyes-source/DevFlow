"""Immutable Run catalog persistence and bounded L0 projection tests."""

import json
import unittest

from devflow.runtime.ports.workspace import FileIdentity
from devflow.skills.models import SkillCatalog, SkillDescriptor
from devflow.skills.run_catalog import RunSkillCatalog


def _descriptor(source_id: str, name: str, *, description: str = "A useful skill") -> SkillDescriptor:
    return SkillDescriptor(source_id, f"{source_id}:{name}", name, name, description,
        "a" * 64, "available")


class RunSkillCatalogTests(unittest.TestCase):
    def test_catalog_snapshot_round_trips_exact_source_versions(self):
        snapshot = SkillCatalog("user-skills", FileIdentity(7, 11), (_descriptor("user-skills", "review"),),
            False, 4, "user", None)
        catalog = RunSkillCatalog((snapshot,))

        restored = RunSkillCatalog.decode(catalog.encode())

        self.assertEqual(restored, catalog)
        self.assertEqual(restored.snapshots[0].config_version, 4)
        self.assertEqual(restored.snapshots[0].root_identity, FileIdentity(7, 11))

    def test_projection_is_bounded_and_qualified_across_sources(self):
        first = SkillCatalog("global", FileIdentity(1, 1), (_descriptor("global", "review"),), False,
            1, "user", None)
        second = SkillCatalog("workspace", FileIdentity(2, 2), (_descriptor("workspace", "review"),), False,
            3, "workspace", "workspace_one")

        projection = RunSkillCatalog((first, second)).project()

        self.assertEqual([item.skill_id for item in projection.entries], ["global:review", "workspace:review"])
        self.assertEqual(projection.available_count, 2)
        self.assertEqual(projection.omitted_count, 0)
        self.assertLessEqual(len(projection.prompt().encode("utf-8")), 16 * 1024)

    def test_decode_rejects_noncanonical_or_invalid_catalog_data(self):
        catalog = RunSkillCatalog((SkillCatalog("user-skills", FileIdentity(7, 11),
            (_descriptor("user-skills", "review"),), False),))
        malformed = catalog.document()
        malformed["snapshots"][0]["config_version"] = True

        with self.assertRaisesRegex(ValueError, "SKILL_CATALOG_CORRUPT"):
            RunSkillCatalog.decode(json.dumps(malformed).encode())


if __name__ == "__main__":
    unittest.main()
