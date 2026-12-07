# MCP component and dependency handoff

Date: 2026-12-07. Component only, not an enabled transport or external tool.

## Verified SDK and bounded adapter

`integrations/mcp/client.py` consumes official `mcp==2.3.0`. PyPI metadata:
wheel SHA-256 `dd0c44c089d16453e8ae31a3877a0054d7a2314caaa81f5e0541b9b1734b2377`;
source SHA-256 `8b147a50441cf059dc88c684e0aeed3687f0aa0f39c6cde7b90330effd2b34d8`.
Only a separate development environment was installed at
`C:/Users/24586/.codex/tmp/devflow-t-mcp`; shared pyproject/lock files are untouched.
A must audit/publish direct optional dependency and transitive lock before shipping.

`open_mcp_session(read_stream, write_stream, McpProfile)` consumes externally
supplied bounded, trusted streams. It does not open a URL, launch a program,
resolve credentials, import repository code or register/enable candidates.
The tested handshake is exactly 2025-11-25. Default official callbacks advertise
no sampling, elicitation or roots. No automatic resource reads, model requests,
interactive input or returned-link/media downloads are added.

`adapter.discover()` completes every bounded tools/list page before returning
immutable `McpCandidate` snapshots. Defaults: 10 seconds total, 128 tools,
16 pages, 1 MiB listing, 64 KiB per definition. Duplicate names/cursors,
oversized results, task execution and schemas outside SchemaCatalog's bounded
offline subset fail. Server hints remain untrusted. Names are mapped to a
two-part hashed server/name namespace accepted by the frozen harness.

Candidates remain disabled. A publishes exact ToolRef/schema/effect/permission
artifacts through its trusted transaction, retaining original remote candidate
digest/provenance and defaulting to non_replayable effects. A/B review local
output projection/schema and model exposure. New versions do not replace old
definitions or the current Run's catalog/exposure.

`adapter.handler(candidate, tool, registry, publisher, reader=artifact_reader)`
verifies exact origin, registered input schema and non_replayable policy. The
immutable definition's description_ref must contain a bounded JSON object with
`mcp_candidate_digest` equal to the full original candidate digest. This binds
remote description, annotations, schemas and all supported definition material;
a new candidate cannot borrow an old ToolRef even if its input is unchanged.
The trusted publisher saves
same-Run restricted raw response/evidence and bounded projected data, then
returns AdapterResult. `executor.register_mcp_handler(tool, origin, handler)`
binds that exact ToolRef, so versions on the same origin do not borrow handlers.
Dispatch goes through the original fixed catalog/arguments/reservation checks.

Each call re-discovers on the same owned SDK session and compares the complete
original candidate before tools/call. Server change still cannot provide an
atomic remote definition guarantee; unavailable server-side execution identity
is stated explicitly. SDK validates advertised structured output, while Executor
validates the registered local output and original call/ToolRef. isError maps to
failed, and dispatch interruption/unsupported response maps to original unknown
evidence with no retry. Only bounded text/structured content is supported.

## Missing transport and runtime acceptance

There is deliberately no stdio/HTTP profile implementation. A/C must authorize
and supervise an explicit stdio process or validate the exact HTTP endpoint,
redirect/proxy/DNS/address restrictions, credentials and response/frame limits
before supplying streams. Limits here run after SDK decoding; they do not prove
bounded hostile wire parsing. A production transport needs pre-decode frame/body
bounds and retained transport lifecycle, with real fault tests. Reconnect creates
a new owned session and revalidates the exact trusted profile and definitions.

A still owns management CAS/audit, current availability at begin_tool, pending
call/claim recovery, registration and runtime composition. Unknown remote side
effects cannot be declared stopped by HTTP abort/SDK cancellation. No automatic
retry or JSON-RPC-ID-based execution proof is available. Production MCP remains
unavailable until these capabilities and actual authorized test-server/Gateway
acceptance exist. No arbitrary server was launched or contacted.

## Verification

```powershell
C:/Users/24586/.codex/tmp/devflow-t-mcp/Scripts/python.exe -m unittest discover -s tests/tools/mcp_sdk -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --python-executable C:/Users/24586/.codex/tmp/devflow-t-mcp/Scripts/python.exe backend/src/devflow/integrations/mcp/client.py
```

Official ClientSession and official Server used actual in-memory protocol
streams, not mocked SDK methods. Final nine cases passed in 2.500 seconds without
skips: exact reservation/replay, changed definition, failed remote tool,
cancelled dispatched call/unknown, duplicate name, remote schema reference,
cursor cycle, server/profile mismatch and closed session. These are protocol
component checks, not HTTP/stdio/network-boundary or production Gateway evidence.
Independent review reproduced a new-candidate/old-ToolRef rebinding bug with one
real SDK call. Full candidate provenance is now mandatory; explicit changed
description/output-schema counterexamples passed without any remote call.
Strict normal-import checking passed. Initial tests selected a modern version
not negotiated by initialize, used an invalid local ToolId and omitted the
required successful error_code=null field; fixtures were corrected. The original
validation/gates were not relaxed.
