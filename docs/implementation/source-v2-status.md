# Generic context registration and dispatch binding

Owner: /root/source_review. No commits; root owns integration and release.
Owned production paths: runtime/sources.py (legacy mixed-protocol guard only),
runtime/sources_v2.py, runtime/model_dispatch.py and migration0016.

## Stable source API

`GenericContextSourceService(database, artifacts, writer, *, catalog)` reuses the
authoritative source ledger and source acquisition/unit preparation from
ContextSourceService. `catalog` is the existing SqliteToolMetadata. Context-v1
remains strict and rejects model.v2 before accessing legacy tools fields.

- `prepare_exposure(run_id, *, model_profile, role, tools)` takes an ordered tuple
  of `(provider_name, full ToolRef)` selections from the frozen Run catalog. The
  actual C registry and B FixedToolProjection produce bounded schema/exposure
  bytes outside UoW; no model request or tool execution occurs.
- `register_exposure(tx, identity, publication, *, server_now)` rechecks frozen
  configuration, catalog definitions and tool availability revisions, and
  atomically registers immutable Run-owned artifacts. The result supplies
  `.reference` and `.snapshot` to GenericContextBuilder.
- `load_tool_material(run_id, exposure_ref)` reads authorized catalog/projection
  bytes outside UoW, rechecks current tool facts after I/O, and returns a read-only
  mapping. Limits remain 4096 entries/32 MiB; projected schemas total at most 1 MiB.
- `prepare_context(run_id, prepared, *, dispatch)` requires the immutable dispatch
  specification below. It validates B context-v2 PreparedContext, remeasures with
  the actual B GenericProvider/GenericRequestMeter, and compares the complete
  InputMeasurement and CapacityPolicy. Publication occurs outside UoW and retains
  the original registered exposure reference.
- `register_context(tx, identity, publication, *, server_now)` rechecks current
  source/configuration/tool facts and the publication HMAC, then registers the
  assembly, exact dispatch bytes and digest atomically. Reusing an assembly ID
  with different dispatch bytes is an idempotency conflict.
- `source_check(tx, basis, server_now)` and `tool_check(tx, request, config)` are
  the mandatory generic Gateway callbacks. `check_request(tx, basis, request, *,
  role, input_token_bound, counter_version, server_now)` exposes the explicit
  direct request boundary. These callbacks perform DB checks only.

Migration0016 adds append-only context_tool_exposures and
generic_context_assemblies. It preserves existing source and legacy assembly
semantics. Catalog blobs retain their original application owner; schema and
exposure projections are Run-owned. Exposure never grants tool execution.

## Immutable dispatch and paired Provider

`FrozenModelDispatchSpec.create(run_id, provider_binding, model_binding, role,
tool_catalog, tool_exposure_ref, max_output_tokens, timeout_seconds, streaming,
capacity, estimate_policy)` stores canonical immutable bytes. It binds the entire
ModelBinding (including thinking), exact persisted ProviderBinding, catalog and
exposure, output maximum, timeout, streaming, CapacityPolicy and ByteEstimatePolicy.
Trusted composition supplies this specification. It contains credential
references, never secrets, and accepts no model-supplied authority.

`GenericModelDispatch(sources, *, artifacts_factory, credentials_factory,
http_transport_factory=None)` supplies `.factory(attempt_request)` and
`.check(attempt_request, provider)` together. The artifacts/credentials factories
receive the spec and return existing narrow ModelArtifacts/ModelCredentials
ports. The optional HTTP factory also receives the spec, and is used by tests for
httpx.MockTransport; it cannot choose the SDK transport or streaming mode.

The factory loads the original current persisted attempt/step and assembly,
checks exact dispatch settings, reconstructs the B Provider with original
material and binding, and remeasures with that actual Provider. All pure
construction/checks finish before external HTTP allocation. The returned wrapper
owns HTTP cleanup, including rejection before SDK send, and closes the underlying
transport exactly once. The SDK receives the owned HTTP wrapper at construction;
external allocation fills that wrapper only after checks, so the SDK's new close
ownership bookkeeping remains intact. No default-success verifier is provided.

`.check` accepts only a wrapper created by that same capability for the exact
attempt, with the original binding/SDK transport/streaming and complete matching
measurement. The wrapper checks again on send. A fresh capability after restart
reconstructs from persistent dispatch bytes; it cannot adopt an old capability's
Provider. Exact output maximum comparison rejects 4096->4095 even though actual
request byte lengths are equal, as well as 9->100 under capacity 100.

Use the pair in the existing attempt/budget ledger:

```python
dispatch = GenericModelDispatch(sources, artifacts_factory=artifacts_factory,
    credentials_factory=credentials_factory)
gateway = ModelGateway(database, scheduler, artifacts, dispatch.factory,
    protocol=ModelProtocol.GENERIC_V2, source_check=sources.source_check,
    tool_check=sources.tool_check, provider_check=dispatch.check,
    checkpoint_check=checkpoint_check)
```

`load_dispatch` checks the current reserved/requesting attempt and exact original
request; only expected_step_version may follow the persisted retry version. It
does not reinterpret pending guidance/pause as revocation of already-reserved
work. Gateway retains source checks at reservation/adoption and the send fence;
provider/configuration/tool facts are rechecked during dispatch loading.

## Verification and remaining boundaries

- The full original 20 generic source tests passed in 147.850s, including real C
  catalog/registry, B projector/meter, restart, exact scope/config/tool checks,
  rollback/immutability, source expiry and pending-input races.
- After the final HTTP ownership change, 4 targeted tests passed in 30.456s:
  equal-digit output mismatch, failed factory allocation/close counts, restarted
  dispatch factory/foreign-provider rejection, and actual SDK retry/reuse.
  The suite now contains 22 distinct tests.
- Following B's concurrent SDK close-ownership change, the 3 affected factory/
  cleanup/restart/SDK tests passed again in 27.819s. The equal-digit test also
  passed with explicit preparation-time rejection of the changed specification.
- SDK MockTransport exercised a real 429 response, new-attempt retry, successful
  adoption and reuse without a third send. Both sent bodies matched measured
  bytes and original output 9. This fixture uses an explicit checkpoint callback;
  it does not claim a real graph checkpoint.
- Earlier legacy source regression: 28 passed. Final nonincremental strict mypy
  passed for sources_v2.py/model_dispatch.py after the cleanup change.
  Gateway agent separately reported 14 generic and 29 legacy tests passed against
  the mandatory dispatch spec.

Byte estimates remain conservative configuration, not a provider tokenizer or
guaranteed token bound. This service now recomputes actual request projection and
binds all measured dispatch options; it does not claim exact token accuracy.
Plan/evidence sources, adopted model/tool replay and compaction remain rejected.
`measure_dispatch` intentionally supplies no continuation material until the
separate provenance unit exists. No live/paid model request, new schema freeze,
production bootstrap activation or complete Run-loop acceptance is claimed here.
