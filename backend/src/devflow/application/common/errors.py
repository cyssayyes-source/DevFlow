"""Stable errors shared by API adapters and application use cases."""


class StorageError(RuntimeError):
    """Storage cannot provide the requested durable fact."""


class MigrationError(StorageError):
    """The database and migration history are incompatible."""


class IdempotencyConflict(StorageError):
    """A command key is already bound to a different request."""


class ArtifactError(RuntimeError):
    """Artifact storage cannot provide the requested evidence."""


class AdmissionDenied(ValueError):
    """A requested operation is not admissible under current run facts."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class QueryError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunCreationError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PrivateDirectoryError(RuntimeError):
    """A requested private directory could not be safely inspected or created."""


class WriteBarrierError(RuntimeError):
    """Expected writer exclusion during local storage maintenance."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
