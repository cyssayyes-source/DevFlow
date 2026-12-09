# Tool metadata subagent status

2026-12-06: recovered the assignment from a-agent-tasks.md and reviewed the three
existing files. They correctly consume C's formal tools-v2 validator through
ToolRegistry, keep definition/availability separate, and use a catalog owner
instead of fabricated Runs. Catalog bytes are read through an injected trusted
reader; the existing shared ArtifactStore only accepts Run ownership, so bootstrap
will still need an application-owned catalog reader/writer using that same store
before this management capability is wired to production. This subtask does not
introduce a second filesystem store or fake Run identities.

Migration 0005 arrived during verification. The final tests use the actual full
0001-0006 chain, not a temporary renumbering or placeholder migration.

Initial strict mypy reaches two existing C tools/validation.py errors: missing
jsonschema stubs and dict(reference) incompatible with ArtifactRef. No error in
tool_metadata.py itself. Root should coordinate C/dependency changes; this agent
will not edit C-owned paths or shared dependency configuration.

## Final result

Completed and ready for root integration; no commit made and no B/C file edited.
Files: backend/migrations/0006_tool_metadata.sql,
backend/src/devflow/infrastructure/sqlite/tool_metadata.py,
tests/storage/test_tool_metadata.py.

- Default-disabled immutable definitions use C ToolRegistry's real validation.
- Definition artifact metadata and evidence require exact committed owner/hash/
  classification/size, rechecked against the current caller UoW too.
- CAS updates increment revision and append audit atomically; revoke is terminal.
- Same version/digest returns the original ToolRef and never re-enables.
- Foreign catalog owners, foreign DB transactions, partial registrations, corrupt
  bytes, changed refs, and replaced metadata inside the caller UoW are rejected.
- C consumes only metadata.read_artifact and metadata.availability callbacks.
- Added protections for mutable caller evidence and explicit valid read bounds.
- Real SQLite restart, competing CAS, audit failure, committed-only visibility,
  rollback/poisoning, and historical reference tests are included.

Verification: .venv Python 3.12 and .venv-contracts Python 3.13 each pass all
17 test_tool_metadata tests, zero skips. Isolated strict mypy with
--follow-imports=silent passes tool_metadata.py. Full default mypy currently
follows into C's tools/validation.py and reports the two pre-existing C errors
above; root must coordinate those independently before claiming full mypy pass.

Remaining integration: application-owned catalog artifact publication using the
shared ArtifactStore needs A-owned support; the injected reader used here is a
trusted bounded capability and tests use real filesystem bytes. Enabled status
does not itself establish handler/recovery capability validity; the trusted
management use case must provide the already verified evidence. Gateway start
reservation must read availability inside its own UoW, not use the separate
committed read callback as an authorization decision. Fixed Run catalogs, HTTP
management authentication, and Hook/reservation integration remain root tasks.
