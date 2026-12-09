"""Explicit pinned model provisioning, separate from every runtime tool query."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
from time import monotonic
from typing import BinaryIO, ContextManager, Protocol, Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from contracts.validation import ContractError
from devflow.infrastructure.private_directory import create_private_directory, verify_private_directory
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.executor import ExecutionControl
from devflow.tools.local_embeddings import locked_model, model_manifest


_HOSTS = frozenset({"huggingface.co", "cdn-lfs.huggingface.co", "cdn-lfs-us-1.hf.co", "cas-bridge.xethub.hf.co"})
_CHUNK = 65536
_TIMEOUT = 10.0
_STAGING = re.compile(r"download-[0-9a-f]{32}")


def _safe_url(url: str) -> None:
    value = urlsplit(url)
    if (value.scheme != "https" or value.hostname not in _HOSTS or value.port not in (None, 443)
            or value.username is not None or value.password is not None or value.fragment):
        raise ContractError("Unapproved model download origin", "INDEX_DOWNLOAD_ORIGIN_DENIED")


class _PinnedRedirect(HTTPRedirectHandler):
    max_redirections = 3
    max_repeats = 1

    def redirect_request(self, req: Request, fp: Any, code: int, msg: str,
            headers: Any, newurl: str) -> Request | None:
        _safe_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True, slots=True)
class DownloadResponse:
    stream: BinaryIO
    length: int | None


class ModelTransport(Protocol):
    def __call__(self, url: str, timeout: float) -> ContextManager[DownloadResponse]: ...


@contextmanager
def _https(url: str, timeout: float) -> Iterator[DownloadResponse]:
    _safe_url(url)
    opener = build_opener(ProxyHandler({}), _PinnedRedirect())
    request = Request(url, headers={"User-Agent": "DevFlow-local-index/1", "Accept-Encoding": "identity"})
    try:
        response = opener.open(request, timeout=timeout)
    except (URLError, TimeoutError) as error:
        raise ContractError("Pinned model download failed", "INDEX_DOWNLOAD_FAILED") from error
    with response:
        _safe_url(response.geturl())
        if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
            raise ContractError("Unexpected model download response", "INDEX_DOWNLOAD_RESPONSE_INVALID")
        raw = response.headers.get("Content-Length")
        if raw is not None and (not raw.isascii() or not raw.isdecimal()):
            raise ContractError("Invalid model content length", "INDEX_DOWNLOAD_RESPONSE_INVALID")
        try:
            yield DownloadResponse(response, None if raw is None else int(raw))
        except (URLError, TimeoutError, ConnectionError) as error:
            raise ContractError("Pinned model transfer failed", "INDEX_DOWNLOAD_FAILED") from error


def _directory(path: Path) -> None:
    if (not path.is_absolute() or os.name == "nt" and not re.fullmatch(r"[A-Za-z]:\\", path.anchor)
            or ".." in path.parts):
        raise ContractError("An absolute local model directory is required", "INDEX_MODEL_NOT_READY")
    for parent in (path, *path.parents):
        info = parent.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400 or parent.is_symlink():
            raise ContractError("Model paths cannot contain links", "INDEX_MODEL_MISMATCH")


def verify_model_directory(path: Path, control: ExecutionControl) -> Path:
    """Provisioning verification only; optional engines are never imported here."""
    control.check()
    if path.name.casefold() == "model_optimized.onnx":
        path = path.parent
    _directory(path)
    with locked_model(path):
        for name, (size, expected) in model_manifest()["files"].items():
            control.check()
            item = path / name
            info = item.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size
                    or getattr(info, "st_file_attributes", 0) & 0x400 or item.is_symlink()):
                raise ContractError("Model companion file differs", "INDEX_MODEL_MISMATCH")
            actual = hashlib.sha256()
            # T holds all original native model handles without write/delete
            # sharing while these cancellable bounded reads verify each file.
            with item.open("rb") as stream:
                observed = 0
                while raw := stream.read(_CHUNK):
                    control.check()
                    observed += len(raw)
                    if observed > size:
                        raise ContractError("Model file size changed", "INDEX_MODEL_MISMATCH")
                    actual.update(raw)
            if observed != size or actual.hexdigest() != expected:
                raise ContractError("Model file digest differs", "INDEX_MODEL_MISMATCH")
    control.check()
    return path


class LocalIndexDownloader:
    """One explicitly confirmed, bounded download under the original data lease."""

    def __init__(self, directory: Path, *, require_held: Callable[[], None],
                 transport: ModelTransport = _https) -> None:
        if not callable(require_held) or not callable(transport):
            raise TypeError("Trusted original management ownership and transport are required")
        self.directory, self.require_held, self._transport = directory, require_held, transport
        self.require_held()
        self._identity = (verify_private_directory(directory) if directory.exists()
            else create_private_directory(directory))
        self._workspace = WindowsWorkspace(directory)

    def _owned(self) -> None:
        self.require_held()
        verify_private_directory(self.directory, expected_identity=self._identity)

    def _remove_stage(self, stage: Path) -> None:
        self._owned()
        verify_private_directory(stage)
        expected = set(model_manifest()["files"])
        entries = list(stage.iterdir())
        if len(entries) > len(expected) or any(item.name not in expected for item in entries):
            raise ContractError("Unexpected model staging content", "INDEX_DOWNLOAD_STAGING_INVALID")
        for item in entries:
            info = item.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ContractError("Unsafe model staging content", "INDEX_DOWNLOAD_STAGING_INVALID")
        for item in entries:
            item.unlink()
        stage.rmdir()

    def recover(self) -> None:
        """Remove only recognized private incomplete stages; never resume network."""
        self._owned()
        with self._workspace.directory():
            entries = list(self.directory.iterdir())
            if len(entries) > 64:
                raise ContractError("Model management directory exceeds its bound", "INDEX_DOWNLOAD_STAGING_INVALID")
            for path in entries:
                if _STAGING.fullmatch(path.name):
                    self._remove_stage(path)

    def download(self, *, confirmed: bool, control: ExecutionControl,
                 progress: Callable[[dict[str, Any]], None]) -> Path:
        if confirmed is not True:
            raise ContractError("Explicit model download confirmation is required", "INDEX_DOWNLOAD_CONFIRMATION_REQUIRED")
        control.check()
        self._owned()
        manifest = model_manifest()
        total = sum(value[0] for value in manifest["files"].values())
        final: Path = self.directory / ("model-" + manifest["revision"])
        received = 0

        def report(phase: str, name: str | None = None) -> None:
            progress({"phase": phase, "file": name, "received_bytes": received, "total_bytes": total})

        with self._workspace.directory():
            if final.exists():
                report("verifying")
                verify_model_directory(final, control)
                received = total
                report("ready")
                return final
            stage = self.directory / ("download-" + uuid4().hex)
            stage_identity = create_private_directory(stage)
            try:
                with WindowsWorkspace(stage).directory():
                    for name, (size, expected) in manifest["files"].items():
                        control.check()
                        self._owned()
                        report("downloading", name)
                        url = ("https://huggingface.co/" + manifest["repository"] + "/resolve/"
                            + manifest["revision"] + "/" + name + "?download=true")
                        with self._transport(url, min(_TIMEOUT, max(.1, control.deadline - monotonic()))) as response:
                            if response.length is not None and response.length != size:
                                raise ContractError("Model content length differs", "INDEX_DOWNLOAD_SIZE_MISMATCH")
                            actual, length = hashlib.sha256(), 0
                            with (stage / name).open("xb") as target:
                                while True:
                                    control.check()
                                    raw = response.stream.read(min(_CHUNK, size - length + 1))
                                    control.check()
                                    if not raw:
                                        break
                                    length += len(raw)
                                    if length > size:
                                        raise ContractError("Model response exceeds its pinned size", "INDEX_DOWNLOAD_SIZE_MISMATCH")
                                    target.write(raw)
                                    actual.update(raw)
                                    received += len(raw)
                                    report("downloading", name)
                                target.flush()
                                os.fsync(target.fileno())
                            if length != size or actual.hexdigest() != expected:
                                raise ContractError("Downloaded model file differs", "INDEX_DOWNLOAD_DIGEST_MISMATCH")
                    report("verifying")
                    verify_model_directory(stage, control)
                self._owned()
                verify_private_directory(stage, expected_identity=stage_identity)
                control.check()
                stage.rename(final)
                verify_private_directory(final, expected_identity=type(stage_identity)(
                    str(final), stage_identity.volume_serial, stage_identity.file_id, stage_identity.owner_sid))
                report("ready")
                return final
            finally:
                if stage.exists():
                    self._remove_stage(stage)
