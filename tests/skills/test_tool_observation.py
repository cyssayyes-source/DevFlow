import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.workspace import FileIdentity, WorkspaceError
from devflow.skills.loader import LocalSkillLoader
from devflow.skills.models import SkillCatalog, SkillDescriptor
from devflow.skills.run_catalog import RunSkillCatalog
from devflow.skills.tool_observation import SkillToolObservation
from devflow.tools.readonly import ReadOnlyLimits


class _Control:
    def check(self):
        return None


class SkillToolObservationTests(unittest.TestCase):
    def test_search_uses_frozen_run_catalog_and_returns_metadata_only(self):
        descriptor = SkillDescriptor("user", "user:python-tests", "python-tests", "python-tests",
            "Find and repair test failures", "a" * 64, "available")
        catalog = RunSkillCatalog((SkillCatalog("user", FileIdentity(1, 2), (descriptor,), False),))
        sources = object.__new__(AgentSourceService)
        identity = GraphIdentity("run", "thread", 1, "graph", 1)
        observer = SkillToolObservation(sources, identity, "search_skills")

        with patch.object(AgentSourceService, "load_run_skill_catalog", return_value=catalog) as load:
            result = observer.observe(None, {"query": "repair"}, access_guard=lambda *_: False,
                control=_Control(), limits=ReadOnlyLimits(max_result_bytes=220000))

        load.assert_called_once_with(identity)
        self.assertEqual(result.data["entries"][0]["skill_id"], "user:python-tests")
        self.assertNotIn("content", result.data["entries"][0])
        self.assertEqual(result.evidence["operation"], "search_skills")


@unittest.skipUnless(os.name == "nt", "Uses rooted Windows file handles")
class SkillToolReadObservationTests(unittest.TestCase):
    def setUp(self):
        self.temp_root = Path(__file__).resolve().parents[2]
        self.temporary = tempfile.TemporaryDirectory(dir=self.temp_root)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source_id = "user_skills"
        self.put_skill()
        self.loader = LocalSkillLoader(self.source_id, self.root, WindowsWorkspace(self.root).root_identity)
        self.catalog = RunSkillCatalog((self.loader.discover(),))
        self.descriptor = self.catalog.snapshots[0].descriptors[0]
        sources = object.__new__(AgentSourceService)
        sources.skill_sources = self
        self.observer = SkillToolObservation(sources, GraphIdentity("run", "thread", 1, "graph", 1), "read_skill")

    def put_skill(self, body="Original skill body."):
        package = self.root / "repair"
        package.mkdir(parents=True, exist_ok=True)
        (package / "SKILL.md").write_bytes(
            f"---\nname: repair-tests\ndescription: Repair tests\n---\n{body}\n".encode())
        resources = package / "references"
        resources.mkdir(exist_ok=True)
        (resources / "testing.md").write_bytes(b"First line.\nSecond line.\n")

    def loader_for(self, source_id, *, workspace_id):
        self.assertEqual((source_id, workspace_id), (self.source_id, "workspace"))
        return self.loader

    def invoke(self, **arguments):
        with patch.object(AgentSourceService, "load_run_skill_catalog", return_value=self.catalog), \
                patch.object(self.observer, "_workspace_id", return_value="workspace"):
            return self.observer.observe(None, {"skill_id": self.descriptor.skill_id,
                "expected_definition_hash": self.descriptor.definition_hash, **arguments},
                access_guard=lambda *_: False, control=_Control(),
                limits=ReadOnlyLimits(max_result_bytes=220000))

    def test_reads_exact_body_and_explicit_resource_with_line_window(self):
        body = self.invoke()
        resource = self.invoke(resource_path="references/testing.md", start_line=2, line_count=1)

        self.assertEqual(body.data["content"], "---\nname: repair-tests\ndescription: Repair tests\n---\nOriginal skill body.\n")
        self.assertEqual(resource.data["content"], "Second line.\n")
        self.assertEqual((resource.data["start_line"], resource.data["end_line"], resource.data["truncated"]),
                         (2, 2, False))

    def test_disabled_source_and_changed_definition_are_rejected(self):
        with patch.object(AgentSourceService, "load_run_skill_catalog", return_value=self.catalog), \
                patch.object(self.observer, "_workspace_id", return_value="workspace"), \
                patch.object(self, "loader_for", return_value=None):
            with self.assertRaises(WorkspaceError) as caught:
                self.observer.observe(None, {"skill_id": self.descriptor.skill_id,
                    "expected_definition_hash": self.descriptor.definition_hash}, access_guard=lambda *_: False,
                    control=_Control(), limits=ReadOnlyLimits(max_result_bytes=220000))
            self.assertEqual(caught.exception.code, "SKILL_DISABLED")

        self.put_skill("Changed skill body.")
        with self.assertRaises(WorkspaceError) as changed:
            self.invoke()
        self.assertEqual(changed.exception.code, "SKILL_CHANGED")


if __name__ == "__main__":
    unittest.main()
