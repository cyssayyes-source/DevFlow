"""Internal read-only backup verification; no execution or restore authority."""

from .manifest import BackupManifest, BackupVerificationError, decode_manifest, encode_manifest
from .verify import VerifiedBackup, verify_backup

__all__ = ["BackupManifest", "BackupVerificationError", "VerifiedBackup", "decode_manifest",
           "encode_manifest", "verify_backup"]
