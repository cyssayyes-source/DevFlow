"""Supervised Git plumbing for private workspace repositories."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
from threading import Thread
from typing import BinaryIO


class GitCommandError(RuntimeError):
    """Git could not produce a verified result within its execution bounds."""


def _identity(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    if not path.is_absolute() or not path.is_file() or info.st_size > 64 * 1024 * 1024:
        raise GitCommandError("Unsupported Git executable")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class GitCommandRunner:
    """Pin the executable at composition and recheck it before each operation."""

    def __init__(self, executable: Path, *, versions: frozenset[str]) -> None:
        self.executable = executable
        self.versions = versions
        self.identity = _identity(executable)
        self.digest = hashlib.sha256(executable.read_bytes()).digest()
        self._verified = False

    @classmethod
    def discover(cls, executable: Path | None, versions: frozenset[str]) -> GitCommandRunner | None:
        if executable is None:
            return None
        try:
            return cls(executable, versions=versions)
        except (GitCommandError, OSError):
            return None

    def verify(self, directory: Path) -> None:
        if self.executable.is_relative_to(directory) or _identity(self.executable) != self.identity:
            raise GitCommandError("Git executable changed")
        if hashlib.sha256(self.executable.read_bytes()).digest() != self.digest:
            raise GitCommandError("Git executable changed")
        if not self._verified:
            version = self.run(directory, "--version", standalone=True).decode("ascii")
            if version not in self.versions:
                raise GitCommandError("Unsupported Git version")
            self._verified = True

    def run(self, directory: Path, *args: str, data: bytes = b"", index: Path | None = None,
            standalone: bool = False, timeout: float = 10) -> bytes:
        if _identity(self.executable) != self.identity or (not self._verified and args != ("--version",)):
            raise GitCommandError("Unverified Git executable")
        env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                   GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1",
                   GIT_NO_LAZY_FETCH="1", GIT_AUTHOR_NAME="DevFlow", GIT_AUTHOR_EMAIL="checkpoint@devflow.invalid",
                   GIT_COMMITTER_NAME="DevFlow", GIT_COMMITTER_EMAIL="checkpoint@devflow.invalid")
        if not standalone:
            env.update(GIT_DIR=str(directory / "git"), GIT_WORK_TREE=str(directory))
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        command = (str(self.executable), "--no-pager", "-c", "core.hooksPath=" + os.devnull,
                   "-c", "protocol.allow=never", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                   "-c", "submodule.recurse=false", *args)
        return _execute(command, directory, env, data, timeout)


def _execute(command: tuple[str, ...], directory: Path, env: dict[str, str], data: bytes, timeout: float) -> bytes:
    """Drain only bounded plumbing output. Reap the child before returning or raising."""
    limit = 4096
    output = bytearray()
    errors: list[OSError] = []

    def read(stream: BinaryIO) -> None:
        try:
            output.extend(stream.read(limit + 1))
            if len(output) > limit:
                child.kill()
        except OSError as error:
            errors.append(error)

    def write(stream: BinaryIO) -> None:
        try:
            with stream:
                stream.write(data)
        except OSError as error:
            errors.append(error)

    try:
        with subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
            assert child.stdout is not None and child.stdin is not None
            reader = Thread(target=read, args=(child.stdout,), daemon=True)
            writer = Thread(target=write, args=(child.stdin,), daemon=True)
            try:
                reader.start()
                writer.start()
                child.wait(timeout=timeout)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                for thread in (reader, writer):
                    if thread.ident is not None:
                        thread.join(timeout=1)
            if errors or child.returncode or len(output) > limit or reader.is_alive() or writer.is_alive():
                raise GitCommandError("Git plumbing failed")
            return bytes(output).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise GitCommandError("Git command unavailable or timed out") from error
