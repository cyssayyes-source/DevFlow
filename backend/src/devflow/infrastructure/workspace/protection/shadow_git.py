"""Isolated Git commit support for workspace checkpoint manifests."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess

from devflow.infrastructure.workspace.protection_store import protection_error


class ContentObjectReader:
    def read(self, directory: Path, digest: str, size: int) -> bytes:
        raise NotImplementedError


class ShadowGitRepository:
    """Store checkpoint trees in a separate bare Git repository."""

    def __init__(self, executable: Path | None, objects: ContentObjectReader) -> None:
        self.executable = executable
        self.objects = objects

    def prune_revisions(self, directory: Path, checkpoints: list[str]) -> None:
        if self.executable is None or not checkpoints:
            return
        repository = directory / "git"
        if not repository.exists():
            return
        env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
        env.update(GIT_DIR=str(repository), GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        try:
            for checkpoint in checkpoints:
                if not re.fullmatch(r"checkpoint_[0-9a-f]{32}", checkpoint):
                    raise ValueError("Invalid checkpoint reference")
                subprocess.run((str(self.executable), "-c", "core.hooksPath=" + os.devnull,
                    "update-ref", "-d", "refs/checkpoints/" + checkpoint), cwd=directory, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=10, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            subprocess.run((str(self.executable), "-c", "gc.auto=0", "gc", "--prune=now"), cwd=directory,
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=30, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, ValueError, subprocess.SubprocessError):
            raise protection_error("PROTECTION_CLEANUP_FAILED") from None

    def commit(self, directory: Path, checkpoint_id: str, files: list[tuple[str, str, int]]) -> str | None:
        """Build an index from raw blobs, without attributes, filters or checkout."""
        if self.executable is None:
            return None
        index = directory / (".index-" + checkpoint_id)
        repository = directory / "git"
        env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
        env.update(GIT_DIR=str(repository), GIT_WORK_TREE=str(directory), GIT_INDEX_FILE=str(index),
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                   GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
                   GIT_AUTHOR_NAME="DevFlow", GIT_AUTHOR_EMAIL="checkpoint@devflow.invalid",
                   GIT_COMMITTER_NAME="DevFlow", GIT_COMMITTER_EMAIL="checkpoint@devflow.invalid")

        def run(*args: str, data: bytes = b"") -> bytes:
            assert self.executable is not None
            return subprocess.run(
                (str(self.executable), "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never",
                 "-c", "maintenance.auto=false", "-c", "gc.auto=0", "-c", "submodule.recurse=false", *args),
                cwd=directory, env=env, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=10, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()

        def oid(value: bytes) -> str:
            if not re.fullmatch(rb"[0-9a-f]{40}", value):
                raise ValueError("Unexpected Git object ID")
            return value.decode("ascii")

        try:
            if not repository.exists():
                initialize_env = {name: value for name, value in env.items()
                                  if name not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
                subprocess.run((str(self.executable), "-c", "core.hooksPath=" + os.devnull,
                    "-c", "protocol.allow=never", "init", "--bare", "--template=", "--object-format=sha1",
                    str(repository)), cwd=directory, env=initialize_env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        finally:
            index.unlink(missing_ok=True)
            index.with_name(index.name + ".lock").unlink(missing_ok=True)
