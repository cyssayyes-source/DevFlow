# Artifact agent coordination

Task read from a-agent-tasks.md: implement A1/K11 tool metadata, migration 0006,
tool_metadata.py and focused tests. Work is in progress; no commits.

Gap identified: existing ArtifactRecord and artifacts table require a real Run.
Tool definitions, schemas and availability evidence exist before Run creation.
They need application-owned catalog artifact registrations instead of fake Runs.

Planned minimal support: catalog_artifacts table keyed by artifact ID with an
explicit application owner ID, immutable metadata and storage reference. Metadata
checks compare the complete ArtifactRef and owner. Trusted validation outside the
business transaction calls C ToolRegistry.register and retains immutable validated
material; UoW operations recheck committed metadata and exact tool identity.

Existing LocalArtifactStore only publishes Run-owned records. To avoid duplicating
its byte publication/integrity implementation, root may authorize a small extension
to artifacts/store.py exposing an owner-neutral internal blob publication method
that returns ArtifactRef. A catalog wrapper could then use the existing file
integrity checks without inventing a Run. Until that is coordinated, metadata can
accept a trusted bounded artifact reader and explicit prepublished registrations.

Implementation files now exist: 0006_tool_metadata.sql, tool_metadata.py and
test_tool_metadata.py (13 tests). Initial 11 tests passed using a temporary copy
of the migration directory with this independent migration numbered 0005. Full
normal execution awaits the real message migration 0005 because initialization
correctly rejects non-contiguous versions. No production filenames were changed.
The metadata class exposes prepare_artifact/register_artifact,
prepare_registration/register, availability, set_availability and read_artifact.
Preparation proofs are immutable and bound to the trusted metadata instance.
No fake Run is created; catalog_artifacts carries owner_id and full immutable
ArtifactRef metadata; all definition dependencies are retained by FK rows.

Mypy on tool_metadata.py currently finds 2 pre-existing C import errors in
tools/validation.py (jsonschema stubs and dict-to-ArtifactRef mismatch), no errors
in the new file. Parent can configure check boundary or have C correct them.

All 13 tests now pass in the isolated migration sequence, including caught audit
failure rollback and rejection of uncommitted availability evidence. Ready for
parent review/integration. Still awaiting 0005 to run the normal test command;
the production catalog byte publication adapter remains a root integration item.
