# A7 Retained Staging And Publication Review

Read-only architecture review on 2026-12-06, after capture `e7e8864`. No native
implementation or new runtime experiment was performed. This document concerns
the destination boundary only; original execution/storage freezes remain the
responsibility of `RuntimeCapture`.

## Decision And Protection Limit

Retained ordinary ancestor/parent/stage handles, a protected owner/SYSTEM DACL,
exact identity/reparse checks, bounded complete package verification, and one
handle-relative no-replace rename are sufficient for the repository's declared
controlled-local boundary. They protect ordinary path replacement, destination
collision, accidental mutation and unauthorized users outside the allowed SIDs.
They do not establish immunity to a hostile same-user process, SYSTEM/admin, or
a process that already has an appropriate handle.

This limit matters especially while calling B's path-only `backup_to`: an
attribute-only handle can install a reparse point despite denying share-write.
`tests/storage/test_private_directory.py` already demonstrates that exact
operation. Holding handles and checking them before/after a path operation can
detect persistent tampering, but cannot prevent or detect every change-and-restore
race during that operation. The existing controlled-local and backup-verifier
documents expressly exclude that adversarial same-user guarantee. Do not claim
that holding a directory freezes its child names or bytes, or that refusal after
such a race proves no file was ever created outside the intended path.

If protection against that attacker becomes required, the current path-only
SQLite backup/verifier boundary is insufficient. It would need a separately
reviewed file-handle/VFS or stronger OS isolation design. That is not a necessary
extension for this increment under the existing threat boundary.

## Minimal Internal API

Proposed names, not existing APIs:

```python
with create_private_stage(trusted_parent, backup_id) as stage:
    stage.require_held()
    # Trusted coordinator copies/flushes/closes all package files and verifies.
    # stage.path is only for these existing path-based internal adapters.
    published = stage.publish_noreplace()
```

`create_private_stage` returns a non-serializable `HeldPrivateStage` with fixed
`path`, fixed final basename, captured parent/stage identities and private native
handles. It derives a distinct `.pending-<id>` and `backup-<id>` from a strictly
bounded ASCII ID, creates only the absent stage, and creates the fixed
`artifacts` child relative to that new stage. Both names are immediate children
of the same retained parent. No caller-provided relative subpath, alternate
destination parent, overwrite option, delete-on-close or recursive cleanup API
is needed.

The trusted coordinator owns completion of all copy workers and full
`verify_backup(stage.path)` before invoking publication. The native stage class
does not accept an untrusted `verified=True` or caller hash as permission. A
single retained task/worker owns the stage for the complete sequence; passive
caller cancellation must not close its handles while copy/rename work continues.

On any failure, close owned handles but retain the stage and original error.
Return/report its fixed path only after identifying the actual retained object;
do not traverse a replaced path for cleanup. If creation succeeds but subsequent
ACL verification fails, preserve the new directory as current code does.

## Retained Handle Construction

Reuse the checks in `private_directory.py`, but separate inspection from close:
the current `_verify` always closes its leaf in `finally`, and `_ancestors`
closes all ancestors on exit. Neither public function is a held capability.
A new owner should retain these handles until publication/cleanup finishes,
checking their actual volume/file identity, ordinary-directory attributes and
security descriptor without reopening them by pathname.

Open ancestors from a local drive root using the existing one-component
`NtCreateFile` relative traversal with `OBJ_DONT_REPARSE` and
`FILE_OPEN_REPARSE_POINT`. Validate the UTF-16 byte lengths as current code does.
Reject UNC, cross-volume destinations, reparse components, empty/ambiguous
components and pre-existing stage paths. No existing directory's ACL is repaired
or broadened. Prefer an application-owned private backup root; an ordinary
trusted parent must not be presented as a long-term privacy guarantee if its
permissions independently allow other users to remove or replace backups.

