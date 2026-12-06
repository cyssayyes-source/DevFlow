# New Private Windows Directories

`create_private_directory(Path)` creates one absent final directory with a
protected DACL supplied in the original `NtCreateFile` call. It returns an
immutable `PrivateDirectoryIdentity(path, volume_serial, file_id, owner_sid)`.
`verify_private_directory(Path, expected_identity=...)` checks ordinary directory
identity, actual owner and the complete DACL through a held native handle.

Only the current process token user and LocalSystem have inheritable full access.
No inherited, extra, missing, null, deny, callback or conditional ACE is accepted.
No dependency, shell ACL operation, recursive creation, overwrite, existing ACL
repair or automatic deletion is used. Existing ordinary trusted parents are a
prerequisite. Unsupported platforms, UNC/device/relative paths, reparse points,
foreign owner, identity changes and native errors fail explicitly. A directory
left after post-creation verification failure stays available for inspection.

Traversal opens each single component relative to the original parent HANDLE
using `NtCreateFile`/`OBJECT_ATTRIBUTES.RootDirectory`, `OBJ_DONT_REPARSE` and
`FILE_OPEN_REPARSE_POINT`. Creation uses that same relative operation and supplies
the owner/DACL in its `OBJECT_ATTRIBUTES.SecurityDescriptor`; verification uses
the returned original handle. Ancestor attributes are checked before traversal
and again before normal exit. This does not reopen a composed path for creation.

Handles request directory-list access and omit write/delete sharing to restrict
ordinary writers and rename. These flags alone do not block attribute-only
reparse changes, so they are not the traversal security boundary. An already-open
conflicting writer prevents entry. Handles are closed on success and failure,
and parent cleanup attempts continue if one close reports an error.

This result is a point-in-time observation, not a retained directory lease. It
does not isolate administrators or hostile processes running as the same user,
verify executor retirement, provide encryption or establish trusted backup
provenance. Future export must hold its own live ownership and freeze boundaries,
recheck this exact identity and ACL, and publish only a fully verified package.
Existing application data directories are not hardened by this increment.

## Verification

The first real Windows round exposed attribute-only handles not blocking parent
rename; adding `FILE_LIST_DIRECTORY` closed that case. A test also incorrectly
tried reading attributes after removing its own access; it now asserts refusal
and restores only its own fixture ACL for cleanup. The resulting nine tests passed.

C independent review then reproduced a real `FSCTL_SET_REPARSE_POINT` mount point
change through a second write handle while all ancestor handles were held. That
redirected creation despite delete sharing being denied. The implementation now
omitted write sharing, which blocked GENERIC_WRITE but C then reproduced the same
redirect with only FILE_WRITE_ATTRIBUTES. The final implementation uses relative
native handles instead. A permanent real DeviceIoControl test changes the parent
after the final pre-check but before native creation: the mount-point attack
succeeds, creation is refused, and no directory appears in the outside target.
This test removes only its own temporary reparse point during cleanup.

The other real Windows cases cover native write-handle refusal inside the create
window, an already-open parent writer, real junction rejection, protected ACL
and inherited child permissions, null/broad/extra/missing ACL rights, foreign
owner expectation, existing data/sibling preservation, identity replacement and
cleanup on exceptions. Initial successful sharing-only tests did not establish
protection against the attribute-only attack; both review findings are retained.

Final focused verification on the current implementation: all 13 real Windows
tests passed without skips (`python -m unittest tests.storage.test_private_directory
-v`). Normal-import, nonincremental strict mypy passed for
`backend/src/devflow/infrastructure/private_directory.py`; its only diagnostic
was the repository's unrelated unused `contracts.*` override warning.

No bootstrap, application directory, public capability or export path consumes
this primitive yet. Complete backup/restore/upgrade acceptance remains pending.

Independent A review reproduced two further P2 issues: supplementary Unicode
could overflow the native 16-bit byte length and create a truncated name, and a
token query failure after leaf open leaked the leaf handle. UTF-16 lengths are now
checked before any native conversion, including the terminating unit; the token
is obtained before opening the leaf. Both permanent regressions pass, together
with the existing attack and ACL matrix: 15 tests, 0.122 seconds, no skips.
Normal-import nonincremental strict mypy passes the production module.
