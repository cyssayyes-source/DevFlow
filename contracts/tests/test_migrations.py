import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from contracts.check import check_released_baselines
from contracts.migrations import check_baseline, checkpoint_disposition, fingerprint, plan_storage_upgrade
from contracts.validation import ContractError


class MigrationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "Git is needed to verify the CI baseline guard")
    def test_git_guard_detects_rewriting_schema_and_baseline_together(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            root = project / "contracts"
            (root / "schemas").mkdir(parents=True)
            (root / "baselines").mkdir()
            schema_path = root / "schemas" / "example.schema.json"
            baseline_path = root / "baselines" / "1.0.0.json"

            def write_release(schema):
                schema_path.write_text(json.dumps(schema), encoding="utf-8")
                baseline_path.write_text(json.dumps({"format_version": 1, "files": {"schemas/example.schema.json": fingerprint(schema)}}), encoding="utf-8")

            write_release({"type": "string"})
            def git(*args):
                subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)

            git("init")
            git("add", ".")
            git("-c", "user.name=Contract Test", "-c", "user.email=contract@example.invalid", "-c", "commit.gpgsign=false", "commit", "-m", "Initial contract baseline")
            with patch("contracts.check.ROOT", root), patch("contracts.migrations.ROOT", root):
                # check_baseline's root default is bound at definition time.
                with patch("contracts.check.check_baseline", side_effect=lambda value: check_baseline(value, root)):
                    check_released_baselines("HEAD")
                    write_release({"type": "number"})
                    with self.assertRaises(ContractError):
                        check_released_baselines("HEAD")

    def test_changed_or_removed_published_contract_requires_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "test.json"
            path.write_text('{"required": ["version"]}', encoding="utf-8")
            baseline = {"format_version": 1, "files": {"test.json": fingerprint({"required": ["version"]})}}
            check_baseline(baseline, root)
            path.write_text('{"required": []}', encoding="utf-8")
            with self.assertRaises(ContractError):
                check_baseline(baseline, root)
            path.unlink()
            with self.assertRaises(ContractError):
                check_baseline(baseline, root)

    def test_storage_chain_rejects_gaps_downgrade_and_duplicates(self):
        step = {"from_version": 0, "to_version": 1, "migration_id": "001_initial", "sha256": "a" * 64}
        self.assertEqual(plan_storage_upgrade(0, 1, [step]), [step])
        self.assertEqual(plan_storage_upgrade(1, 1, [step]), [])
        for source, target, migrations in ((2, 1, []), (0, 2, [step]), (0, 1, [step, step]), (True, 1, [])):
            with self.subTest(source=source, target=target), self.assertRaises(ContractError):
                plan_storage_upgrade(source, target, migrations)

    def test_checkpoint_versions_are_independent_and_never_imply_permission(self):
        stored = {"graph_version": "graph-1", "state_schema_version": 1, "tool_versions": {"read_file": 1}}
        self.assertEqual(checkpoint_disposition(stored, [stored], terminal=False), "compatible")
        self.assertEqual(checkpoint_disposition(stored, [], terminal=False), "recovery_required")
        self.assertEqual(checkpoint_disposition(stored, [], terminal=True), "read_only")
        for field, value in (("graph_version", "graph-2"), ("state_schema_version", 2), ("tool_versions", {"read_file": 2})):
            with self.subTest(field=field):
                self.assertEqual(checkpoint_disposition(stored, [{**stored, field: value}], terminal=False), "recovery_required")


if __name__ == "__main__":
    unittest.main()
