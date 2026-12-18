import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.models import WorkspaceError
from devflow.skills.context import skill_unit
from devflow.skills.loader import LocalSkillLoader, SkillLoadError
from devflow.skills.run_catalog import RunSkillCatalog


@unittest.skipUnless(os.name == "nt", "Uses rooted Windows file handles")
class LocalSkillLoaderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.identity = WindowsWorkspace(self.root).root_identity
        self.loader = LocalSkillLoader("user-skills", self.root, self.identity, workspace_factory=WindowsWorkspace)

    def put(self, path: str, content: bytes) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def skill(self, name: str, body: str = "# Instructions\n\nRead references only when needed.\n",
              metadata: str = "") -> bytes:
        return (f"---\nname: {name}\ndescription: Test description\n{metadata}---\n{body}").encode()

    def test_discovers_metadata_then_loads_body_and_explicit_resource(self):
        self.put("repair/SKILL.md", self.skill("repair-tests"))
        self.put("repair/references/testing.md", b"# Test convention\nRun the focused suite.\nVerify the result.")
        self.put("broken/SKILL.md", b"---\nname: [invalid\n---\n")
        self.put("notes.txt", b"Not a package")
        catalog = self.loader.discover()
        descriptor, = [item for item in catalog.descriptors if item.name == "repair-tests"]
        broken, = [item for item in catalog.descriptors if item.package_path == "broken"]
        self.assertFalse(catalog.truncated)
        self.assertEqual((descriptor.skill_id, descriptor.package_path, descriptor.status),
                         ("user-skills:repair-tests", "repair", "available"))
        self.assertEqual((broken.status, broken.diagnostic), ("invalid", "SKILL_FRONTMATTER_INVALID"))
        loaded = self.loader.load(descriptor)
        self.assertEqual(loaded.content, self.skill("repair-tests").decode())
        resource = self.loader.load_resource(descriptor, "references/testing.md")
        self.assertEqual((resource.content, resource.size_bytes),
                         ("# Test convention\nRun the focused suite.\nVerify the result.",
                          len(resource.content.encode())))
        selected = self.loader.load_resource(descriptor, "references/testing.md", start_line=2, line_count=1)
        self.assertEqual((selected.content, selected.start_line, selected.end_line, selected.truncated),
                         ("Run the focused suite.\n", 2, 2, True))

    def test_accepts_windows_crlf_frontmatter(self):
        self.put("crlf/SKILL.md", self.skill("crlf").replace(b"\n", b"\r\n"))

        catalog = self.loader.discover()

        self.assertEqual(catalog.descriptors[0].status, "available")
        self.assertEqual(catalog.descriptors[0].name, "crlf")

    def test_non_utf8_definition_and_resource_content_are_unsupported(self):
        self.put("utf16/SKILL.md", self.skill("utf16").decode().encode("utf-16"))
        self.put("invalid/SKILL.md", self.skill("invalid"))
        catalog = self.loader.discover()
        invalid, utf16 = catalog.descriptors
        self.assertEqual((invalid.status, invalid.diagnostic), ("available", None))
        self.assertEqual((utf16.status, utf16.diagnostic), ("invalid", "SKILL_TEXT_UNSUPPORTED"))
        self.put("invalid/references/data.txt", b"\xff")
        with self.assertRaisesRegex(SkillLoadError, "SKILL_RESOURCE_UNSUPPORTED"):
            self.loader.load_resource(invalid, "references/data.txt")

    def test_run_catalog_reads_only_frozen_enabled_definition(self):
        self.put("repair/SKILL.md", self.skill("repair-tests"))
        run = RunSkillCatalog((self.loader.discover(),))
        descriptor, = run.search("repair").entries
        self.put("fresh/SKILL.md", self.skill("fresh"))

        def current(source_id: str) -> LocalSkillLoader | None:
            self.assertEqual(source_id, "user-skills")
            return self.loader

        self.assertEqual(run.search("fresh").entries, ())
        for reference in ("repair-tests", "user-skills:fresh"):
            with self.subTest(reference=reference), self.assertRaisesRegex(SkillLoadError, "SKILL_NOT_FOUND"):
                run.read(reference, descriptor.definition_hash, current_source=self.fail)
        with self.assertRaisesRegex(SkillLoadError, "SKILL_CHANGED"):
            run.read(descriptor.skill_id, "0" * 64, current_source=self.fail)
        with self.assertRaisesRegex(SkillLoadError, "SKILL_DISABLED"):
            run.read(descriptor.skill_id, descriptor.definition_hash, current_source=lambda _: None)

        loaded = run.read(descriptor.skill_id, descriptor.definition_hash, current_source=current)
        unit = skill_unit(loaded, workspace_id="workspace", source_id="artifact_skill", unit_id="unit_0", ordinal=0)
        self.assertEqual(unit.source_ids, ("artifact_skill",))
        with self.assertRaisesRegex(ValueError, "SKILL_CONTENT_HASH_MISMATCH"):
            skill_unit(replace(loaded, descriptor=replace(descriptor, definition_hash="0" * 64)),
                       workspace_id="workspace", source_id="artifact_skill", unit_id="unit_0", ordinal=0)

        self.put("repair/SKILL.md", self.skill("repair-tests", "Replaced after discovery."))
        with self.assertRaisesRegex(SkillLoadError, "SKILL_CHANGED"):
            run.read(descriptor.skill_id, descriptor.definition_hash, current_source=current)

    def test_run_catalog_merges_registered_sources_without_short_name_substitution(self):
        self.put("first/SKILL.md", self.skill("repair-tests", "First source."))
        first_loader = LocalSkillLoader("first-source", self.root, self.identity, workspace_factory=WindowsWorkspace)
        first = first_loader.discover()
        second_root = self.root / "second"
        second_root.mkdir()
        second_definition = second_root / "repair" / "SKILL.md"
        second_definition.parent.mkdir()
        second_definition.write_bytes(self.skill("repair-tests", "Second source."))
        second_loader = LocalSkillLoader("second-source", second_root,
                                         WindowsWorkspace(second_root).root_identity, workspace_factory=WindowsWorkspace)
        second = second_loader.discover()

        run = RunSkillCatalog((second, first))
        results = run.search("repair-tests")

        self.assertEqual({item.skill_id for item in results.entries},
                         {"first-source:repair-tests", "second-source:repair-tests"})
        self.assertEqual(results.entries[0].source_id, "first-source")
        for loader in (first_loader, second_loader):
            skill_id = loader.source_id + ":repair-tests"
            with self.subTest(skill_id=skill_id):
                descriptor = next(item for item in results.entries if item.skill_id == skill_id)
                loaded = run.read(skill_id, descriptor.definition_hash,
                                  current_source=lambda source_id: {
                                      "first-source": first_loader, "second-source": second_loader,
                                  }.get(source_id))
                self.assertEqual(loaded.descriptor.source_id, loader.source_id)

        with self.assertRaises(ValueError):
            RunSkillCatalog((first, first))

    def test_duplicate_yaml_keys_aliases_tags_and_execution_fields_are_rejected_or_inert(self):
        cases = (
            (b"---\nname: one\nname: two\ndescription: desc\n---\n", "invalid",
             "SKILL_FRONTMATTER_DUPLICATE_KEY"),
            (b"---\nname: &name one\ndescription: *name\n---\n", "invalid",
             "SKILL_FRONTMATTER_UNSUPPORTED"),
            (b"---\nname: one\ndescription: desc\n<<: {name: two}\n---\n", "invalid",
             "SKILL_FRONTMATTER_UNSUPPORTED"),
            (b"---\nname: !!python/object/apply:os.system ['whoami']\ndescription: desc\n---\n",
             "invalid", "SKILL_FRONTMATTER_UNSUPPORTED"),
            (self.skill("runs-things", metadata="hooks: [run]\n"), "unsupported",
             "SKILL_EXECUTION_EXTENSION_IGNORED"),
        )
        for index, (content, expected_status, diagnostic) in enumerate(cases):
            with self.subTest(index=index):
                self.put(f"skill-{index}/SKILL.md", content)
        catalog = self.loader.discover()
        self.assertEqual([(item.status, item.diagnostic) for item in catalog.descriptors],
                         [(status, diagnostic) for _, status, diagnostic in cases])

    def test_limits_changed_content_paths_resources_and_root_identity_fail_closed(self):
        self.put("skill/SKILL.md", self.skill("repair"))
        descriptor, = self.loader.discover().descriptors
        self.put("skill/SKILL.md", self.skill("repair", body="Changed instructions.\n"))
        with self.assertRaisesRegex(SkillLoadError, "SKILL_CHANGED"):
            self.loader.load(descriptor)
        self.put("skill/SKILL.md", self.skill("repair"))
        descriptor, = self.loader.discover().descriptors
        with self.assertRaisesRegex(SkillLoadError, "SKILL_PATH_DENIED"):
            self.loader.load_resource(descriptor, "../outside.txt")
        with self.assertRaisesRegex(SkillLoadError, "SKILL_PATH_DENIED"):
            self.loader.load_resource(descriptor, ".env")
        self.put("skill/references/large.md", b"x" * (1024 * 1024 + 1))
        with self.assertRaisesRegex(SkillLoadError, "SKILL_LIMIT_EXCEEDED"):
            self.loader.load_resource(descriptor, "references/large.md")
        replaced = self.root / "registered"
        replaced.mkdir()
        stale = LocalSkillLoader("stale", replaced, WindowsWorkspace(replaced).root_identity, workspace_factory=WindowsWorkspace)
        replaced.rename(self.root / "old-root")
        replaced.mkdir()
        with self.assertRaisesRegex(WorkspaceError, "Registered Skill root has changed"):
            stale.discover()

    def test_duplicate_package_names_and_package_count_are_reported(self):
        self.put("one/SKILL.md", self.skill("duplicate"))
        self.put("two/SKILL.md", self.skill("duplicate"))
        catalog = self.loader.discover()
        self.assertEqual([item.diagnostic for item in catalog.descriptors],
                         ["SKILL_NAME_CONFLICT", "SKILL_NAME_CONFLICT"])
        for index in range(101):
            (self.root / f"empty-{index:03d}").mkdir()
        self.assertTrue(self.loader.discover().truncated)
