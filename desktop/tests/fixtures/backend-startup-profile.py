"""Bounded stack samples for an isolated packaged-backend startup diagnosis."""

from __future__ import annotations

import json
from pathlib import Path
import runpy
import sys
import threading
import time


def main() -> None:
    application, data, output = (Path(value).resolve() for value in sys.argv[1:4])
    started = time.monotonic()
    initial_cpu = time.process_time()
    main_thread = threading.get_ident()
    stopped = threading.Event()
    samples: list[dict[str, object]] = []
    report = output / "startup-profile.json"
    temporary = output / "startup-profile.tmp"

    def location(filename: str) -> str:
        path = Path(filename)
        if not path.is_absolute():
            return path.as_posix()
        for prefix, root in (("application", application), ("python", Path(sys.base_prefix))):
            try:
                return prefix + "/" + path.relative_to(root).as_posix()
            except ValueError:
                pass
        return path.name

    def publish(*, complete: bool = False) -> None:
        document = {"format": 1, "interval_ms": 100, "complete": complete,
                    "wall_ms": round((time.monotonic() - started) * 1000),
                    "cpu_ms": round((time.process_time() - initial_cpu) * 1000),
                    "samples": samples}
        temporary.write_text(json.dumps(document, separators=(",", ":")), encoding="ascii")
        temporary.replace(report)

    def sample() -> None:
        while not stopped.wait(0.1) and len(samples) < 600:
            frame = sys._current_frames().get(main_thread)
            stack = []
            while frame is not None and len(stack) < 32:
                stack.append({"file": location(frame.f_code.co_filename),
                              "function": frame.f_code.co_name, "line": frame.f_lineno})
                frame = frame.f_back
            samples.append({"wall_ms": round((time.monotonic() - started) * 1000),
                            "cpu_ms": round((time.process_time() - initial_cpu) * 1000),
                            "stack": stack})
            if len(samples) % 5 == 0:
                publish()

    publish()
    sampler = threading.Thread(target=sample, name="startup-diagnostic", daemon=True)
    sampler.start()
    sys.path.insert(0, str(application))
    sys.argv = ["devflow", "--desktop", "--data-dir", str(data), "--owner-fd", "3", "--desktop-logical-tools-agent"]
    try:
        runpy.run_module("devflow", run_name="__main__")
    finally:
        stopped.set()
        sampler.join()
        publish(complete=True)


if __name__ == "__main__":
    main()
