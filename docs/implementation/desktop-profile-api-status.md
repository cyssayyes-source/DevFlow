# A63 Desktop Profile API And Explicit Startup

## Delivered Scope

A66 subsequently publishes the controlled graph for new registrations as
`desktop-readonly-v2`; the original v1 records continue exact legacy selection.
See [the versioned publication](desktop-controlled-profile-status.md). The A63
evidence below retains its original baseline and is not a v2 acceptance claim.

The `desktop-profiles.v1` domain is released in contract baseline 2.6.0.
`DesktopProfilesApi` adapts the stable A62 `DesktopProfileRegistry`; it does not
accept a FrozenRunProfile, tool capability, graph selection or secret. The old
HTTP/event/desktop/generation contracts and old baselines are unchanged.

`run_desktop(..., readonly_agent=True)` selects the packaged read-only policy.
The ordinary child entry point exposes it only with the explicit additive flag:

```text
python -m devflow --desktop --data-dir <absolute-owned-directory> --owner-fd 3 --desktop-readonly-agent
```

Main must still supply the original private v2 startup frame and fd3 liveness
pipe. Missing fd3 rejects before boot/database creation. Default startup remains
metadata-only. This flag cannot be combined with arbitrary Python execution
options and does not import renderer settings or inherit Provider secrets.
The unchanged dependency lock requires the existing `agent` extra.

## API And Observations

All seven paths are authenticated POSTs with strict JSON under
`/desktop-profiles/v1/`. Query aliases and Last-Event-ID are rejected. Every body
uses the current DesktopSession instance ID from the original handshake, not
the separately persisted BackendOwner ID. All success responses use HTTP 200.

| Operation | Request | Response |
| --- | --- | --- |
| register / resolve-register | RegisterRequest: instance, original key, proposal | MutationResult |
| revoke / resolve-revoke | RevokeRequest: instance, original key, config ID, expected version | MutationResult |
| get | GetRequest: instance, config ID, version or null | RecordResult |
| list | ListRequest: instance, after ID or empty string, limit | ProfilePage |
| history | HistoryRequest: instance, config ID, after version, limit | ProfileHistory |

MutationResult contains the exact historical receipt and a separately observed
record for that receipt's version. Registration proposals are canonicalized by
the original ProviderBinding. Equivalent endpoints resolve the same operation;
changed original bodies conflict. Receipt action/key/config/version/profile hash
and completion time remain original. Null receipt/record means none was observed,
not that a worker cannot still commit. GET's null version selects the current
head; an explicit version reads that original record. Revoked heads stay listed.

Requests are at most 16 KiB; responses at most 256 KiB. List/history accept
1..50 records, ordered by config ID / ascending version. Byte pagination may
return fewer than limit while retaining a nonnull last-returned-item cursor.
Only null ends traversal; a full exact-limit page may require one empty query.
Each page is an independent observation, not one database snapshot spanning
calls. History positions stay bound to the requested config ID.

ProfileRecord projects the original persisted profile, including original
bounded policy, adapter and capability values. Its SHA256 covers the complete
stored profile, not this summary. A62/A63's original registered policy was
desktop-readonly-v1, version1, output4096, timeout60, tool-call limit4,
LangChain adapter and workspace_read. A request's output budget must be at least
4096. A66 keeps those limits and supports both exact versioned presets.
Older valid profiles remain readable; snapshot/prepare still reject a
profile that differs from its exact supported preset. No response value is a
permission grant, and no historical record is silently upgraded.

`selection_mode=registered_only` describes an explicitly composed registry API.
`current_on_prepare` requires the original intents/owner/database/lease/health
and the exact registry snapshot loader. It means fresh prepare consults that
loader; a current record can still be refused by health, catalog, source or
version checks. Old prepared confirmations keep their original frozen profile.

Domain errors contain only `{error_code}`. Request/shape errors are422;
instance/version/in-use/revoked/preset/key conflicts are409; capacity is429;
source storage and unavailable services are503. Before a request is decoded,
ordinary desktop framing/authentication errors keep the existing envelope
`{protocol_version:1,error_code}`. HTTP auth/framing/16 KiB limits are unchanged.

## Startup And Ownership

`prepare_desktop_readonly` installs exact read@5 definitions and only enables
pristine disabled revision1 entries. The evidence artifact commits before the
single transaction enabling the three reads. A failed activation may leave an
unreferenced evidence artifact, but cannot partially commit the three updates.
Later disable/revoke decisions are never overwritten on restart. Startup creates
no model choice or Run. Registration creates the fixed profile, but no credential
or model request.

An empty original registry can compose the real BackendOwner, scheduler,
AgentExecutionOwner, intent service, credential store and shutdown bridge. The
new mode advertises both profiles and generation capabilities; fresh prepare
loads current records without restarting the original execution owner. Register
or revoke for a configuration used by a nonterminal Run remains transactionally
refused. Existing readonly definitions/profiles and default metadata mode stay
unchanged. This does not activate B79/B85 candidate graph versions or A2 catalogs.

Dynamic API calls are retained by the original owner control task. Their actual
thread worker remains held through repeated caller cancellation. Lifecycle
capture and shutdown observe it; a committed mutation survives a lost reply.
Source faults take precedence over cancellation and propagate through shared
health. Registration-only HTTP still retains its worker until real completion.

