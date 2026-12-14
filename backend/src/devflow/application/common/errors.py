"""Stable errors shared by API adapters and application read use cases."""

from devflow.runtime.ports.storage import StorageError


class QueryError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunCreationError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
