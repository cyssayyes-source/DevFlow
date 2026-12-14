"""Minimal persistence shapes consumed by Run application projections."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol


class RunRow(Protocol):
    def keys(self) -> Iterable[str]: ...

    def __getitem__(self, key: str) -> Any: ...
