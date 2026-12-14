from contextlib import contextmanager
from pathlib import Path
import stat
import tempfile
import unittest

from devflow.infrastructure.workspace.protection.scanner import WorkspaceScanner
from devflow.runtime.ports.workspace import FileIdentity, FileObservation, FileSnapshot


class _Entries:
    def __init__(self, values):
        self.values = values

    def __iter__(self):
        return iter(self.values)

    def stat(self, name):
        return self.values[name][0]


class _Workspace:
    def __init__(self):
        self.directories = {
            ".": {"src": (self._directory(),), ".env": (self._file_stat(),),
                  "node_modules": (self._directory(),), "vendored": (self._directory(),)},
            "src": {"main.py": (self._file_stat(),)},
            "node_modules": {"dependency.js": (self._file_stat(),)},
            "vendored": {".git": (self._directory(),)},
        }

    @staticmethod
    def _directory():
        return type("Info", (), {"st_mode": stat.S_IFDIR, "st_nlink": 1})()

    @staticmethod
    def _file_stat():
        return type("Info", (), {"st_mode": stat.S_IFREG, "st_nlink": 1})()

    @contextmanager
    def scandir(self, path):
        yield _Entries(self.directories[path])

    def inspect_file(self, path):
        content = b"print('ok')\n"
        root = FileIdentity(volume=1, file_id=1)
        parent = FileIdentity(volume=1, file_id=3)
        snapshot = FileSnapshot(
            path=path,
            root_identity=root,
            parent_identity=parent,
            identity=FileIdentity(volume=1, file_id=2),
            exists=True,
            size=len(content),
            sha256="a" * 64,
        )
        return FileObservation(snapshot=snapshot, content=content)


class _Objects:
    def __init__(self):
        self.writes = []

    def put(self, directory, digest, content):
        self.writes.append((directory, digest, content))


class WorkspaceProtectionScannerTests(unittest.TestCase):
    def test_scan_records_permitted_files_and_reasons_for_exclusions(self):
        objects = _Objects()
        scanner = WorkspaceScanner(objects)
        with tempfile.TemporaryDirectory() as directory:
            files, exclusions = scanner.scan(_Workspace(), Path(directory))

        self.assertEqual([item[0] for item in files], ["src/main.py"])
        self.assertEqual(exclusions, {
            ".env": "protected",
            "node_modules": "generated",
            "vendored": "nested_repository",
        })
        self.assertEqual(len(objects.writes), 1)
        self.assertEqual(objects.writes[0][1], "a" * 64)
