"""Shared path validation and access policy for workspace operations."""

from __future__ import annotations

import re

from devflow.workspaces.models import WorkspaceError



_RESERVED = re.compile(
    r"^(CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)",
    re.IGNORECASE,
)
_FORBIDDEN_PARTS = frozenset({".git", ".ssh", ".aws", ".azure", ".kube", ".codex", ".devflow"})
_SECRET_NAMES = frozenset({
    "apikey.txt", "credentials", "credentials.json", "secrets.json", "id_rsa", "id_ed25519",
    ".npmrc", ".pypirc", ".netrc",
})


def validate_relative_path(path: str, *, directory: bool = False) -> tuple[str, ...]:
    """Validate a workspace-relative path using Windows-safe component rules."""

    if directory and path == ".":
        return ()
    if not isinstance(path, str) or not path or len(path) > 1024:
        raise WorkspaceError("PATH_INVALID", "Expected a bounded relative path.")
    parts = tuple(path.split("/"))
    if any(
        not part
        or part in {".", ".."}
        or part[-1:] in {".", " "}
        or _RESERVED.match(part)
        or any(ord(character) < 32 or character in '<>:\\|?*' for character in part)
        for part in parts
    ):
        raise WorkspaceError("PATH_INVALID", "Path contains traversal, a device name or an alias.")
    return parts


def is_permitted_workspace_path(path: str) -> bool:
    """Reject workspace paths that can expose credentials or private metadata."""

    parts = validate_relative_path(path, directory=True)
    for part in parts:
        name = part.casefold()
        if (
            name in _FORBIDDEN_PARTS
            or name in _SECRET_NAMES
            or name == ".env"
            or name.startswith(".env.")
            or name.endswith((".pem", ".p12", ".pfx", ".key", ".keystore"))
        ):
            return False
    return True

def decode_text(content: bytes) -> tuple[str, str]:
    """Decode bounded Unicode workspace text and reject binary content."""
    if content.startswith(b"\xef\xbb\xbf"):
        encoding, payload = "utf-8-sig", content
    elif content.startswith(b"\xff\xfe"):
        encoding, payload = "utf-16-le", content[2:]
    elif content.startswith(b"\xfe\xff"):
        encoding, payload = "utf-16-be", content[2:]
    else:
        encoding, payload = "utf-8", content
    try:
        text = payload.decode(encoding, errors="strict")
    except UnicodeError as exc:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "File is not supported Unicode text.") from exc
    if "\x00" in text:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Binary text is unsupported.")
    return text, encoding