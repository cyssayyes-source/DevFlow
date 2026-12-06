"""Real temporary-directory races across held Windows workspace parents."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from tests.workspace.test_windows_workspace import RecordedGuard


@unittest.skipUnless(os.name == "nt", "Actual Windows directory and file handles")
class ParentHandleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root, self.outside = self.base / "workspace", self.base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        self.parent = self.root / "parent"
        self.parent.mkdir()
        self.workspace = WindowsWorkspace(self.root, write_guard=RecordedGuard())
        self.kernel = self.workspace._kernel
        self.kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        self.kernel.DeviceIoControl.restype = wintypes.BOOL
        self.changed = False
        self.addCleanup(self.restore_parent)

    def reparse(self, control, payload):
        handle = self.kernel.CreateFileW(str(self.parent), 0x100, 3, None, 3, 0x02200000, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            buffer = ctypes.create_string_buffer(payload)
            returned = wintypes.DWORD()
            self.assertTrue(self.kernel.DeviceIoControl(handle, control, buffer, len(payload),
                None, 0, ctypes.byref(returned), None), ctypes.get_last_error())
        finally:
            self.kernel.CloseHandle(handle)

    def redirect_parent(self):
        self.assertFalse(self.changed)
        target = ("\\??\\" + str(self.outside)).encode("utf-16-le")
        printable = str(self.outside).encode("utf-16-le")
        names = target + b"\0\0" + printable + b"\0\0"
        payload = struct.pack("<IHHHHHH", 0xA0000003, len(names) + 8, 0, 0, len(target),
            len(target) + 2, len(printable)) + names
        self.reparse(0x900A4, payload)
        self.changed = True

    def restore_parent(self):
        if self.changed:
            self.reparse(0x900AC, struct.pack("<IHH", 0xA0000003, 0, 0))
            self.changed = False

    def test_creation_after_parent_redirect_never_writes_outside(self):
        expected = self.workspace.inspect_file("parent/new.txt").snapshot
        original = self.workspace._open
        changed = []

        def opened(path, **options):
            if options.get("create"):
                self.redirect_parent()
                changed.append(True)
            return original(path, **options)

        with patch.object(self.workspace, "_open", side_effect=opened):
            result = self.workspace.write_file(expected, b"authorized workspace bytes")
        self.assertEqual(changed, [True])
        self.assertFalse((self.outside / "new.txt").exists())
        self.assertEqual(result.status, "not_applied")
        self.restore_parent()
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_read_after_parent_redirect_cannot_return_outside_bytes(self):
        (self.outside / "secret.txt").write_bytes(b"outside-only")
        original = self.workspace._open
        attempts = []

        def opened(path, **options):
            if path == self.parent / "secret.txt":
                self.redirect_parent()
                attempts.append(True)
                try:
                    return original(path, **options)
                finally:
                    self.restore_parent()
            return original(path, **options)

        with patch.object(self.workspace, "_open", side_effect=opened):
            with self.assertRaises(WorkspaceError):
                self.workspace.inspect_file("parent/secret.txt")
            with self.assertRaises(WorkspaceError):
                with self.workspace.locked_file("parent/secret.txt"):
                    self.fail("Redirected metadata must never be consumed")
        self.assertEqual(attempts, [True, True])
        self.assertEqual((self.outside / "secret.txt").read_bytes(), b"outside-only")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_directory_listing_and_metadata_keep_original_parent_handle(self):
        (self.outside / "secret.txt").write_bytes(b"outside-only")
        original = self.workspace._directory_handles
        attempts = []

        @contextmanager
        def directories(parts):
            with original(parts) as held:
                if parts == ("parent",):
                    self.redirect_parent()
                    attempts.append(True)
                try:
                    yield held
                finally:
                    self.restore_parent()

        with patch.object(self.workspace, "_directory_handles", side_effect=directories):
            with self.workspace.scandir("parent") as listing:
                self.assertEqual(list(listing), [])
                with self.assertRaises(WorkspaceError):
                    listing.stat("secret.txt")
            with self.assertRaises(WorkspaceError):
                self.workspace.stat("parent/secret.txt")
        self.assertEqual(attempts, [True, True])

    def test_scan_is_bounded_by_pages_and_preserves_full_python_identity(self):
        names = {f"entry-{index:04d}.txt" for index in range(600)} | {"unicode-\U0001f9ea.txt"}
        for name in names:
            (self.parent / name).write_bytes(b"data")
        with self.workspace.scandir("parent") as listing:
            observed = list(listing)
            self.assertEqual(len(observed), len(names))
            self.assertEqual(set(observed), names)
            information = listing.stat(observed[0])
            expected = (self.parent / observed[0]).stat(follow_symlinks=False)
            for field in ("st_dev", "st_ino", "st_nlink", "st_size", "st_mtime_ns", "st_file_attributes"):
                self.assertEqual(getattr(information, field), getattr(expected, field))
            with self.assertRaises(WorkspaceError):
                listing.stat("../outside")
        with self.assertRaises(WorkspaceError):
            listing.stat(observed[0])
        with self.workspace.scandir("parent") as unfinished:
            next(iter(unfinished))
        with self.assertRaises(WorkspaceError):
            next(iter(unfinished))
        self.parent.rename(self.root / "released")


if __name__ == "__main__":
    unittest.main()
