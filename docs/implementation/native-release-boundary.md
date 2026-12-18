# Native Release Boundary

2026-12-10. OE-06 disposition: retain the current implementation digest coverage
and fix the supported publication and upgrade boundary. This is a release rule
over the existing catalog, profile registry and package verifier. It introduces
no new identity protocol and does not authorize a user-data upgrade.

## Supported Publication Set

The component and combined versions below are one supported set. A combined
ToolRef has its own definition version but retains the component's exact native
handler and implementation digest. It is not interchangeable with the component
ToolRef. `NativeAgentCatalog.install` rejects unexpected component versions.

| Tool Family | Component Version | Combined ToolRef Version |
| --- | ---: | ---: |
| `list_files`, `read_file`, `search_text` | 18 | 19 |
| `apply_patch` | 16 | 17 |
| `execute_process` | 15 | 16 |
| `list_directory` | 9 | 10 |
| `write_file`, `edit_file` | 8 | 9 |
| `build_index`, `parse_symbols`, `semantic_search` | 7 | 8 |
| `search_skills`, `read_skill` | 5 | 6 |

The combined catalog `devflow_native_agent` is version 9 without index bindings
and version 10 with index bindings. Component availability and combined
availability remain independent. Installation publishes tools disabled; selecting
a catalog neither enables a tool nor grants execution.

This release moves tool settlement policy into the application layer and
routes skill observations through an application port. The shared gateway
change affects every component fingerprint. Each component and combined
ToolRef advances by two because the previous combined definition already
occupies the intervening component version for the same tool ID. Catalogs 7
and 8 remain historical records. Existing profiles for those catalogs require
an explicit revision before they can use catalogs 9 and 10.

## Profile Selection

| Selection | Frozen Run Profile Format | Graph / State Version | Catalog |
| --- | ---: | --- | --- |
| `desktop-agent-logical-v1` | 2 | `devflow-run-graph-loop-only-v1` / 7 | Combined 9 or 10, fixed by installed bindings |
| `desktop-readonly-logical-v1` | 2 | `devflow-run-graph-loop-only-v1` / 7 | Read component 18 |
| `desktop-agent-compaction-v1` | 3 | `devflow-run-graph-compaction-fallback-v1` / 12 | Combined 9 or 10, explicitly selected |

The normal combined policy is `desktop-agent-logical-v1`. Compaction requires its
explicit policy and format-3 profile. Existing format-1 read-only policies and
their graph readers remain compatibility paths; this work does not migrate or
delete their stored Runs.

The profile **format** in this table is not the monotonically increasing
`profile_version` or provider `config_version`. Each registered profile binds
exact ToolRefs, model choice, provider configuration, graph/state versions,
instruction versions/hashes/schemas, limits and capabilities. A new instruction
contract, including planner direct answers, requires a newly registered current
profile even when the native catalog is unchanged. The registry's
`require_current_instructions` and preset comparison must continue to reject an
obsolete profile instead of silently accepting different behavior.

## Build And Upgrade Procedure

1. Select the source revision and locked dependencies together. Run the relevant
   backend tests and `npm --prefix desktop run contracts:check`. Record the
   supported catalog/profile selection and test results with that release.
2. Stage the complete backend using `node desktop/scripts/stage-backend.mjs`.
   For an existing staging directory, close its desktop process and use
   `--replace`. The script builds one wheel, installs locked dependencies with
   hashes, and compiles checked-hash bytecode. Do not overlay selected source
   files into the installed application.
3. Retain the original wheel and `build.json` with `python_sha256`,
   `wheel_sha256` and `lock_sha256`. These are build provenance; `build.json`
   alone is not a complete installed-file integrity proof or a tool grant.
4. Package with `npm --prefix desktop run package:win`. The existing package
   manifest inventories the full payload. Verify the resulting directory with
   `node desktop/scripts/verify-windows-package.mjs <package-directory> <expected-payload-sha256>`,
   using the release's recorded payload digest.
   Verification checks file contents, paths and runtime-manifest consistency;
   it is not a publisher signature. These packages currently declare unsigned.
