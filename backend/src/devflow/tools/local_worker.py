"""Bounded private CPU workers for fixed index operations, never model commands."""

from __future__ import annotations

import asyncio
import ctypes
import multiprocessing
import os
import threading
from time import monotonic
from typing import Any, Literal

from contracts.validation import ContractError, loads
from devflow.infrastructure.execution.win32 import EXTENDED_LIMIT, Win32
from .executor import ExecutionControl
from .validation import canonical_bytes


_Operation = Literal["symbols", "embed", "semantic", "build_semantic"]
_CAPACITY = threading.BoundedSemaphore(2)
_RESPONSE_LIMIT = 20 * 1048576


def _job(memory_bytes: int) -> tuple[Win32, int]:
    if os.name != "nt":
        raise ContractError("Windows local worker required", "EXECUTION_CAPABILITY_UNAVAILABLE")
    api = Win32()
    job = api.create_job()
    try:
        limits = EXTENDED_LIMIT()
        limits.BasicLimitInformation.LimitFlags = 0x2000 | 0x100 | 0x8
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = memory_bytes
        api.check(api.k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        return api, job
    except BaseException:
        api.close(job)
        raise


def _watch_parent(lifetime: float) -> None:
    def watch() -> None:
        parent = multiprocessing.parent_process()
        if parent is None:
            os._exit(124)
        from multiprocessing.connection import wait
        wait([parent.sentinel], timeout=lifetime)
        os._exit(124)

    threading.Thread(target=watch, daemon=True).start()


def _child(child_handle: int, operation: _Operation, lifetime: float) -> None:
    from multiprocessing.connection import PipeConnection
    from multiprocessing.reduction import duplicate
    parent = multiprocessing.parent_process()
    if parent is None:
        return
    # Copy without stealing the parent's handle; pre-bootstrap cancellation cannot leak it.
    connection = PipeConnection(duplicate(child_handle, source_process=parent.sentinel))
    try:
        _watch_parent(lifetime)
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        os.environ["OMP_NUM_THREADS"] = "2"
        os.environ["OPENBLAS_NUM_THREADS"] = "2"
        os.environ["MKL_NUM_THREADS"] = "2"
        os.environ["TOKIO_WORKER_THREADS"] = "2"
        os.environ["RAYON_NUM_THREADS"] = "2"
        request = loads(connection.recv_bytes(48 * 1048576))
        result: Any
        if operation == "symbols":
            from .symbol_index import parse_document
            result = parse_document(request)
        elif operation == "embed":
            from .local_embeddings import embed_documents
            result = embed_documents(request)
        elif operation == "semantic":
            from .semantic_index import search_snapshot
            result = search_snapshot(request)
        elif operation == "build_semantic":
            from .semantic_index import build_snapshot
            result = build_snapshot(request)
        else:
            raise ContractError("Unsupported private worker", "INDEX_WORKER_INVALID")
        connection.send_bytes(canonical_bytes({"result": result}, _RESPONSE_LIMIT))
    except BaseException as exc:
        try:
            code = getattr(exc, "code", "INDEX_WORKER_FAILED")
            connection.send_bytes(canonical_bytes({"error": str(code)[:128]}, 1024))
        except BaseException:
            pass
    finally:
        connection.close()


def _run(operation: _Operation, request: bytes, control: ExecutionControl,
         cancelled: threading.Event, memory_bytes: int) -> Any:
    if not _CAPACITY.acquire(blocking=False):
        raise ContractError("Local indexing workers are busy", "INDEX_WORKER_BUSY")
    process = None
    parent = child = None
    api: Win32 | None = None
    job: int | None = None
    transfer: threading.Thread | None = None
    transferred = threading.Event()
    transfer_errors: list[BaseException] = []
    responses: list[Any] = []
    try:
        control.check()
        api, job = _job(memory_bytes)
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        lifetime = min(60.0, control.deadline - monotonic())
        if lifetime <= 0 or cancelled.is_set():
            raise ContractError("Local worker cancelled", "TOOL_CANCELLED")
        process = context.Process(target=_child, args=(child.fileno(), operation, lifetime), daemon=True)
        process.start()
        # Parent ownership covers blocked IPC and child startup before its watchdog.
        api.check(api.k.AssignProcessToJobObject(job, process.sentinel))
        connection = parent
        def exchange() -> None:
            try:
                connection.send_bytes(request)
                responses.append(loads(connection.recv_bytes(_RESPONSE_LIMIT)))
            except BaseException as exc:
                transfer_errors.append(exc)
            finally:
                transferred.set()
        transfer = threading.Thread(target=exchange, name="devflow-index-io")
        transfer.start()
        while not transferred.wait(.02):
            control.check()
            if cancelled.is_set():
                raise ContractError("Local worker cancelled", "TOOL_CANCELLED")
            if not process.is_alive():
                # Release the parent's retained peer so a failed bootstrap produces EOF.
                child.close()
        if transfer_errors:
            raise ContractError("Local worker transport failed", "INDEX_WORKER_FAILED") from transfer_errors[0]
        response, = responses
        control.check()
        if cancelled.is_set():
            raise ContractError("Local worker cancelled", "TOOL_CANCELLED")
        if type(response) is not dict or set(response) not in ({"result"}, {"error"}):
            raise ContractError("Invalid local worker result", "INDEX_WORKER_INVALID")
        if "error" in response:
            raise ContractError("Local indexing failed", response["error"])
        return response["result"]
    finally:
        if api is not None:
            api.close(job)
        if process is not None and process.pid is not None:
            if process.is_alive():
                process.kill()
            # Retain this exact Process/OS handle until it has actually exited.
            process.join()
            process.close()
        if parent is not None:
            parent.close()
        if child is not None:
            child.close()
        if transfer is not None:
            transfer.join()
        _CAPACITY.release()


async def run_local(operation: _Operation, request: dict[str, Any], control: ExecutionControl,
                    *, memory_bytes: int) -> Any:
    control.check()
    if operation not in {"symbols", "embed", "semantic", "build_semantic"} or type(memory_bytes) is not int or not 64 * 1048576 <= memory_bytes <= 2 * 1073741824:
        raise ValueError("Invalid local index worker limits")
    raw = canonical_bytes(request, 48 * 1048576)
    cancelled = threading.Event()
    # A raw executor Future is not swept up by asyncio.run's cancellation of Tasks.
    worker = asyncio.get_running_loop().run_in_executor(None, _run, operation, raw, control, cancelled, memory_bytes)
    cancellation: asyncio.CancelledError | None = None
    while True:
        try:
            result = await asyncio.shield(worker)
            break
        except asyncio.CancelledError as exc:
            cancellation = exc
            cancelled.set()
        except BaseException:
            if cancellation is not None:
                raise cancellation from None
            raise
    if cancellation is not None:
        raise cancellation
    return result
