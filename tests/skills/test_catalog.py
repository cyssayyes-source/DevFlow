import unittest

from devflow.skills.catalog import SkillCatalogLookupError, project_catalog, resolve_skill, search_catalog
from devflow.skills.context import catalog_unit
from devflow.skills.models import SkillCatalog, SkillDescriptor
from devflow.runtime.ports.workspace import FileIdentity


class SkillCatalogTests(unittest.TestCase):
    def catalog(self, descriptors: tuple[SkillDescriptor, ...]) -> SkillCatalog:
        return SkillCatalog("source", FileIdentity(volume=1, file_id=1), descriptors, False)

    def descriptor(self, name: str, description: str, *, status: str = "available",
                   source_id: str = "source") -> SkillDescriptor:
        return SkillDescriptor(source_id, f"{source_id}:{name}", name, name, description,
                               "a" * 64, status, None)

    def test_projection_is_stable_bounded_and_reports_omitted_entries(self):
        entries = tuple(self.descriptor(f"skill-{index:02d}", "A bounded description")
                        for index in range(30))
        catalog = self.catalog(tuple(reversed(entries)))

        projection = project_catalog(catalog)

        self.assertEqual([item.name for item in projection.entries],
                         [f"skill-{index:02d}" for index in range(20)])
        self.assertEqual((projection.available_count, projection.omitted_count, projection.truncated),
                         (30, 10, True))
        self.assertEqual(projection, project_catalog(self.catalog(entries)))

    def test_projection_preserves_incomplete_source_coverage(self):
        source = self.catalog((self.descriptor("visible", "Known package"),))
        catalog = SkillCatalog(source.source_id, source.root_identity, source.descriptors, True)

        projection = project_catalog(catalog)

        self.assertTrue(projection.truncated)
        self.assertEqual(projection.omitted_count, 0)

    def test_context_listing_budget_counts_serialized_prompt(self):
        entries = tuple(self.descriptor(f"skill-{index:02d}", '\u6d4b"' * 512)
                        for index in range(30))
        projection = project_catalog(self.catalog(entries))

        unit = catalog_unit(projection, source_id="artifact_catalog", unit_id="unit_0", ordinal=0)
        content = unit.messages[0]["message"]["content"]
        self.assertEqual(unit.source_ids, ("artifact_catalog",))
        self.assertEqual(content, projection.prompt())
        self.assertLessEqual(len(content.encode("utf-8")), 16 * 1024)
        self.assertGreater(len(projection.entries), 0)
        self.assertEqual(projection.omitted_count, 30 - len(projection.entries))

    def test_preferred_exact_skill_precedes_stable_catalog_order(self):
        descriptors = (self.descriptor("alpha", "First"), self.descriptor("zeta", "Last"))

        projection = project_catalog(self.catalog(descriptors), preferred_skill_ids=("source:zeta",))

        self.assertEqual([item.name for item in projection.entries], ["zeta", "alpha"])

    def test_search_finds_hidden_and_chinese_metadata_without_reading_bodies(self):
        entries = tuple(self.descriptor(f"skill-{index:02d}", "routine") for index in range(25))
        chinese = self.descriptor("python-tests", "定位并修复失败测试")
        catalog = self.catalog((*entries, chinese))

        hidden = search_catalog(catalog, "skill-24")
        chinese_match = search_catalog(catalog, "修复失败")

        self.assertEqual(hidden.entries[0].skill_id, "source:skill-24")
        self.assertEqual(hidden.entries[0].name, "skill-24")
        self.assertEqual([item.skill_id for item in chinese_match.entries], ["source:python-tests"])
        self.assertTrue(hidden.truncated)

    def test_search_ignores_invalid_entries_and_validates_bounds(self):
        catalog = self.catalog((
            self.descriptor("broken", "repair tests", status="invalid"),
            self.descriptor("repair-tests", "repair tests"),
        ))

        self.assertEqual([item.name for item in search_catalog(catalog, "repair").entries], ["repair-tests"])
        with self.assertRaises(ValueError):
            search_catalog(catalog, " ")
        with self.assertRaises(ValueError):
            search_catalog(catalog, "repair", limit=21)

    def test_resolve_requires_exact_qualified_id_when_short_name_is_ambiguous(self):
        catalog = self.catalog((
            self.descriptor("repair", "user method", source_id="user"),
            self.descriptor("repair", "workspace method", source_id="workspace"),
        ))

        self.assertEqual(resolve_skill(catalog, "user:repair").source_id, "user")
        with self.assertRaisesRegex(SkillCatalogLookupError, "SKILL_AMBIGUOUS"):
            resolve_skill(catalog, "repair")
        with self.assertRaisesRegex(SkillCatalogLookupError, "SKILL_NOT_FOUND"):
            resolve_skill(catalog, "missing")


if __name__ == "__main__":
    unittest.main()
