"""Actual Windows descriptors on test-owned staging paths."""

import ctypes
from ctypes import wintypes
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import struct
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.private_directory import (
    PrivateDirectoryError, _AclSize, _AllowedAce, _WindowsSecurity,
    create_private_directory, verify_private_directory,
)


@unittest.skipUnless(os.name == "nt", "Windows protected directory descriptors")
class PrivateDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "stage"
        self.api = _WindowsSecurity()

    def descriptor(self, path):
        handle = self.api.open_directory(path, security=True)
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            self.assertEqual(self.api.advapi.GetSecurityInfo(handle, 1, 5, ctypes.byref(owner), None,
                ctypes.byref(dacl), None, ctypes.byref(descriptor)), 0)
            control, revision = ctypes.c_ushort(), wintypes.DWORD()
            self.api.checked(self.api.advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
            aces = []
            if dacl:
                size = _AclSize()
                self.api.checked(self.api.advapi.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2))
                for index in range(size.count):
                    pointer = ctypes.c_void_p()
                    self.api.checked(self.api.advapi.GetAce(dacl, index, ctypes.byref(pointer)))
                    value = _AllowedAce.from_address(pointer.value)
                    aces.append((value.header.kind, value.header.flags, value.mask,
                        self.api.sid_text(ctypes.c_void_p(pointer.value + _AllowedAce.sid_start.offset))))
            return self.api.sid_text(owner), control.value, tuple(aces)
        finally:
            if descriptor:
                self.api.kernel.LocalFree(descriptor)
            self.api.close(handle)

    def set_dacl(self, path, sddl):
        descriptor = ctypes.c_void_p()
        self.api.checked(self.api.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None))
        setter = self.api.advapi.SetFileSecurityW
        setter.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        setter.restype = wintypes.BOOL
        try:
            self.api.checked(setter(str(path), 0x4 | 0x80000000, descriptor))
        finally:
            self.api.kernel.LocalFree(descriptor)

    def test_created_protected_owner_and_exact_inheritable_acl(self):
        proof = create_private_directory(self.path)
        self.assertEqual(verify_private_directory(self.path, expected_identity=proof), proof)
        user, control, aces = self.descriptor(self.path)
        self.assertEqual(user, self.api.current_user())
        self.assertTrue(control & 0x1000)
        self.assertEqual(set(aces), {(0, 3, 0x1F01FF, sid) for sid in {user, "S-1-5-18"}})
        child = self.path / "child"
        child.mkdir()
        (child / "original.bin").write_bytes(b"private evidence")
        _, _, child_aces = self.descriptor(child)
        self.assertEqual({item[3] for item in child_aces}, {user, "S-1-5-18"})
        self.assertTrue(all(item[0] == 0 and item[1] & 0x10 and item[2] == 0x1F01FF for item in child_aces))

    def test_existing_directory_and_sibling_are_untouched(self):
        self.path.mkdir()
        marker = self.path / "keep.txt"
        marker.write_bytes(b"keep")
        sibling = self.root / "sibling"
        sibling.mkdir()
        before, sibling_before = self.descriptor(self.path), self.descriptor(sibling)
        with self.assertRaises(PrivateDirectoryError):
            create_private_directory(self.path)
        self.assertEqual(self.descriptor(self.path), before)
        self.assertEqual(self.descriptor(sibling), sibling_before)
        self.assertEqual(marker.read_bytes(), b"keep")

    def test_inherited_and_broad_acl_refused_without_repair(self):
        self.path.mkdir()
        original = self.descriptor(self.path)
        with self.assertRaises(PrivateDirectoryError):
            verify_private_directory(self.path)
        self.assertEqual(self.descriptor(self.path), original)
        for dacl in ("D:P(A;OICI;FA;;;WD)", "D:NO_ACCESS_CONTROL",
                     "D:P(A;;FA;;;" + self.api.current_user() + ")(A;OICI;FA;;;SY)",
                     "D:P(A;OICI;FA;;;" + self.api.current_user() + ")(A;OICI;FA;;;SY)(A;OICI;FR;;;WD)",
                     "D:P(A;OICI;FR;;;" + self.api.current_user() + ")(A;OICI;FA;;;SY)"):
            with self.subTest(dacl=dacl):
                self.set_dacl(self.path, dacl)
                before = self.descriptor(self.path)
                with self.assertRaises(PrivateDirectoryError):
                    verify_private_directory(self.path)
                self.assertEqual(self.descriptor(self.path), before)
        self.set_dacl(self.path, "D:P(A;OICI;FA;;;SY)")
        with self.assertRaises(PrivateDirectoryError):
            verify_private_directory(self.path)
        # Restore access only on this test-owned directory before fixture cleanup.
        self.set_dacl(self.path, "D:P(A;OICI;FA;;;" + self.api.current_user() + ")(A;OICI;FA;;;SY)")

    def test_other_token_user_cannot_certify_owner(self):
        create_private_directory(self.path)
        with patch.object(_WindowsSecurity, "current_user", return_value="S-1-5-18"):
            with self.assertRaisesRegex(PrivateDirectoryError, "DACL_REJECTED"):
                verify_private_directory(self.path)

    def test_replacement_and_wrong_identity_rejected(self):
        original = create_private_directory(self.path)
        for changed in (replace(original, file_id=original.file_id + 1), replace(original, owner_sid="S-1-5-18")):
            with self.assertRaisesRegex(PrivateDirectoryError, "IDENTITY_CHANGED"):
                verify_private_directory(self.path, expected_identity=changed)
        self.path.rename(self.root / "old-stage")
        current = create_private_directory(self.path)
        self.assertNotEqual(current.file_id, original.file_id)
        with self.assertRaisesRegex(PrivateDirectoryError, "IDENTITY_CHANGED"):
            verify_private_directory(self.path, expected_identity=original)

    def test_held_parent_cannot_be_renamed_during_creation(self):
        parent = self.root / "parent"
        parent.mkdir()
        original = _WindowsSecurity.create

        def create(api, path, user, parent_handle):
            with self.assertRaises(PermissionError):
                parent.rename(self.root / "replaced")
            return original(api, path, user, parent_handle)

        with patch.object(_WindowsSecurity, "create", create):
            proof = create_private_directory(parent / "stage")
        self.assertEqual(verify_private_directory(parent / "stage"), proof)
        parent.rename(self.root / "released")

    def test_real_directory_junction_and_its_children_rejected(self):
        actual = self.root / "actual"
        actual.mkdir()
        junction = self.root / "junction"
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), str(actual)], check=True,
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(junction.rmdir)
        with self.assertRaisesRegex(PrivateDirectoryError, "UNSAFE_PATH"):
            create_private_directory(junction / "stage")
        with self.assertRaisesRegex(PrivateDirectoryError, "UNSAFE_PATH"):
            verify_private_directory(junction)
        self.assertEqual(list(actual.iterdir()), [])

    def test_creation_failure_releases_all_parent_handles(self):
        parent = self.root / "parent"
        parent.mkdir()
        with patch.object(_WindowsSecurity, "create", side_effect=PrivateDirectoryError("injected")):
            with self.assertRaisesRegex(PrivateDirectoryError, "injected"):
                create_private_directory(parent / "stage")
        parent.rename(self.root / "released")
        self.assertFalse((parent / "stage").exists())

    def test_held_parent_refuses_native_reparse_write_handle(self):
        parent = self.root / "parent"
        parent.mkdir()
        original = _WindowsSecurity.create

        def create(api, path, user, parent_handle):
            handle = api.kernel.CreateFileW(str(parent), 0x40000000, 3, None, 3, 0x02000000 | 0x00200000, None)
            if handle != ctypes.c_void_p(-1).value:
                api.close(handle)
                self.fail("Held parent allowed a reparse write handle")
            self.assertEqual(ctypes.get_last_error(), 32)
            return original(api, path, user, parent_handle)

        with patch.object(_WindowsSecurity, "create", create):
            create_private_directory(parent / "stage")

    def test_existing_native_parent_writer_prevents_any_creation(self):
        parent = self.root / "parent"
        parent.mkdir()
        handle = self.api.kernel.CreateFileW(str(parent), 0x40000000, 7, None, 3, 0x02000000 | 0x00200000, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(PrivateDirectoryError):
                create_private_directory(parent / "stage")
            self.assertFalse((parent / "stage").exists())
        finally:
            self.api.close(handle)
        create_private_directory(parent / "stage")

    def test_attribute_only_reparse_attack_never_creates_in_redirected_parent(self):
        parent, outside = self.root / "parent", self.root / "outside"
        parent.mkdir()
        outside.mkdir()
        original = _WindowsSecurity.relative_directory
        attacked = False
        kernel = self.api.kernel
        device = kernel.DeviceIoControl
        device.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        device.restype = wintypes.BOOL
        target = ("\\??\\" + str(outside)).encode("utf-16-le")
        printable = str(outside).encode("utf-16-le")
        names = target + b"\0\0" + printable + b"\0\0"
        payload = struct.pack("<IHHHHHH", 0xA0000003, len(names) + 8, 0, 0, len(target),
                              len(target) + 2, len(printable)) + names

        def relative(api, handle, name, **options):
            nonlocal attacked
            if options.get("create"):
                attacker = kernel.CreateFileW(str(parent), 0x100, 3, None, 3, 0x02000000 | 0x00200000, None)
                self.assertNotEqual(attacker, ctypes.c_void_p(-1).value)
                try:
                    returned = wintypes.DWORD()
                    buffer = ctypes.create_string_buffer(payload)
                    self.api.checked(device(attacker, 0x900A4, buffer, len(payload), None, 0, ctypes.byref(returned), None))
                    attacked = True
                finally:
                    api.close(attacker)
            return original(api, handle, name, **options)

        try:
            with patch.object(_WindowsSecurity, "relative_directory", relative):
                with self.assertRaises(PrivateDirectoryError):
                    create_private_directory(parent / "stage")
            self.assertTrue(attacked)
            self.assertFalse((outside / "stage").exists())
        finally:
            if attacked:
                attacker = kernel.CreateFileW(str(parent), 0x100, 3, None, 3, 0x02000000 | 0x00200000, None)
                self.assertNotEqual(attacker, ctypes.c_void_p(-1).value)
                try:
                    returned = wintypes.DWORD()
                    delete = ctypes.create_string_buffer(struct.pack("<IHH", 0xA0000003, 0, 0))
                    self.api.checked(device(attacker, 0x900AC, delete, 8, None, 0, ctypes.byref(returned), None))
                finally:
                    self.api.close(attacker)

    def test_bad_paths_and_files_are_refused(self):
        for value in (Path("relative"), self.root / ".." / "outside", self.root / "bad.",
                      self.root / "bad:stream", Path("\\\\server\\share\\stage")):
            with self.subTest(path=value), self.assertRaises(PrivateDirectoryError):
                create_private_directory(value)
        self.path.write_bytes(b"original file")
        with self.assertRaises(PrivateDirectoryError):
            create_private_directory(self.path)
        with self.assertRaises(PrivateDirectoryError):
            verify_private_directory(self.path)
        self.assertEqual(self.path.read_bytes(), b"original file")

    def test_post_create_verification_failure_keeps_private_directory(self):
        with patch.object(_WindowsSecurity, "verify_security", side_effect=PrivateDirectoryError("injected")):
            with self.assertRaisesRegex(PrivateDirectoryError, "injected"):
                create_private_directory(self.path)
        self.assertTrue(self.path.is_dir())
        verify_private_directory(self.path)

    def test_utf16_native_length_cannot_wrap_into_a_different_name(self):
        name = chr(0x10000) * 16385
        with self.assertRaisesRegex(PrivateDirectoryError, "UNSAFE_PATH"):
            create_private_directory(self.root / name)
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaisesRegex(PrivateDirectoryError, "UNSAFE_PATH"):
            self.api.relative_directory(0, name, create=True)
        with self.assertRaisesRegex(PrivateDirectoryError, "UNSAFE_PATH"):
            create_private_directory(self.root / "\ud800")

    def test_token_read_failure_does_not_leave_a_leaf_handle(self):
        create_private_directory(self.path)
        with patch.object(_WindowsSecurity, "current_user", side_effect=PrivateDirectoryError("token failed")):
            with self.assertRaisesRegex(PrivateDirectoryError, "token failed"):
                verify_private_directory(self.path)
        self.path.rename(self.root / "released")


if __name__ == "__main__":
    unittest.main()
