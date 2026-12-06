"""Retained private staging and native no-replace publication on Windows."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import struct
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.backups.staging import _StageNative, private_backup_stage
from devflow.infrastructure.private_directory import (
    PrivateDirectoryError,
    _WindowsSecurity,
    create_private_directory,
    verify_private_directory,
)


@unittest.skipUnless(os.name == "nt", "Windows native backup staging")
class BackupStagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.ancestor = self.root / "application"
        self.ancestor.mkdir()
        self.parent = self.ancestor / "backups"
        create_private_directory(self.parent)
        self.api = _WindowsSecurity()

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

    def private_dacl(self):
        return "D:P(A;OICI;FA;;;" + self.api.current_user() + ")(A;OICI;FA;;;SY)"

    def junction(self, path, target):
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(path), str(target)],
                       check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(path.rmdir)

    def test_write_artifacts_and_publish_original_directory_once(self):
        original = self.parent / "pending_one"
        final = self.parent / "backup_one"
        with private_backup_stage(self.parent, stage_name=original.name) as stage:
            self.assertEqual(stage.path, original)
            self.assertIsNone(stage.published_path)
            self.assertEqual(list(stage.path.iterdir()), [stage.path / "artifacts"])
            stage.require_held()
            (stage.path / "business.sqlite").write_bytes(b"database bytes")
            (stage.path / "artifacts" / "evidence.bin").write_bytes(b"retained evidence")
            stage.require_held()
            identity = original.stat().st_ino
            self.assertEqual(stage.publish(final.name), final)
            self.assertEqual(stage.published_path, final)
            self.assertEqual(stage.path, final)
            self.assertFalse(original.exists())
            self.assertEqual(final.stat().st_ino, identity)
            stage.require_held()
            with self.assertRaises(PrivateDirectoryError):
                stage.publish("backup_other")
        self.assertEqual((final / "business.sqlite").read_bytes(), b"database bytes")
        self.assertEqual((final / "artifacts" / "evidence.bin").read_bytes(), b"retained evidence")
        verify_private_directory(final)
        verify_private_directory(final / "artifacts")
        self.assertEqual(stage.published_path, final)
        with self.assertRaises(PrivateDirectoryError):
            stage.require_held()

    def test_trusted_ordinary_parent_does_not_need_a_rewritten_acl(self):
        parent = self.ancestor / "ordinary"
        parent.mkdir()
        with private_backup_stage(parent, stage_name="pending_one") as stage:
            stage.require_held()
            stage.publish("backup_one")
        verify_private_directory(parent / "backup_one")
        verify_private_directory(parent / "backup_one" / "artifacts")

    def test_unicode_parent_keeps_handle_relative_publication(self):
        parent = self.ancestor / "\u5907\u4efd \u76ee\u5f55"
        create_private_directory(parent)
        with private_backup_stage(parent, stage_name="pending_one") as stage:
            (stage.path / "artifacts" / "body.bin").write_bytes(b"unicode parent")
            self.assertEqual(stage.publish("backup_one"), parent / "backup_one")
        self.assertEqual((parent / "backup_one" / "artifacts" / "body.bin").read_bytes(), b"unicode parent")

    def test_existing_stage_directory_and_file_are_never_changed(self):
        directory = self.parent / "pending_directory"
        create_private_directory(directory)
        marker = directory / "keep.bin"
        marker.write_bytes(b"original directory")
        proof = verify_private_directory(directory)
        file = self.parent / "pending_file"
        file.write_bytes(b"original file")
        for target in (directory, file):
            with self.subTest(target=target), self.assertRaises(PrivateDirectoryError):
                with private_backup_stage(self.parent, stage_name=target.name):
                    self.fail("Existing stage was accepted")
        self.assertEqual(verify_private_directory(directory), proof)
        self.assertEqual(marker.read_bytes(), b"original directory")
        self.assertFalse((directory / "artifacts").exists())
        self.assertEqual(file.read_bytes(), b"original file")
        self.parent.rename(self.ancestor / "released")

    def test_existing_final_directory_or_file_is_not_replaced(self):
        for kind in ("directory", "file"):
            with self.subTest(kind=kind):
                final = self.parent / ("backup_" + kind)
                if kind == "directory":
                    create_private_directory(final)
                    marker = final / "keep.bin"
                    marker.write_bytes(b"original")
                    proof = verify_private_directory(final)
                else:
                    marker = final
                    marker.write_bytes(b"original")
                pending = self.parent / ("pending_" + kind)
                with private_backup_stage(self.parent, stage_name=pending.name) as stage:
                    (stage.path / "artifacts" / "new.bin").write_bytes(b"new")
                    with self.assertRaises(PrivateDirectoryError):
                        stage.publish(final.name)
                    self.assertIsNone(stage.published_path)
                    self.assertEqual(stage.path, pending)
                    with self.assertRaises(PrivateDirectoryError):
                        stage.publish("backup_second_attempt")
                self.assertEqual(marker.read_bytes(), b"original")
                self.assertEqual((pending / "artifacts" / "new.bin").read_bytes(), b"new")
                if kind == "directory":
                    self.assertEqual(verify_private_directory(final), proof)

    def test_held_ancestor_parent_and_stage_cannot_be_renamed(self):
        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            attempts = (
                (self.ancestor, self.root / "other_application"),
                (self.parent, self.ancestor / "other_backups"),
                (stage.path, self.parent / "other_stage"),
            )
            for original, replacement in attempts:
                with self.subTest(original=original), self.assertRaises(PermissionError):
                    original.rename(replacement)
                self.assertTrue(original.is_dir())
                self.assertFalse(replacement.exists())
                stage.require_held()
            stage.publish("backup_one")
        self.parent.rename(self.ancestor / "released")

    def test_artifacts_replacement_is_blocked_or_detected_by_original_identity(self):
        for kind in ("directory", "file"):
            with self.subTest(kind=kind):
                with private_backup_stage(self.parent, stage_name="pending_" + kind) as stage:
                    child, moved = stage.path / "artifacts", stage.path / "moved_artifacts"
                    try:
                        child.rename(moved)
                    except PermissionError:
                        stage.require_held()
                    else:
                        try:
                            if kind == "directory":
                                child.mkdir()
                            else:
                                child.write_bytes(b"not a directory")
                            with self.assertRaises(PrivateDirectoryError):
                                stage.require_held()
                            with self.assertRaises(PrivateDirectoryError):
                                stage.publish("backup_" + kind)
                            self.assertIsNone(stage.published_path)
                        finally:
                            child.rmdir() if kind == "directory" else child.unlink()
                            moved.rename(child)

    def test_parent_stage_and_child_acl_changes_are_detected_without_repair(self):
        for component in ("parent", "stage", "artifacts"):
            with self.subTest(component=component):
                with private_backup_stage(self.parent, stage_name="pending_" + component) as stage:
                    target = (self.parent if component == "parent" else
                              stage.path if component == "stage" else stage.path / "artifacts")
                    try:
                        self.set_dacl(target, self.private_dacl() + "(A;OICI;FR;;;WD)")
                        with self.assertRaisesRegex(PrivateDirectoryError, "DACL_REJECTED|SECURITY_CHANGED"):
                            stage.require_held()
                        with self.assertRaises(PrivateDirectoryError):
                            stage.publish("backup_" + component)
                        self.assertIsNone(stage.published_path)
                    finally:
                        self.set_dacl(target, self.private_dacl())
                verify_private_directory(target)

    def test_preexisting_junction_stage_and_parent_are_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        parent_link = self.ancestor / "linked_backups"
        self.junction(parent_link, self.parent)
        with self.assertRaises(PrivateDirectoryError):
            with private_backup_stage(parent_link, stage_name="pending_one"):
                self.fail("Reparse parent was accepted")
        stage_link = self.parent / "pending_link"
        self.junction(stage_link, outside)
        with self.assertRaises(PrivateDirectoryError):
            with private_backup_stage(self.parent, stage_name=stage_link.name):
                self.fail("Reparse stage was accepted")
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse((self.parent / "pending_one").exists())

    def test_existing_junction_destination_is_never_replaced(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.bin").write_bytes(b"unrelated original")
        final = self.parent / "backup_link"
        self.junction(final, outside)
        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            with self.assertRaises(PrivateDirectoryError):
                stage.publish(final.name)
            self.assertIsNone(stage.published_path)
        self.assertEqual((final / "keep.bin").read_bytes(), b"unrelated original")
        self.assertEqual((outside / "keep.bin").read_bytes(), b"unrelated original")
        self.assertTrue((self.parent / "pending_one" / "artifacts").is_dir())

    def test_attribute_only_child_reparse_mutation_is_detected(self):
        outside = self.root / "outside"
        outside.mkdir()
        device = self.api.kernel.DeviceIoControl
        device.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        device.restype = wintypes.BOOL
        target = ("\\??\\" + str(outside)).encode("utf-16-le")
        printable = str(outside).encode("utf-16-le")
        names = target + b"\0\0" + printable + b"\0\0"
        payload = struct.pack("<IHHHHHH", 0xA0000003, len(names) + 8, 0, 0, len(target),
                              len(target) + 2, len(printable)) + names
        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            handle = self.api.kernel.CreateFileW(str(stage.path / "artifacts"), 0x100, 7, None,
                                                3, 0x02000000 | 0x00200000, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            mutated = False
            try:
                returned = wintypes.DWORD()
                buffer = ctypes.create_string_buffer(payload)
                self.api.checked(device(handle, 0x900A4, buffer, len(payload), None, 0,
                                        ctypes.byref(returned), None))
                mutated = True
                with self.assertRaises(PrivateDirectoryError):
                    stage.require_held()
                with self.assertRaises(PrivateDirectoryError):
                    stage.publish("backup_one")
                self.assertIsNone(stage.published_path)
                self.assertEqual(list(outside.iterdir()), [])
            finally:
                if mutated:
                    delete = ctypes.create_string_buffer(struct.pack("<IHH", 0xA0000003, 0, 0))
                    self.api.checked(device(handle, 0x900AC, delete, 8, None, 0,
                                            ctypes.byref(returned), None))
                self.api.close(handle)

    def test_bad_names_paths_and_file_parent_are_refused_before_creation(self):
        invalid_names = ("", ".", "..", "../outside", "bad/name", "bad\\name", "bad.name",
                         "bad:name", "bad ", "bad\0name", "_hidden", "\u00e9", "x" * 129,
                         "CON", "NUL", "aux", "COM1", "lpt9", "bad\n")
        for name in invalid_names:
            with self.subTest(name=name), self.assertRaises(PrivateDirectoryError):
                with private_backup_stage(self.parent, stage_name=name):
                    self.fail("Invalid stage name was accepted")
        invalid_parents = (Path("relative"), self.parent / ".." / "backups",
                           Path("\\\\server\\share\\backups"))
        for parent in invalid_parents:
            with self.subTest(parent=parent), self.assertRaises(PrivateDirectoryError):
                with private_backup_stage(parent, stage_name="pending_one"):
                    self.fail("Invalid parent was accepted")
        file = self.ancestor / "file"
        file.write_bytes(b"keep")
        with self.assertRaises(PrivateDirectoryError):
            with private_backup_stage(file, stage_name="pending_one"):
                self.fail("File parent was accepted")
        self.assertEqual(file.read_bytes(), b"keep")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_bad_final_name_does_not_publish_or_escape_parent(self):
        for index, name in enumerate(("../escaped", "bad/name", "bad\\name", "bad:name", "NUL", "x" * 129)):
            with self.subTest(name=name):
                with private_backup_stage(self.parent, stage_name=f"pending_{index}") as stage:
                    with self.assertRaises(PrivateDirectoryError):
                        stage.publish(name)
                    self.assertIsNone(stage.published_path)
                    self.assertTrue(stage.path.is_dir())
        self.assertFalse((self.ancestor / "escaped").exists())

    def test_wrong_argument_types_are_refused_without_writes(self):
        for parent, name in ((str(self.parent), "pending_one"), (self.parent, None), (self.parent, 1),
                             (self.parent, Path("pending_one"))):
            with self.subTest(parent=parent, name=name), self.assertRaises((TypeError, PrivateDirectoryError)):
                with private_backup_stage(parent, stage_name=name):
                    self.fail("Wrong argument type was accepted")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_body_failure_keeps_failed_stage_and_releases_handles(self):
        with self.assertRaisesRegex(RuntimeError, "export failed"):
            with private_backup_stage(self.parent, stage_name="pending_one") as stage:
                (stage.path / "artifacts" / "partial.bin").write_bytes(b"partial export")
                raise RuntimeError("export failed")
        self.assertIsNone(stage.published_path)
        self.assertEqual((stage.path / "artifacts" / "partial.bin").read_bytes(), b"partial export")
        for operation in (stage.require_held, lambda: stage.publish("backup_one")):
            with self.assertRaises(PrivateDirectoryError):
                operation()
        stage.path.rename(self.parent / "retained_partial")
        self.parent.rename(self.ancestor / "released")

    def test_child_creation_failure_retains_stage_and_releases_all_owned_handles(self):
        original = _StageNative.create_child

        def create(api, parent, name, user, **options):
            if name == "artifacts":
                raise PrivateDirectoryError("injected native child creation failure")
            return original(api, parent, name, user, **options)

        with patch.object(_StageNative, "create_child", create):
            with self.assertRaisesRegex(PrivateDirectoryError, "injected native child"):
                with private_backup_stage(self.parent, stage_name="pending_one"):
                    self.fail("Failed child creation returned a capability")
        pending = self.parent / "pending_one"
        self.assertTrue(pending.is_dir())
        self.assertEqual(list(pending.iterdir()), [])
        verify_private_directory(pending)
        self.parent.rename(self.ancestor / "released")

    def test_parent_open_failure_releases_preceding_ancestor_handles(self):
        original = _StageNative.open_relative

        def open_relative(api, parent, name, **options):
            if name == self.parent.name:
                raise PrivateDirectoryError("injected native ancestor open")
            return original(api, parent, name, **options)

        with patch.object(_StageNative, "open_relative", open_relative):
            with self.assertRaisesRegex(PrivateDirectoryError, "injected native ancestor"):
                with private_backup_stage(self.parent, stage_name="pending_one"):
                    self.fail("Failed native open returned a capability")
        self.assertEqual(list(self.parent.iterdir()), [])
        self.ancestor.rename(self.root / "released")

    def test_initial_security_failure_retains_stage_and_releases_its_handle(self):
        with patch.object(_StageNative, "verify_security", side_effect=PrivateDirectoryError("injected security failure")):
            with self.assertRaisesRegex(PrivateDirectoryError, "injected security"):
                with private_backup_stage(self.parent, stage_name="pending_one"):
                    self.fail("Failed security verification returned a capability")
        pending = self.parent / "pending_one"
        self.assertTrue(pending.is_dir())
        verify_private_directory(pending)
        pending.rename(self.parent / "retained_partial")

    def test_native_rename_failure_retains_unpublished_stage_and_cannot_retry(self):
        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            (stage.path / "artifacts" / "keep.bin").write_bytes(b"keep failed stage")
            with patch.object(_StageNative, "rename", side_effect=PrivateDirectoryError("injected native rename")) as rename:
                with self.assertRaisesRegex(PrivateDirectoryError, "injected native rename"):
                    stage.publish("backup_one")
                with self.assertRaises(PrivateDirectoryError):
                    stage.publish("backup_two")
                self.assertEqual(rename.call_count, 1)
            self.assertIsNone(stage.published_path)
            self.assertEqual(stage.path, self.parent / "pending_one")
            self.assertFalse((self.parent / "backup_one").exists())
        self.assertEqual((stage.path / "artifacts" / "keep.bin").read_bytes(), b"keep failed stage")
        self.parent.rename(self.ancestor / "released")

    def test_open_descendant_refuses_publication_without_a_path_fallback(self):
        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            file = stage.path / "artifacts" / "held.bin"
            file.write_bytes(b"held original")
            with file.open("rb") as held:
                with self.assertRaises(PrivateDirectoryError):
                    stage.publish("backup_one")
                self.assertIsNone(stage.published_path)
                self.assertEqual(held.read(), b"held original")
                self.assertTrue(stage.path.is_dir())
                self.assertFalse((self.parent / "backup_one").exists())
            with self.assertRaises(PrivateDirectoryError):
                stage.publish("backup_one")
        self.parent.rename(self.ancestor / "released")

    def test_original_stage_and_parent_remain_guarded_at_native_rename(self):
        original = _StageNative.rename
        pending = self.parent / "pending_one"
        inspected = False

        def rename(api, source, parent, name):
            nonlocal inspected
            with self.assertRaises(PermissionError):
                pending.rename(self.parent / "other_stage")
            with self.assertRaises(PermissionError):
                self.parent.rename(self.ancestor / "other_backups")
            inspected = True
            return original(api, source, parent, name)

        with private_backup_stage(self.parent, stage_name=pending.name) as stage:
            with patch.object(_StageNative, "rename", rename):
                self.assertEqual(stage.publish("backup_one"), self.parent / "backup_one")
        self.assertTrue(inspected)

    def test_replaced_child_during_native_boundary_is_detected_after_publication(self):
        original = _StageNative.rename
        final = self.parent / "backup_one"
        pending = self.parent / "pending_one"

        def rename(api, source, parent, name):
            (pending / "artifacts").rename(pending / "original_artifacts")
            replacement = api.create_child(source, "artifacts", api.current_user(), delete_access=False)
            api.close(replacement)
            return original(api, source, parent, name)

        with private_backup_stage(self.parent, stage_name=pending.name) as stage:
            (stage.path / "artifacts" / "keep.bin").write_bytes(b"original evidence")
            with patch.object(_StageNative, "rename", rename):
                with self.assertRaisesRegex(PrivateDirectoryError, "IDENTITY_CHANGED"):
                    stage.publish(final.name)
            self.assertEqual(stage.published_path, final)
            self.assertEqual((final / "original_artifacts" / "keep.bin").read_bytes(), b"original evidence")
            self.assertEqual(list((final / "artifacts").iterdir()), [])
        self.assertFalse(pending.exists())

    def test_child_reopen_failure_does_not_hide_successful_publication(self):
        final = self.parent / "backup_one"
        original = _StageNative.open_relative

        def open_relative(api, parent, name, **options):
            if name == "artifacts" and final.exists():
                raise PrivateDirectoryError("injected child reopen failure")
            return original(api, parent, name, **options)

        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            (stage.path / "artifacts" / "keep.bin").write_bytes(b"published")
            with patch.object(_StageNative, "open_relative", open_relative):
                with self.assertRaisesRegex(PrivateDirectoryError, "injected child reopen"):
                    stage.publish(final.name)
            self.assertEqual(stage.published_path, final)
            self.assertEqual(stage.path, final)
            self.assertFalse((self.parent / "pending_one").exists())
            self.assertEqual((final / "artifacts" / "keep.bin").read_bytes(), b"published")
            with self.assertRaises(PrivateDirectoryError):
                stage.require_held()
        self.parent.rename(self.ancestor / "released")

    def test_successful_rename_is_reported_even_when_postcheck_fails(self):
        final = self.parent / "backup_one"
        original = _StageNative.rename

        def rename(api, source, parent, name):
            original(api, source, parent, name)
            self.set_dacl(final, self.private_dacl() + "(A;OICI;FR;;;WD)")

        with private_backup_stage(self.parent, stage_name="pending_one") as stage:
            (stage.path / "artifacts" / "keep.bin").write_bytes(b"published")
            try:
                with patch.object(_StageNative, "rename", rename):
                    with self.assertRaisesRegex(PrivateDirectoryError, "DACL_REJECTED|SECURITY_CHANGED"):
                        stage.publish(final.name)
                self.assertEqual(stage.published_path, final)
                self.assertEqual(stage.path, final)
                self.assertFalse((self.parent / "pending_one").exists())
                self.assertEqual((final / "artifacts" / "keep.bin").read_bytes(), b"published")
                with self.assertRaises(PrivateDirectoryError):
                    stage.publish("backup_second_attempt")
            finally:
                if final.exists():
                    self.set_dacl(final, self.private_dacl())
        self.assertEqual(stage.published_path, final)
        verify_private_directory(final)

    def test_close_error_does_not_erase_publication_and_other_handles_are_closed(self):
        original = _StageNative.close
        inject = False
        injected = False

        def close(api, handle):
            nonlocal injected
            original(api, handle)
            if inject and not injected:
                injected = True
                raise PrivateDirectoryError("injected close failure after release")

        with patch.object(_StageNative, "close", close):
            with self.assertRaises(ExceptionGroup):
                with private_backup_stage(self.parent, stage_name="pending_one") as stage:
                    stage.publish("backup_one")
                    inject = True
        self.assertTrue(injected)
        self.assertEqual(stage.published_path, self.parent / "backup_one")
        with self.assertRaises(PrivateDirectoryError):
            stage.require_held()
        self.parent.rename(self.ancestor / "released")

    def test_body_and_cleanup_errors_are_both_reported(self):
        original = _StageNative.close
        inject = False
        injected = False

        def close(api, handle):
            nonlocal injected
            original(api, handle)
            if inject and not injected:
                injected = True
                raise PrivateDirectoryError("injected cleanup failure")

        with patch.object(_StageNative, "close", close):
            with self.assertRaises(ExceptionGroup) as raised:
                with private_backup_stage(self.parent, stage_name="pending_one") as stage:
                    (stage.path / "artifacts" / "partial.bin").write_bytes(b"partial")
                    inject = True
                    raise RuntimeError("original exporter error")
        self.assertTrue(injected)
        self.assertEqual([str(error) for error in raised.exception.exceptions],
                         ["original exporter error", "injected cleanup failure"])
        self.assertIsNone(stage.published_path)
        self.assertEqual((stage.path / "artifacts" / "partial.bin").read_bytes(), b"partial")
        self.parent.rename(self.ancestor / "released")


if __name__ == "__main__":
    unittest.main()