5. Before an existing-data upgrade, stop and drain the original owner and take
   the normal backup under the original data-directory lease. Register the new
   catalog versions through their installers. If a digest changes at an already
   published version, stop: the conflict is not a repairable metadata mismatch.
6. When the selected catalog or instruction contract changes, use
   `DesktopProfileRegistry.register` with the exact expected current version
   and receipt mechanism to publish a new configuration/profile version. Check
   the proposed differences explicitly. Nonterminal Runs using that configuration
   must be resolved first; `DESKTOP_PROFILE_IN_USE` remains a refusal, not an
   invitation to rewrite their bindings. Preserve old profile bytes, catalog
   definitions, availability audit, Run rows and original tool references.
   Reopen the registry snapshot to verify the new preset before starting a new
   Run. A catalog upgrade does not replay an old Run or grant new permissions.

When an otherwise matching profile refers to an earlier version of the same
catalog, startup excludes it from executable profiles. The stored choice and
history remain available for review. Register a new profile revision to use
the current tools. Other preset mismatches still fail validation.

`GATEWAY_SOURCES` in `runtime/native_source_digest.py` lists the shared
gateway, admission, planning, reservation and settlement policies, Run limits and SQLite repository sources.
Changes to any of these files or another covered
resource still change every dependent implementation digest. Such a release
must version the affected components and combined definitions coherently and
verify upgrade fixtures before publication. LF/CRLF normalization is the only
source equivalence accepted by `utf8-crlf-to-lf-v1`; whitespace, BOM and all
other changes remain distinct. There is no manual hash override, skipped source
file or automatic catalog/profile rewrite in this boundary.

## Verification And Limits

Focused regression commands:

```powershell
.venv/Scripts/python.exe -m unittest tests.runtime.test_native_catalog.NativeCatalogTests.test_changed_implementation_cannot_replace_registered_version tests.runtime.test_native_agent_catalog.NativeAgentCatalogTests.test_changed_component_implementation_cannot_replace_combined_definition tests.runtime.test_native_source_digest tests.runtime.test_native_catalog_upgrade.NativeCatalogUpgradeTests.test_read_catalog_v12_to_v18_retains_published_desktop_definition -q
.venv/Scripts/python.exe -m unittest tests.runtime.test_desktop_profiles.DesktopProfileRegistryTests.test_registration_reopen_and_history_preserve_exact_original_receipts tests.runtime.test_desktop_profiles.DesktopProfileRegistryTests.test_valid_historical_profile_does_not_silently_adopt_new_preset tests.runtime.test_desktop_profiles.DesktopProfileRegistryTests.test_previous_catalog_requires_explicit_revision_without_blocking_startup -q
node --test desktop/tests/windows-package-verifier.test.mjs
```

The catalog cases cover conflict rejection, CRLF reopening without republishing,
preservation of old definitions/artifacts/availability, disabled new tools and
rejection of old executable references. The package cases cover exact payload
binding, corruption, omissions, aliases, duplicate fields and links.
The profile cases cover immutable receipts/history and rejection of silent
preset replacement.

On 2026-12-10, all 8 Python cases in the then-current suite passed without skips (catalog groups:
4 cases / 115.993s and 2 cases / 267.441s; profile group: 2 cases / 16.134s).
All 6 Node package-verifier cases passed without skips. These are focused
regressions on disposable fixtures, not release-package or user-data acceptance.

This change does not rebuild or publish a desktop package, mutate an installed
runtime, upgrade the user's database, or claim that a new release has passed
existing-data startup. The source-file coupling itself remains deliberate debt:
separating behavior versions from shared build identity requires a separately
reviewed protocol and migration, outside this selected scope.

Related implementation: [catalog upgrade](conversation-catalog-upgrade.md),
[previous existing-data upgrade](conversation-first-stage.md),
[combined catalog](../../backend/src/devflow/runtime/native_agent_catalog.py),
[profile registry](../../backend/src/devflow/runtime/desktop_profiles.py),
[backend staging](../../desktop/scripts/stage-backend.mjs), and
[package verifier](../../desktop/scripts/verify-windows-package.mjs).
