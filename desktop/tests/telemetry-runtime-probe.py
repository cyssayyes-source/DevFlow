"""Private module-entry probe for the shipped Python; no business bootstrap."""

import argparse
import ctypes
from dataclasses import asdict
import importlib.util
import json
import multiprocessing
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", action="store_true", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.parse_args()
    assert not getattr(sys, "frozen", False)
    assert importlib.util.find_spec("langfuse") is None
    assert importlib.util.find_spec("httpx") is None
    from devflow.integrations.telemetry.worker import ProcessTelemetry, TelemetryConfig, build_telemetry

    disabled = build_telemetry()
    assert not multiprocessing.active_children()
    assert "devflow.integrations.telemetry.sdk" not in sys.modules
    assert disabled.close().closed

    worker = ProcessTelemetry(TelemetryConfig(enabled=True,
        endpoint="https://unconfigured.invalid", public_key="pk-probe", secret_key="sk-probe",
        approved_scope="metadata-v1", request_timeout=0.1))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    original = kernel.OpenProcess(0x100000, False, worker._process.pid)
    if not original:
        worker.close()
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        deadline = time.monotonic() + 10
        while not worker._ring.ready.value and time.monotonic() < deadline:
            time.sleep(0.01)
        assert worker._ring.ready.value == 2
        assert worker.stats().failed == 1
        started = time.monotonic()
        closed = worker.close(0.5)
        duration = time.monotonic() - started
        assert closed.closed and duration < 1
        assert kernel.WaitForSingleObject(original, 1000) == 0
        assert not multiprocessing.active_children()
        print(json.dumps({"python": sys.version.split()[0], "executable": sys.executable,
            "frozen": False, "default_spawned": False, "sdk_installed": False,
            "missing_sdk": asdict(closed), "original_worker_exited": True,
            "close_seconds": round(duration, 4)}))
    finally:
        worker.close()
        kernel.CloseHandle(original)


if __name__ == "__main__":
    main()