Create the stage with its protected DACL atomically and with **DELETE access
already present on the original source handle**. Keep that handle through
rename. The current `relative_directory` access mask lacks DELETE. Closing its
current no-share-delete handle and reopening for DELETE would create exactly the
identity gap the retained design is intended to avoid. Opening a second DELETE
handle while the original guard remains held conflicts with that guard.

Keep handle inheritance disabled. Stage/child DACLs admit only the captured
current user and SYSTEM; verify owner, protected DACL and allowed inheritable
ACEs. Verify child-file inherited access without requiring an inherited child to
have the parent's identical protected/explicit-ACE encoding. Leaf protected
directory checks and child-file permission checks are distinct operations.

## Access And Sharing Must Be Designed Together

Source stage, target parent and other ancestor handles have different jobs:

- The source stage handle requests DELETE, READ_CONTROL, read attributes and
  synchronous access, plus only needed directory rights. It denies share-delete
  so another independent opener cannot obtain DELETE and rename the stage.
  The original handle itself performs the final rename.
- The target parent handle remains the exact ordinary directory used for stage
  creation and final lookup. Preserve a no-share-delete identity guard, but its
  sharing/access combination must permit the kernel's target-directory open
  during rename. Microsoft documents that open as requesting
  `FILE_WRITE_DATA | SYNCHRONIZE` and recommends a traversal/read-attribute
  RootDirectory handle to avoid conflicts.
- Do not mechanically retain today's parent `FILE_LIST_DIRECTORY` plus
  share-read-only configuration for publication. That combination can conflict
  with the target open. A concrete candidate is a retained target-parent guard
  with `FILE_SHARE_READ | FILE_SHARE_WRITE` and no share-delete, while keeping
  the source stage's DELETE handle restrictive. This deliberately permits other
  parent writes; the DACL, fixed names and atomic no-replace rename provide the
  relevant remaining checks. Confirm the final masks with actual Windows tests.
- Legacy `verify_private_directory` reopens a leaf with no share-delete. That
  reopen can conflict with the new original stage handle's DELETE access.
  Reuse the retained source handle for its identity/ACL checks. Any necessary
  observer handle must share the already-held DELETE access; changing an
  observer's share mode does not grant it DELETE authority.

Denied share-write does not deny attribute or extended-attribute access.
Recheck reparse attributes and DACLs on retained handles before and after every
path-based copy, before package verification, and immediately before rename.
These checks provide fail-closed observations within the stated threat model,
not a continuous anti-tamper lock.

## Handle-Bound No-Replace Rename

Use one native call against the original stage handle, with the original parent
handle as `RootDirectory` and the fixed final **single component** as filename.
`NtSetInformationFile(FileRenameInformation = 10)` fits the existing native
creation boundary. The now-documented Win32 equivalent is
`SetFileInformationByHandle(FileRenameInfo = 3)` with `FILE_RENAME_INFO` and a
relative `RootDirectory`. Choose one implementation, with no path-based fallback.

For the native form, pass a zero-initialized `FILE_RENAME_INFORMATION` buffer:
`ReplaceIfExists = FALSE`, original parent `RootDirectory`, exact UTF-16 byte
`FileNameLength`, then that single component. Use native field offsets/alignment
and size checks; do not pack the structure or count Python characters. Do not
enable replace, POSIX replacement, ignore-readonly, copy fallback or volume
crossing. A preliminary `exists()` check is only diagnostic; the native
no-replace operation arbitrates a racing destination atomically.

Create a synchronous original stage handle and inspect the actual completion
status. If a pending native status is possible, retain the original handle,
buffer and I/O status through real completion; a nonnegative pending status is
not publication success. Convert NTSTATUS using the existing native error
translation, preserving a distinct collision/refusal result.

Before this call:

1. Every copy worker has finished. All target DBs are standalone, verified and
   closed; all regular-file writes were flushed/fsynced. No writer can start
   after the trusted coordinator declares copying complete.
2. The existing verifier has finished its whole inventory, database, reference,
   hash and final identity checks, and closed every file/SQLite connection.
