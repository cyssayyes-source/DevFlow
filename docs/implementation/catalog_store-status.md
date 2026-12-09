# Catalog artifact storage status

2026-12-06: implementing explicit application catalog ownership in the existing
LocalArtifactStore, using the same blob publication/integrity implementation and
separate committed catalog metadata. No fabricated Run or second byte store.

The existing catalog table is separate from Run artifacts, so reciprocal global
ID collision checks are needed. I will add narrow catalog read/collision checks
to SqliteToolMetadata. Root must add a matching `catalog_artifacts` conflict check
to SqliteArtifactRegistry.register (or allow me that tiny adjacent change) before
integration. Readers will reject dual ownership even if direct SQL bypassed the
repository. No committed migration changes are needed.

Precommit byte verification will use a store-issued immutable publication proof;
only the trusted management bridge receives it. C receives only committed owner-
bound reads through SqliteToolMetadata, never the precommit reader.

Chosen narrow metadata extension: `prepare_publication(publication, verify=...)`
accepts a store-issued proof and the trusted store verifier. It checks catalog
owner and bytes before returning the existing issuer-bound registration proof.
An application management bridge owns both capabilities; consumers keep only
the existing committed `read_artifact` callback. This avoids retaining pending
artifact data or using a hidden thread/context-local bypass.

Implementation now passes 11 catalog integration tests and targeted strict mypy.
Files: ports/artifacts.py adds explicit CatalogArtifactRecord and capabilities;
store.py shares atomic bytes and verified reads; artifacts/catalog.py provides
SqliteCatalogArtifactRegistry and CatalogArtifactManagement; tool_metadata.py
adds prepare_publication and transactional Run-ID conflict rejection.

Still awaiting root's reciprocal catalog-ID guard in sqlite/artifacts.py. The
new configured shared reader rejects dual ownership, but direct Run metadata
registration must reject a previously catalog-owned ID as well. This is the only
adjacent change outside this agent's owned files, so root should add it.

Root's reciprocal guard is now present and has an integration regression case.
Catalog content is implemented without new migrations and uses the same storage
directory. Documentation includes construction and C callback injection. Final
catalog suite: 13 cases pass on Python 3.12/3.13; artifact regressions before the
last two cases: 32 cases (31 pass, one pre-existing host symlink permission skip);
tool metadata: 17 pass; root strict mypy: 23 files pass. Reparse refusal is also
tested through metadata injection; the actual symlink test retains its explicit
host-permission skip, not claimed as platform acceptance.

No commit created. Parent should stage the six owned production/doc/test files
and the narrow tool_metadata.py bridge, plus its own sqlite/artifacts.py changes.
Application startup still must construct this store/manager and register the
trusted native catalog; this component does not enable any tool or bypass Gateway.

Root integration note: SqliteArtifactRegistry.register now rejects IDs present in
catalog_artifacts inside its UoW, and get_artifact denies ambiguous dual ownership.
Please cover both directions in your tests. You may make the narrow metadata
extensions described above; root will review them with this round.
