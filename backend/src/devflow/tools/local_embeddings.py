"""Pinned offline CPU embeddings; provisioning is separate from all queries."""

from __future__ import annotations

import base64
from contextlib import contextmanager, ExitStack
import ctypes
from dataclasses import dataclass
import hashlib
from importlib.metadata import version
from importlib.resources import files
import math
import os
from pathlib import Path
import re
import stat
import struct
from typing import Any, Iterator

from contracts.validation import ContractError, loads
from .executor import ExecutionControl
from .local_worker import run_local
from .validation import digest


def model_manifest() -> dict[str, Any]:
    value: dict[str, Any] = loads(files("devflow.tools").joinpath("local-embedding-v1.json").read_bytes())
    return value


def _verify(directory: Path) -> None:
    manifest = model_manifest()
    if not directory.is_absolute() or os.name == "nt" and not re.fullmatch(r"[A-Za-z]:\\", directory.anchor):
        raise ContractError("Explicit local model directory required", "INDEX_MODEL_NOT_READY")
    for parent in (directory, *directory.parents):
        info = parent.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ContractError("Model directory cannot contain links", "INDEX_MODEL_MISMATCH")
    for name, (size, sha256) in manifest["files"].items():
        path = directory / name
        info = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ContractError("Local model file differs", "INDEX_MODEL_MISMATCH")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                raise ContractError("Local model digest differs", "INDEX_MODEL_MISMATCH")


@contextmanager
def locked_model(directory: Path) -> Iterator[None]:
    """Keep the verified weights and companions immutable while native libraries open them."""
    import msvcrt
    import os
    from devflow.infrastructure.execution.win32 import Win32
    from devflow.infrastructure.workspace.windows import WindowsWorkspace
    workspace = WindowsWorkspace(directory)
    api = Win32()
    with ExitStack() as stack:
        stack.enter_context(workspace.directory())
        for name in model_manifest()["files"]:
            handle = api.k.CreateFileW(str(directory / name), 0x80000000, 1, None, 3, 0x200000, None)
            if handle == -1 or handle == ctypes.c_void_p(-1).value:
                raise ContractError("Local model is unavailable for locked reading", "INDEX_MODEL_NOT_READY")
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                api.close(handle)
                raise
            stream = stack.enter_context(os.fdopen(fd, "rb"))
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ContractError("Model aliases are unsupported", "INDEX_MODEL_MISMATCH")
        _verify(directory)
        yield


def _versions() -> dict[str, str]:
    expected = {"fastembed": "0.9.1", "onnxruntime": "1.32.0", "tokenizers": "0.23.3", "numpy": "2.5.5"}
    if any(version(name) != expected_version for name, expected_version in expected.items()):
        raise ContractError("Embedding libraries differ", "INDEX_PROFILE_MISMATCH")
    return expected


def embed_documents(request: dict[str, Any]) -> list[str]:
    with locked_model(Path(request["directory"])):
        return _embed_documents(request)


def _embed_documents(request: dict[str, Any]) -> list[str]:
    # Guard the data path even if a future package attempts a cache fallback.
    import os
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import socket
    def deny_network(*args: Any, **kwargs: Any) -> Any:
        raise OSError("Offline embedding worker")
    setattr(socket.socket, "connect", deny_network)
    setattr(socket.socket, "connect_ex", deny_network)
    setattr(socket, "create_connection", deny_network)
    from fastembed import TextEmbedding
    from tokenizers import Tokenizer

    _versions()
    directory = Path(request["directory"])
    _verify(directory)
    manifest = model_manifest()
    texts = request["texts"]
    if (type(texts) is not list or not 1 <= len(texts) <= 512
            or any(type(text) is not str or not text or len(text) > 16384 for text in texts)):
        raise ContractError("Embedding batch exceeds bounds", "INDEX_EMBEDDING_LIMIT")
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.no_truncation()
    if any(len(tokenizer.encode(text).ids) > manifest["max_tokens"] for text in texts):
        raise ContractError("Embedding input exceeds model context", "INDEX_EMBEDDING_LIMIT")
    model = TextEmbedding(manifest["model"], specific_model_path=str(directory), local_files_only=True,
        threads=2, providers=["CPUExecutionProvider"], cuda=False)
    vectors = []
    for vector in model.embed(texts, batch_size=8, parallel=None):
        values = [float(item) for item in vector]
        if (len(values) != manifest["dimensions"] or any(not math.isfinite(item) for item in values)
                or sum(item * item for item in values) < 1e-12):
            raise ContractError("Embedding returned an invalid vector", "INDEX_RESULT_INVALID")
        vectors.append(base64.b64encode(struct.pack("<" + "f" * len(values), *values)).decode("ascii"))
    _verify(directory)
    return vectors


class LocalEmbeddings:
    """Explicit local model binding; no download or source scanning API."""

    def __init__(self, directory: str) -> None:
        self.directory = Path(directory)
        if self.directory.name.casefold() == "model_optimized.onnx":
            self.directory = self.directory.parent
        try:
            _verify(self.directory)
        except OSError as exc:
            raise ContractError("Local model files are missing or unavailable", "INDEX_MODEL_NOT_READY") from exc
        self.manifest = model_manifest()
        self.profile_sha256 = digest({"manifest": self.manifest, "libraries": _versions(),
            "provider": "CPUExecutionProvider", "threads": 2, "batch_size": 8, "offline": True})

    async def embed(self, texts: tuple[str, ...], control: ExecutionControl) -> tuple[bytes, ...]:
        if type(texts) is not tuple:
            raise TypeError("Embedding input must be an owned tuple")
        result = await run_local("embed", {"directory": str(self.directory), "texts": list(texts)},
                                 control, memory_bytes=1536 * 1048576)
        vectors = tuple(base64.b64decode(item, validate=True) for item in result)
        if len(vectors) != len(texts) or any(len(item) != 4 * self.manifest["dimensions"] for item in vectors):
            raise ContractError("Embedding batch differs", "INDEX_RESULT_INVALID")
        return vectors


@dataclass(frozen=True)
class SemanticSearchSettings:
    enabled: bool = False
    model_path: str | None = None

    def create_embeddings(self) -> LocalEmbeddings | None:
        if type(self.enabled) is not bool:
            raise ValueError("Semantic search enablement must be explicit")
        if not self.enabled:
            return None
        if not self.model_path:
            raise ContractError("Download the offline model or select its path", "INDEX_MODEL_NOT_READY")
        return LocalEmbeddings(self.model_path)


def offline_model_options() -> dict[str, Any]:
    manifest = model_manifest()
    return {"enabled_by_default": False, "download_required_if_missing": True,
        "download_requires_confirmation": True,
        "download_size_bytes": sum(value[0] for value in manifest["files"].values()),
        "model": manifest["model"], "repository": manifest["repository"], "revision": manifest["revision"],
        "weight_file": "model_optimized.onnx", "required_files": list(manifest["files"]),
        "accepted_paths": ["model_directory", "weight_file"], "runtime_network": False}
