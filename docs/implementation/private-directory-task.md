# A New Private Storage Directory

Implementation owner: continuation_sources subagent. New narrow A-owned module
backend/src/devflow/infrastructure/private_directory.py, new
tests/storage/test_private_directory.py, docs/implementation/private-directory-status.md.
Do not edit bootstrap, existing directories, C win32 files, dependencies,
pyproject, other tests or progress. Do not commit. Root reviews and commits.

Need a production Windows primitive for a future trusted backup staging directory:
create_private_directory(path: Path) -> immutable identity/proof, and
verify_private_directory(path: Path, expected_identity=...) -> proof. Determine
precise minimal signatures after reading existing security design and filesystem
patterns. Creation only for an absent final directory with existing trusted
ordinary parents; never change permissions or content of an existing directory.
No recursive mkdir, deletion/cleanup, overwrite or shell-generated ACL commands.

Use documented native Windows structured security APIs via ctypes without new
dependencies. Apply a protected DACL at directory creation using SECURITY_ATTRIBUTES,
owner=current process token user; allow current user and LocalSystem full access
with object/container inheritance. Do not rely on inherited broad ACL then later
tighten a potentially exposed directory. Verify actual descriptor owner/DACL/
protection/ACE identities and ordinary non-reparse directory identity using held
handles. Fail explicitly outside supported Windows. Null DACL, Everyone/Users/
Authenticated Users allow, unexpected ACEs, links/reparse/parent substitution,
foreign owner, malformed/cross-platform paths must reject. Handle lifetimes and
native return errors must be exact; no arbitrary code or child process execution.

Clarify in docs this does not defend against admin privilege or same-user hostile
process, is no data-directory lease or execution/backup proof, and does not harden
old directories. Only new staging directory gets these permissions. Tests use
test-owned temporary paths and inspect actual descriptor/child inheritance. Cover
already exists untouched, siblings unaffected, rejected insecure directory,
reparse path refusal, identity substitution, handle release and API error. Do not
chmod or delete any directory outside test-owned fixture cleanup.

Run focused real Windows tests and normal-import strict mypy. Send signatures and
evidence; retain failure attempts in status. No bootstrap/public/backup export use
until root integrates and jointly verifies both DB/artifact/checkpoint boundaries.
