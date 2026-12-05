"""Bounded real-PID diagnostic; PID reuse is OS-controlled, not a unit-test gate."""

from dataclasses import asdict
import json
import time

from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from tests.execution.test_backend_process import WindowsBackendProcessTests


def main() -> None:
    seen = {}
    absence = None
    reuse = None
    started = time.monotonic()
    count = 0
    while count < 512 and time.monotonic() - started < 45:
        fixture = WindowsBackendProcessTests()
        try:
            child, identity = fixture.worker()
            count += 1
            previous = seen.get(identity.pid)
            if previous is not None and previous.creation_time_100ns != identity.creation_time_100ns:
                with WindowsBackendProcessProbe() as probe:
                    old = probe.inspect(previous)
                    current = probe.inspect(identity)
                assert (old.state, old.reason) == ("exited", "pid_reused")
                assert current.state == "alive" and child.poll() is None
                reuse = {"old_identity": asdict(previous), "new_identity": asdict(identity),
                         "old_observation": asdict(old), "new_observation": asdict(current)}
            seen[identity.pid] = identity
        finally:
            if not fixture.doCleanups():
                raise RuntimeError("Owned experimental process cleanup failed")
        if absence is None:
            # Each probe closes before the next sample so observation does not
            # itself keep the old process object available to OpenProcess.
            for candidate in list(seen.values())[:32]:
                with WindowsBackendProcessProbe() as probe:
                    observation = probe.inspect(candidate)
                if observation.reason == "pid_not_found":
                    assert observation.state == "exited"
                    absence = asdict(observation)
                    break
        if absence is not None and reuse is not None:
            break
    print(json.dumps({"launched": count, "elapsed_seconds": round(time.monotonic() - started, 3),
                      "captured_root_absence": absence, "captured_root_pid_reuse": reuse,
                      "both_observed": absence is not None and reuse is not None}, sort_keys=True))


if __name__ == "__main__":
    main()