3. Close extra descendant handles such as the `artifacts` guard only after its
   final checks. Keep the source stage and target parent handles. Windows may
   reject directory rename while descendant files are open; do not solve this
   by dropping the original stage/parent identity handles.
4. Recheck all retained identities, reparse state, protected ACL and the live
   RuntimeCapture proof. There is no await or new callback between this final
   publication check and the retained native operation beyond its owned worker.

After native success, mark the object `published` immediately with the same file
identity and fixed final name. Validate final identity/name as a confirmation,
not as the publication operation. Never report a known successful rename as
"nothing published" merely because later verification/handle close fails.
Distinguish `published_with_cleanup_error` or a retained diagnostic from a
pre-publication failure. Never automatically rename back, delete, or create a
new backup on such a retry. A failed native rename leaves the stage unchanged
and the existing destination untouched.

## Visibility, Restart And Durability

The native same-volume rename is the namespace commit. Before it, only the
pending name exists; after successful publication, the final name identifies
the same completed directory. Completed listing uses the fixed final-name
format and validates its closed manifest/package, never includes `.pending-*`,
and does not promote an interrupted stage merely because it contains a valid
manifest. A process crash after rename but before replying leaves a final
candidate that must be independently verified on restart. Package consistency
still does not prove capture provenance against a hostile local author.

File fsync plus a successful rename is not, by itself, proof that the parent
directory metadata survives sudden power loss on every Windows/filesystem/device.
Do not add an administrative volume flush or claim that an unverified directory
`FlushFileBuffers` call solves that. Limit the first guarantee to tested
same-volume publication/process-crash behavior, independently revalidate after
restart, and record power-loss durability as a separate unproven requirement
until an actual supported strategy is implemented and tested.

## Focused Native Acceptance Before Integration

- Real local-volume stage with Unicode parent path: write both SQLite images,
  raw/catalog files and manifest; whole verifier succeeds; native rename retains
  the exact stage identity and restrictive permissions.
- Stage/parent path rename attempts fail while guards are held; acquisition
  refuses incompatible existing DELETE handles, and existing writers wherever
  the selected guard denies write-sharing. The target parent's deliberately
  permitted write-sharing is tested as such. Publication still succeeds with
  its intended retained parent/stage handles.
- A racing final ordinary file, directory, junction or existing backup is never
  replaced; original bytes/ACL/identity remain unchanged and stage is retained.
- A native attribute-only reparse mutation is detected. Explicitly retain the
  existing no-same-user-immunity statement; no test should assert that share
  denial alone excludes this write.
- Legacy observer, SQLite and verifier opens are compatible with the stage's
  original DELETE handle, then are all closed before publication. An intentional
  leaked descendant handle must refuse safely, not trigger a path fallback.
- Cancellation during copies/rename/close retains the original operation; every
  error preserves failed stage and closes only owned handles. Close failure is
  visible and cannot erase an already-successful publication result.
- Kill before rename leaves only a pending stage; kill after successful rename
  leaves a final package that passes independent verification. These tests do
  not establish power-loss durability or authorization to resume a restored Run.

## Sources Checked

Repository: `infrastructure/private_directory.py`, its actual Windows tests,
`infrastructure/checkpoints/backup.py`, `infrastructure/backups/verify.py`,
`docs/implementation/backup-status.md`, and design 06/07 threat and backup scope.

Microsoft documentation read directly for this review:

- [FILE_RENAME_INFORMATION](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information): relative target handle, DELETE access, no-replace behavior, same-volume restriction and open-descendant restrictions.
- [NtSetInformationFile](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntsetinformationfile): information class 10 and user-mode entry point.
- [FILE_RENAME_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info) and [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle): Win32 handle-relative equivalent and class 3.
- [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew): sharing compatibility, DELETE/rename relationship, and the explicit attribute-access exception.
- [FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers): documented flush scope and administrative volume-flush requirement; not a portable directory durability proof.
