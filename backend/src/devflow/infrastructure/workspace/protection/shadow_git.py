"""Isolated Git commit support for workspace checkpoint manifests."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re

from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.ports import ProtectionObjectStore
from devflow.infrastructure.execution.git_runner import GitCommandError, GitCommandRunner


class ShadowGitRepository:
    """Store checkpoint trees in a separate bare Git repository."""

    def __init__(self, runner: GitCommandRunner | None, objects: ProtectionObjectStore) -> None:
        self.runner = runner
        self.objects = objects

    def prune_revisions(self, directory: Path, checkpoints: list[str]) -> None:
        if not checkpoints:
            return
        repository = directory / "git"
        if not repository.exists():
            return
        if self.runner is None:
            raise protection_error("PROTECTION_CLEANUP_FAILED")
        try:
            self.runner.verify(directory)
            for checkpoint in checkpoints:
                if not re.fullmatch(r"checkpoint_[0-9a-f]{32}", checkpoint):
                    raise ValueError("Invalid checkpoint reference")
                self.runner.run(directory, "update-ref", "-d", "refs/checkpoints/" + checkpoint)
            self.runner.run(directory, "gc", "--prune=now", timeout=30)
        except (OSError, ValueError, GitCommandError):
            raise protection_error("PROTECTION_CLEANUP_FAILED") from None

    def commit(self, directory: Path, checkpoint_id: str, files: list[tuple[str, str, int]]) -> str | None:
        """Build an index from raw blobs, without attributes, filters or checkout."""
        if self.runner is None:
            return None
        if not re.fullmatch(r"checkpoint_[0-9a-f]{32}", checkpoint_id):
            return None
        index = directory / (".index-" + checkpoint_id)
        repository = directory / "git"
        runner = self.runner

        def run(*args: str, data: bytes = b"") -> bytes:
            return runner.run(directory, *args, index=index, data=data)

        def oid(value: bytes) -> str:
            if not re.fullmatch(rb"[0-9a-f]{40}", value):
                raise ValueError("Unexpected Git object ID")
            return value.decode("ascii")

        try:
            runner.verify(directory)
            if not repository.exists():
                runner.run(directory, "init", "--bare", "--template=", "--object-format=sha1",
                           str(repository), standalone=True)
            entries = bytearray()
            known: dict[str, str] = {}
            for path, digest, size in files:
                if digest not in known:
                    content = self.objects.read(directory, digest, size)
                    object_id = hashlib.sha1(f"blob {size}\0".encode() + content, usedforsecurity=False).hexdigest()
                    if not (repository / "objects" / object_id[:2] / object_id[2:]).is_file():
                        if oid(run("hash-object", "-w", "--no-filters", "--stdin", data=content)) != object_id:
                            raise ValueError("Git blob identity mismatch")
                    known[digest] = object_id
                entries.extend(f"100644 {known[digest]}\t{path}\0".encode())
            run("update-index", "-z", "--index-info", data=bytes(entries))
            tree = oid(run("write-tree"))
            revision = oid(run("commit-tree", tree, "-m", checkpoint_id))
            run("update-ref", "refs/checkpoints/" + checkpoint_id, revision)
            return revision
        except (OSError, ValueError, GitCommandError):
            return None
        finally:
            index.unlink(missing_ok=True)
            index.with_name(index.name + ".lock").unlink(missing_ok=True)
