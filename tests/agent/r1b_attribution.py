"""Opt-in thread-isolated synchronous attribution and overlapping async spans.

Exclusive times subtract only instrumented synchronous children on that thread.
Async wall spans include awaiting and must not be added together. No profiler
hooks or production behavior are changed; this is deliberately not acceptance.
"""

from collections import defaultdict
from contextlib import contextmanager, ExitStack
from functools import wraps
import inspect
import sys
import threading
from time import perf_counter, thread_time
from unittest.mock import patch


MODULES = (
    "devflow.runtime.agent_sources", "devflow.runtime.sources_v2", "devflow.runtime.sources",
    "devflow.runtime.replay_sources", "devflow.runtime.agent_ledger",
    "devflow.runtime.owners", "devflow.runtime.model_dispatch", "devflow.runtime.role_candidates",
    "devflow.runtime.agent_runtime", "devflow.runtime.finalization", "devflow.runtime.dispatch",
    "devflow.runtime.scheduler", "devflow.runtime.models",
    "devflow.runtime.activity", "devflow.runtime.supervision", "devflow.runtime.run_driver",
    "devflow.agent.graph_adapter", "devflow.agent.agent_documents",
    "devflow.infrastructure.sqlite.database", "devflow.infrastructure.checkpoints.sqlite",
    "devflow.infrastructure.artifacts.store", "contracts.validation", "devflow.tools.validation",
)


class Attribution:
    def __init__(self):
        self.local = threading.local()
        self.states = []
        self.async_spans = []
        self.slow_sync_spans = []
        self.started = perf_counter()

    def wrap(self, function):
        name = function.__module__ + "." + function.__qualname__
        if inspect.iscoroutinefunction(function):
            @wraps(function)
            async def awaited(*args, **kwargs):
                started = perf_counter()
                try:
                    return await function(*args, **kwargs)
                finally:
                    self.async_spans.append({"name": name, "start": started - self.started,
                        "end": perf_counter() - self.started})
            return awaited

        @wraps(function)
        def measured(*args, **kwargs):
            if not hasattr(self.local, "stack"):
                self.local.stack = []
                self.local.rows = defaultdict(lambda: [0, 0., 0., 0., 0.])
                self.states.append((threading.get_ident(), self.local.rows))
            stack = self.local.stack
            parent = stack[-1][0] if stack else "<sync-root>"
            frame = [name, 0., 0.]
            stack.append(frame)
            started, cpu = perf_counter(), thread_time()
            try:
                return function(*args, **kwargs)
            finally:
                elapsed, used = perf_counter() - started, thread_time() - cpu
                stack.pop()
                row = self.local.rows[(name, parent)]
                row[0] += 1
                row[1] += elapsed
                row[2] += elapsed - frame[1]
                row[3] += used
                row[4] += used - frame[2]
                if stack:
                    stack[-1][1] += elapsed
                    stack[-1][2] += used
                elif elapsed >= .05:
                    self.slow_sync_spans.append({"name": name, "thread": threading.get_ident(),
                        "start": started - self.started, "end": started + elapsed - self.started})
        return measured

    @contextmanager
    def instrument(self):
        replacements, methods = {}, []
        for module_name in MODULES:
            module = sys.modules.get(module_name)
            if module is None:
                continue
            for value in vars(module).copy().values():
                if getattr(value, "__module__", None) != module_name:
                    continue
                if inspect.isfunction(value):
                    if not inspect.isgeneratorfunction(value) and not value.__name__.startswith("_"):
                        replacements.setdefault(value, self.wrap(value))
                elif inspect.isclass(value):
                    for attr, method in vars(value).copy().items():
                        kind = type(method)
                        fn = method.__func__ if kind in (staticmethod, classmethod) else method
                        if inspect.isfunction(fn) and not inspect.isgeneratorfunction(fn):
                            wrapped = self.wrap(fn)
                            methods.append((value, attr, kind(wrapped) if kind in (staticmethod, classmethod) else wrapped))
        with ExitStack() as stack:
            # Patch imported aliases as well as definitions without double wrapping.
            for module_name, module in list(sys.modules.items()):
                if module is None or not module_name.startswith(("devflow.", "contracts.", "tests.")):
                    continue
                for attr, value in vars(module).copy().items():
                    if inspect.isfunction(value) and value in replacements:
                        stack.enter_context(patch.object(module, attr, replacements[value]))
            for owner, attr, wrapped in methods:
                stack.enter_context(patch.object(owner, attr, wrapped))
            yield

    def report(self):
        rows = []
        for thread_id, data in self.states:
            for (name, parent), (count, wall, own_wall, cpu, own_cpu) in data.items():
                rows.append({"thread": thread_id, "name": name, "parent": parent, "calls": count,
                    "wall": wall, "exclusive_wall": own_wall, "cpu": cpu, "exclusive_cpu": own_cpu})
        return {"sync": sorted(rows, key=lambda row: row["exclusive_wall"], reverse=True),
                "async": self.async_spans, "slow_sync": self.slow_sync_spans,
                "note": "Exclusive relative to instrumented sync children; wall across threads overlaps; async spans overlap."}
