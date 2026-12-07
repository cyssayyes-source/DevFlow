# Text write tools v1 proposal

Date: 2026-12-07. Component implemented; named tools are not installed, enabled,
or wired into the production Gateway. Existing apply_patch v1 stays unchanged.

## Component API

`devflow.tools.text_write.TextWritePreflight(workspace, access_guard, checkpoint,
max_file_bytes=8388608, max_total_image_bytes=16777216)` exposes
`write_file(arguments) -> PreparedPatch` and `edit_file(arguments) -> PreparedPatch`.
Both return exactly one existing `PreparedFilePatch` with the original
`FileObservation`, fixed `after` bytes and `FileWritePlan`. Operation is `create`
or `modify`, so the current per-file journal and Windows write guard can consume
it directly. Preflight never writes, persists artifacts, approves or reserves.

`text_write_schema(operation, version=1)` returns a detached bounded Draft
2020-12 input schema supported by the existing SchemaCatalog subset. The local
validator additionally enforces hash syntax, cross-field mode/policy bindings,
and strict integer match counts. This is an independent contract proposal for
publication by A, not a change to contracts/ or a name alias for apply_patch.

## Arguments and bytes

| Operation | Required arguments | Optional arguments |
| --- | --- | --- |
| write_file | path, mode=create/replace, content, before={exists,sha256}, encoding, newline | None |
| edit_file | path, old_text, new_text, expected_sha256 | expected_matches (default 1, maximum 1000) |

Creation requires `before={"exists":false,"sha256":null}`, explicit encoding
`utf-8`, `utf-8-sig`, `utf-16-le` or `utf-16-be`, and newline `lf` or `crlf`.
Replacement requires an existing file's exact lowercase original byte SHA-256,
`encoding="preserve"` and `newline="preserve"`. Absent and empty files are distinct.

Content and fragments are exact decoded text. No trimming, fuzzy matching,
newline normalization, implicit append or replace-all occurs. Existing BOM,
encoding and homogeneous LF/CRLF convention are retained. A file without line
endings uses LF if the operation introduces lines. Mixed or bare-CR line endings,
binary text, unsupported encoding and lossy encoding are rejected before writes.
Multiline fragments must contain the actual original line endings. Overlapping
targets, zero matches, too many/few matches and no-op edits fail explicitly.

Arguments are limited to 1 MiB canonical JSON, text fields to 262144 characters,
and paths to 1024 characters. Image limits are configurable only by trusted
composition, are independently bounded, and include both complete images.
Expansion size is checked before constructing an edit's potentially large result.
Every read requires the invocation's actual read scope, including before-image
access. Sensitive evidence permission remains a separate runtime requirement.

Valid examples:

```json
{"path":"new.txt","mode":"create","content":"hello\n","before":{"exists":false,"sha256":null},"encoding":"utf-8","newline":"lf"}
```

```json
{"path":"file.txt","old_text":"old","new_text":"new","expected_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","expected_matches":1}
```

Invalid examples include a create request with an existing-file hash, replacement
without its hash, replacement selecting a new encoding, extra `permission` or
`approved` fields, an empty old_text, and a fractional/boolean/unbounded match count.

## Exact A consumption

`runtime/patches.py:PatchJournal.prepare` currently validates apply_patch v1,
fixes operation=`apply_patch`, invokes `PatchPreflight.prepare`, and builds a
manifest from `prepared.files`. Preserve the existing runtime workflow and
factor only its preflight selection behind an exact trusted tool binding:

```python
prepared = TextWritePreflight(
    workspace, per_invocation_read_guard, scheduler._ready,
    max_file_bytes=min(8388608, definition["limits"]["max_artifact_bytes"]),
).write_file(arguments)  # or edit_file for that exact registered binding
```

The existing manifest publication loop can consume the returned images/plans
without conversion to an ad hoc diff. Keep the original named operation and
arguments digest in request, idempotency, approval and manifest bindings. Retain
the verified edit match count from the original arguments (default explicitly
resolved to one in the versioned preflight profile). Store the named preflight
profile/version in manifest provenance when A publishes its new definition.

`PatchJournal._review`, `retire_patch_plan`, its write handler bindings, and
ToolGateway's current operation admission must accept only the newly published
exact ToolRefs; do not make string aliases to the old apply_patch ToolRef.
`runtime/native_patch_catalog.py` needs independent initially disabled write/edit
definitions using these input schemas and the existing change-set result shape.
Their effect, verifier, evidence permissions, bounded output, policy and recovery
class remain verifiable_write. A owns publication and all these runtime edits.

Keep unchanged: persisted full before/after images, same-Run artifact ownership,
approval digest, journal-before-write, current claim/epoch/health checks, original
unknown evidence, and post-write verification. No write occurs in validation,
no automatic retry follows a precondition conflict, and no rollback is added.

## Evidence

On actual Windows, root Python 3.12.14:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.tools.test_text_write tests.tools.test_patch -v
.\.venv\Scripts\python.exe -m mypy --strict --follow-imports=normal backend/src/devflow/tools/text_write.py
```

33 tests passed in 1.494s without skips (19 new text-write tests and 14 original
patch tests); strict mypy passed. Coverage includes real guarded create, no
preflight mutation, supported BOM/encodings, CRLF, original dirty content, exact
multi-match/overlap refusal, denied and cancelled reads, malformed observations,
path aliases/devices, argument snapshot mutation and preflight/write races.
The first 19-test attempt had one incorrect expected error code for mixed
newline output; the assertion now requires the existing ENCODING_UNSUPPORTED
classification. No production validation was weakened. Scoped whitespace check
passed. These tests prove component behavior and the real Windows adapter's
conflict refusal, not production journal/Gateway/graph delivery or G3.
