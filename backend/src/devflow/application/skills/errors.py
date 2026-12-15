"""Application errors for Skill source management."""

from devflow.application.common.errors import StorageError


class SkillSourceConflict(StorageError):
    """A source registration changed or already exists at another version."""
