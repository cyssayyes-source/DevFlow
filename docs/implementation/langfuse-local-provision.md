# Existing DevFlow Project And Local Startup

2026-12-08, A2 candidate. Root owns bootstrap/normal CLI and must consume the
two exact L boundaries below before enabling export on a real provisioned
directory. No new Langfuse project or server configuration is needed.

## Existing Local State

Explicit authorized import completed successfully for the original desktop
data directory `C:/Users/24586/AppData/Roaming/DevFlow/backend`, endpoint
`https://langfuse.lyricdock.com`, existing project id `devflow`, binding version1.
The secret was read once from the explicitly named ignored `APIKEY.txt` and
stored in the current user's Windows Credential Manager. A subsequent local
full-binding resolution succeeded. `telemetry-settings.json` contains no
`sk-lf-` secret, no source-file path and no raw credential; it stores only
nonsecret binding metadata plus a system credential reference. Both import
and verification made zero network requests and emitted no secret.

The actual APIKEY file is 212 bytes, contains one Langfuse secret and no
Langfuse public key, and is ignored by `.git/info/exclude:11:/APIKEY.txt`.
This inspection recorded only structure/counts, not its contents. The public
project key is the already verified project's nonsecret key, supplied explicitly
to provisioning. The production runtime never searches for that file or any
environment variable.

Existing Electron `ProviderCredentialVault` uses safeStorage with a closed
OpenAI-compatible/Anthropic/Gemini scope. There is no existing backend-native
Langfuse binding or credential. It was not modified or repurposed as a different
protocol. `WindowsTelemetryCredentials` calls the system `CredWriteW/CredReadW`
generic credential API, persisted for the same current user on this machine.
It never enumerates credentials, reads Electron's private key, or creates a
plaintext secret file. Its stored envelope binds every original setting field
through a SHA-256 digest. Endpoint/project/public key/version/scope changes
cannot reuse the old secret envelope.

## Ready Root Entry Points

`compose_local_telemetry(original_database, original_lease)` from
`integrations.telemetry.composition` reads only the fixed settings name inside
the leased original backend data directory. No settings means disabled and no
system-store access. Missing/revoked/substituted/invalid settings or credentials
yield unavailable optional telemetry and do not stop business startup.

Root bootstrap patch `langfuse-local-startup.patch` checks on the current
candidate with `git apply --recount --unidiff-zero --check`. It selects the local
configuration when no explicit internal test/configuration injection is supplied;
the original shared lifecycle/owner injection and drain ordering remain in place.

Explicit import is a guarded standalone CLI and a callable API, so root can
route its own command to `devflow.integrations.telemetry.provision.main(argv)`
without duplicating parsing, vault logic or secret handling:

```powershell
python -m devflow.integrations.telemetry.provision `
  --data-dir C:/Users/24586/AppData/Roaming/DevFlow/backend `
  --secret-file D:/Desktop/python_learn/DevFlow/APIKEY.txt `
  --endpoint https://langfuse.lyricdock.com `
  --public-key pk-lf-03ad5dd583ef89d0fbc02aef5aea1ff6 `
  --project-id devflow
```

This import has already run; do not rerun as routine startup. Updates require
`--expected-version` equal to the current binding version and an exclusive
original backend lease. The command outputs only a fixed success/failure code,
never raw errors or credential values. The equivalent callable is:

```python
provision_local_telemetry(data_directory, endpoint=..., public_key=...,
    project_id=..., secret_file=explicit_absolute_path, expected_version=None)
```

A new UUID credential is stored before atomic settings publication. Publication
failure removes only that new credential and keeps prior settings/credential.
The previous immutable credential is retained after explicit rotation; it is
not selected automatically. Cleanup is a separate explicit administrator action.

## L Boundaries To Consume Before Export

Main L SDK source inspected read-only:
`25244fd7e53c141e8d203eac87a4342af341e17a3b34a84870bec3187bd1f174`.
Candidate SDK still lacks its queue-receipt support at this handoff. Consume
only `_QUEUE_RECEIPT_FIELDS`, `_accepted_receipt`, and the `export()` response
check change with their two receipt tests. These accept 4.94.0's bounded BullMQ
queue acknowledgment without logging its embedded private auth payload. They
prove acceptance only, not persistence or remote usage deduplication.

Main worker inspected read-only:
`8c7dc4b5c2d55864ee8c4dadd6095c8d695cb157d147358d90a1ddb3f9b9c58c`.
Candidate worker still lacks pacing at this handoff. Consume only
`TelemetryConfig.min_export_interval=1.0`, its 0..60 finite validation, and
`_export_loop`'s `next_request_at` / delay / finally update plus rate-limit and
shutdown tests. The limit is the interval after each completed success/failure,
including drain, and does not permit close to exceed its original bound.
Preserve candidate's existing TelemetryBinding/build_bound_telemetry additions.

Both existing implementations already use stable observation/time identity,
absolute usage, current-window revision cache, mark-before-I/O and zero hidden
retries. Neither L dirty boundary fixes the retained remote A-BUG-014 duplicate
row. No local SDK hunk has demonstrated that fix. Required remaining acceptance
is an owner-verified server event-table replacement/read behavior and re-query
of the retained original trace showing 13 rows/106 tokens, including a replay
that adds no duplicate. Do not claim that local dedup, accepted queue receipts,
new credential wiring or a different span id makes L3 pass. No new remote rows,
paid model calls, remote deletes or server changes were made in this increment.

## Validation

15 new/related local provisioning/settings tests passed in 0.431s, no skip.
This includes an actual current-user Windows credential write/read/scope-refusal
and delete using a unique fake test credential, separate from the provisioned
project. Other cases cover exact startup after the import file is removed,
absence with no credential-store construction, CAS, active backend lease refusal,
rollback cleanup, envelope substitution, duplicate secrets and fixed CLI output.
Strict mypy passed for all three touched production modules. Root-owned
bootstrap, `__main__`, models and L main SDK/worker were not edited by this
increment; no stage, commit or push occurred.