## Verification And Fixes

All commands use `.venv/Scripts/python.exe` from the repository root. New tests
are discovered by existing API/runtime/integration and contract CI entries.
The local evidence is Windows; no claim of a remote CI run is made.

- Initial14 contract tests passed; final codec plus historical HTTP and exact
  tail-pagination regression:16 tests,7.407s, no skip.
- Six original real SQLite/catalog/lifecycle/socket API tests:71.673s, no skip.
  They cover all routes, original key receipts, independent historical/current
  status, auth/shape/conflicts, source SQL failure, actual worker cancellation
  and server shutdown retaining the original lease.
- Three readonly policy tests:37.819s, no skip. First attempt failed because
  set_availability requires committed evidence; the two-phase artifact/atomic
  availability fix above passed, including later disable/revoke preservation.
- Three actual CLI tests:20.456s, no skip, using Node's inherited fd3 pipe,
  a real Python child and authenticated socket. Empty startup/register/prepare/
  revoke/restart preserves IDs, default startup refuses both capabilities,
  and missing owner rejects before boot. No confirm, Run, SDK or credential.
- Dynamic original bootstrap/SDK consumer:23.712s, no skip. Empty startup,
  registered profile, workspace/session, generation prepare/confirm with a fake
  secret, actual LangChain request through an offline transport; active config
  update/revoke both409. Repeated boot cancellation retains original delayed
  client close, claim and data lease. Release yields one cancelled/not_run
  result, one finished event, no claim and one request/close. The first53.675s
  attempt reached cleanup but its final test queried a nonexistent SQL
  validation_status column; final assertions use the real RunQueries snapshot.
- Existing server/architecture/desktop-resource selection:20 tests,16.424s.
  Six production modules passed normal-import nonincremental strict mypy.
- Final contract check against A62:29 schemas,8 immutable baselines and171 tests
  passed5.358s. The new domain adds14 tests and one schema, with no old edits.

C reproduced a valid long-endpoint page exceeding256 KiB. Whole-record byte
pagination fixed it; real HTTP/SQLite 51 heads +50 versions passed21.426s with
no missing/duplicate rows, source writes or health changes. The first bulk seed
had a test-only ten-placeholder/nine-column mismatch, then was corrected.
C's second probe found49 items fit at262143 bytes with cursor49 but grew to
262145 with null. Final cursor is now chosen before counting; the permanent
regression splits48+1 with cursor48 then null (0.257s; C independent0.243s).

Independent review reproduced valid older timeout59 as a false shared storage
fault (3.507s current drift,3.892s historical version beside a valid current
head). Response constants now use original bounded values; current register
and activation remain fixed. Permanent HTTP get/list/history verifies original
59/hash, healthy unchanged storage and current-preset refusal; it also replaces
the head with current version2 and reads version1 as historical; final targeted
test passed9.907s. Other reviewed ownership/CLI/pagination paths had no
remaining concrete finding. CLI fixture CRLF, loopback audit self-pipe,503 and
availability-column assumptions were corrected without changing production gates.

## C Handoff And Remaining Work

C should select the fixed flag through main's trusted startup enum and require
the exact two capabilities on the original child handshake. No arbitrary argv
or fallback to metadata after a failed generation handshake. Existing20-second
startup policy is unchanged. Reuse C74 generation codec/broker and the original
main/child/connection lifecycle.

Main must hold an explicit OpenAI/DeepSeek choice and exact canonical returned
ProviderBinding/version/model/profile mapping to a safe credential environment
name. Probe results, branding/hostname inference, renderer localStorage or the
in-progress vault are not that authority. Configuration replacement/revocation
closes the prior native broker while preserving already attempted secretless
intent resolution. Every Run still requires the native model/workspace/seven
budget confirmation; no automatic secret read or retry. Consumed revoke takes
the current getRun version, not the historical creation receipt version.

Reusable fixtures: `tests/api/test_desktop_profiles.py`,
`tests/integration/test_readonly_desktop_bootstrap.py`, and
`tests/integration/test_dynamic_desktop_generation.py`. This round does not
implement main wiring, actual native Windows dialog readability, installed
active shutdown, public general run.control, machine validation applicability,
executed-owner recovery, restore/upgrade, A2 tool publication or L event wiring.
No paid calls, real credentials, dependencies or shared distribution changes.
Migration0035 is reserved separately for A2; A63 uses existing0034 unchanged.

Representative final commands:

```text
.venv/Scripts/python.exe -m unittest contracts.tests.test_desktop_profiles tests.api.test_desktop_profiles.DesktopProfilesHttpTests.test_valid_original_preset_remains_readable_without_new_preset_activation tests.api.test_desktop_profiles.ProfilePageBoundaryTests -v
.venv/Scripts/python.exe -m unittest tests.integration.test_readonly_desktop_bootstrap -v
.venv/Scripts/python.exe -m unittest tests.integration.test_dynamic_desktop_generation -v
.venv/Scripts/python.exe -m unittest tests.runtime.test_desktop_readonly -v
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/api/profiles.py backend/src/devflow/api/server.py backend/src/devflow/runtime/desktop_execution.py backend/src/devflow/runtime/desktop_readonly.py backend/src/devflow/bootstrap.py backend/src/devflow/__main__.py
.venv/Scripts/python.exe -m contracts.check --base-ref ed1c0e5
```
