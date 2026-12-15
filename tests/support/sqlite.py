"""Per-test business databases with a process-local pristine schema image."""

from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from devflow.infrastructure.sqlite import SqliteDatabase


@cache
def _schema_image() -> bytes:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "template.sqlite3"
        SqliteDatabase(path).initialize()
        # initialize closes the last connection, checkpointing the WAL.
        if Path(f"{path}-wal").exists():
            raise RuntimeError("Test database still has an outstanding WAL")
        return path.read_bytes()


def fresh_database(path: Path) -> SqliteDatabase:
    """Use only for new databases. Upgrade and startup tests run real migrations."""
    image = _schema_image()
    with path.open("xb") as output:
        output.write(image)
    return SqliteDatabase(path)
