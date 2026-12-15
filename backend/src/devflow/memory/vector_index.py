"""Optional offline experiment. Only a complete SQLite generation can be searched."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
from importlib import import_module
import json
import logging
import math
import os
from pathlib import Path
import stat
import struct
from time import monotonic
from typing import TYPE_CHECKING

from devflow.infrastructure.sqlite import request_digest
from devflow.application.memory.policy import require_workspace_scope
from devflow.memory.context_source import MemoryCandidateContext, WorkspaceExperienceSource
from devflow.memory.layers import LongTermMemoryReference
from devflow.memory.models import MemoryAccess, MemoryScope
from devflow.application.memory.policy import MemoryConflict, utc_now as _utc_now

if TYPE_CHECKING:
    from devflow.tools.local_embeddings import LocalEmbeddings


class LanceMemoryIndex:
    """One local, workspace-specific table. The generation binds every eligible revision."""

    def __init__(self, root: Path, workspace_id: str, model: LocalEmbeddings, *,
                 max_cosine_distance: float = 0.5) -> None:
        if not 0 <= max_cosine_distance <= 2:
            raise ValueError("Invalid cosine distance threshold")
        if not root.is_absolute() or ".." in root.parts or (os.name == "nt" and len(root.drive) != 2):
            raise ValueError("Memory index requires an absolute local root")
        self.max_cosine_distance = max_cosine_distance
        self.directory = root / "memory-v1" / request_digest(workspace_id)
        self.model = model
        self.workspace_id = workspace_id
        self.dimensions = int(model.manifest["dimensions"])

    def _checked_directory(self, *, create: bool) -> str:
        for path in (*reversed(self.directory.parents), self.directory):
            if create and path in (self.directory.parent, self.directory):
                path.mkdir(exist_ok=True)
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Memory index directories cannot contain links")
        return str(self.directory)

    def generation(self, items: tuple[MemoryCandidateContext, ...]) -> str:
        return request_digest([self.workspace_id, self.model.profile_sha256,
                               [asdict(item.source_version()) for item in items]])

    async def embed(self, texts: tuple[str, ...]) -> list[list[float]]:
        from devflow.tools.executor import ExecutionControl
        vectors = await self.model.embed(texts, ExecutionControl(monotonic() + 60, lambda: False))
        return [list(struct.unpack(f"<{self.dimensions}f", vector)) for vector in vectors]

    def publish(self, items: tuple[MemoryCandidateContext, ...], vectors: list[list[float]]) -> None:
        arrow = import_module("pyarrow")
        schema = arrow.schema([
            ("memory_id", arrow.string()), ("revision", arrow.int64()), ("validity_version", arrow.int64()),
            ("generation", arrow.string()), ("vector", arrow.list_(arrow.float32(), self.dimensions)),
        ])
        generation = self.generation(items)
        rows = [dict(memory_id=item.memory_id, revision=item.revision, validity_version=item.validity_version,
                     generation=generation, vector=vector) for item, vector in zip(items, vectors, strict=True)]
        connection = import_module("lancedb").connect(self._checked_directory(create=True))
        try:
            connection.create_table("experiences", rows or None, schema=schema, mode="overwrite")
        finally:
            connection.close()

    def rank(self, items: tuple[MemoryCandidateContext, ...], vectors: list[list[float]]) -> list[str | None]:
        generation = self.generation(items)
        allowed = {(item.memory_id, item.revision, item.validity_version) for item in items}
        connection = import_module("lancedb").connect(self._checked_directory(create=False))
        try:
            table = connection.open_table("experiences")
            table.checkout(table.version)
            keys = ["memory_id", "revision", "validity_version"]
            condition = f"generation = '{generation}'"
            rows = table.search().where(condition).select(keys).limit(len(items) + 1).to_list()
            if len(rows) != len(items) or {tuple(row[k] for k in keys) for row in rows} != allowed:
                raise ValueError("Memory generation is stale")
            hits: list[str | None] = []
            for vector in vectors:
                hit, = (table.search(vector, vector_column_name="vector", query_type="vector")
                        .metric("cosine").where(condition, prefilter=True)
                        .select([*keys, "_distance"]).limit(1).to_list())
                distance = hit["_distance"]
                if not math.isfinite(distance) or tuple(hit[k] for k in keys) not in allowed:
                    raise ValueError("Invalid memory neighbor")
                hits.append(hit["memory_id"] if distance <= self.max_cosine_distance else None)
            return hits
        finally:
            connection.close()


class VectorRecallExperiment:
    """Bounded batch evaluation with an explicit rebuild and lexical fallback."""

    def __init__(self, source: WorkspaceExperienceSource, index: LanceMemoryIndex, *,
                 access: MemoryAccess, enabled: bool = False, clock: Callable[[], datetime] = _utc_now) -> None:
        self.scope = MemoryScope("workspace", index.workspace_id)
        require_workspace_scope(access, self.scope)
        self.source, self.index = source, index
        self.enabled = enabled is True
        self.clock = clock
        self.needs_rebuild = True

    def _items(self) -> tuple[MemoryCandidateContext, ...]:
        return self.source.index_candidates(self.scope, now=self.clock(), limit=128)

    async def rebuild(self) -> int:
        if not self.enabled:
            return 0
        self.needs_rebuild = True
        items = await asyncio.to_thread(self._items)
        texts = tuple(f"{item.title}\n{item.content}" for item in items)
        vectors = await self.index.embed(texts) if texts else []
        if items != await asyncio.to_thread(self._items):
            raise MemoryConflict("Memory generation changed during embedding")
        await asyncio.to_thread(self.index.publish, items, vectors)
        self.needs_rebuild = False
        return len(items)

    def _validate(self, items: tuple[MemoryCandidateContext, ...],
                  hits: list[str | None]) -> list[LongTermMemoryReference | None]:
        expected = {item.memory_id: item for item in items}
        result: list[LongTermMemoryReference | None] = []
        with self.source.database.snapshot() as reader:
            for hit in hits:
                item = expected.get(hit) if hit else None
                if item is None or len(json.dumps(asdict(item), ensure_ascii=False).encode()) > 4096:
                    result.append(None)
                    continue
                key = item.reference_version().source_id
                current = self.source.current(reader, self.scope.id, (key,), now=self.clock()).get(key)
                result.append(replace(item.as_reference(), selection_reason="vector") if current == item else None)
        return result

    async def search(self, queries: tuple[str, ...], *,
                     lexical_first: bool = False) -> list[LongTermMemoryReference | None]:
        if not 1 <= len(queries) <= 64 or any(not q.strip() or len(q) > 512 for q in queries):
            raise ValueError("Invalid memory query batch")
        if not self.enabled:
            return [None] * len(queries)
        if not lexical_first:
            return await self._vector_or_fallback(queries)
        results = await asyncio.to_thread(self._fallback, queries)
        missing = [i for i, result in enumerate(results) if result is None]
        if missing and not self.needs_rebuild:
            hits = await self._vector_or_fallback(tuple(queries[i] for i in missing))
            # A slow embedding worker may outlive a revision or its file binding.
            matched = [i for i, result in enumerate(results) if result is not None]
            if matched:
                current = await asyncio.to_thread(self._fallback, tuple(queries[i] for i in matched))
                for i, item in zip(matched, current, strict=True):
                    if item != results[i]:
                        results[i] = None
            for i, hit in zip(missing, hits, strict=True):
                results[i] = hit
        return results

    async def _vector_or_fallback(self, queries: tuple[str, ...]) -> list[LongTermMemoryReference | None]:
        if not self.needs_rebuild:
            try:
                items = await asyncio.to_thread(self._items)
                if not items:
                    return [None] * len(queries)
                vectors = await self.index.embed(queries)
                hits = await asyncio.to_thread(self.index.rank, items, vectors)
            except Exception:
                # Native backend failures must never change SQLite or leak query text.
                self.needs_rebuild = True
            else:
                return await asyncio.to_thread(self._validate, items, hits)
        return await asyncio.to_thread(self._fallback, queries)

    def _fallback(self, queries: tuple[str, ...]) -> list[LongTermMemoryReference | None]:
        return [items[0].as_reference() if (items := self.source.select(
            self.scope.id, query, limit=1, now=self.clock())) else None for query in queries]


class WorkspaceIndexUpdates:
    """Own a single rebuild at a time. Drain after stopping write admission."""

    def __init__(self, experiment: VectorRecallExperiment) -> None:
        self._loop = asyncio.get_running_loop()
        self._experiment = experiment
        self._worker: asyncio.Task[None] | None = None
        self._dirty = False
        self._closed = False

    def committed(self, scope: MemoryScope) -> None:
        """Callable from SQLite writer threads. Never enqueue memory content."""
        if not self._closed and self._experiment.enabled and scope == self._experiment.scope:
            self._loop.call_soon_threadsafe(self._schedule)

    def _schedule(self) -> None:
        if self._closed:
            return
        self._experiment.needs_rebuild = True
        self._dirty = True
        if self._worker is None or self._worker.done():
            self._worker = self._loop.create_task(self._refresh())

    async def _refresh(self) -> None:
        while self._dirty:
            self._dirty = False
            try:
                await self._experiment.rebuild()
            except Exception:
                self._experiment.needs_rebuild = True
                logging.getLogger(__name__).warning("Workspace memory index requires rebuild")

    async def close(self) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("Close memory index updates on their owning event loop")
        # Process callbacks already submitted by completed writer threads.
        await asyncio.sleep(0)
        self._closed = True
        if self._worker is not None:
            await asyncio.shield(self._worker)
