# Tool Progress Status

Required consumer-review repair implemented and verified.
Narrow owner: `/root/tool_progress`.
The prior exact-ID digests preserved authorization but prevented
repeated physical results from reaching the no-progress limit; that validation
did not establish the intended progress semantics.

The separate `progress_prepare` context hook reads bounded immutable native JSON
bodies outside UoW. Scoped ContextVar material is removed on exit; `progress_check`
checks those original bytes against registered hashes/ownership in the counter
transaction before native-specific normalization. Existing exact group format and
public schemas stay unchanged. Restart reconstructs the same bounded material
(512 artifacts, 32 MiB); no persistent cache or new table is needed.

The exact repeated-read regression passed (58.053 seconds): actual source/SDK
adoption created new assembly, snapshot, provider call, group and internal call;
the same file/arguments/result produced equal semantic digests and reached the
persisted no-progress limit on the second observation. The actual changed-file
positive passed (45.526 seconds): same arguments/preconditions, changed native
file bytes/hash/evidence, no false no-progress limit. Strict mypy passes after
the repair. The final ten-case source/SDK/read suite passed. Additional
actual approved-patch normalization passed in 30.303 seconds and actual approved
Windows process normalization passed in 10.283 seconds. Both retain original
file/output hashes, native observations, truncation/errors and safety facts,
while excluding journal/launch allocation and observation timestamp fields.

The repair keeps the exact original group/source/result check, and independently
hashes normalized native result facts. Allocation references become verified content
descriptors; read-only failure evidence is its explicit code/read-only disposition;
process and patch facts come from their typed persistent ledgers. Progress
preconditions describe the unchanged applied-input/context, workspace identity,
execution policy and actual execution environment, not newly allocated model
assemblies or agent snapshots. Model history and plan reallocation cannot claim
physical progress. Complete original metadata remains checked before comparison.

Stable composition signature:

```python
AgentLedger(..., tool_progress_check=cycle.progress_check,
            tool_progress_prepare=cycle.progress_prepare)
ToolCycleService.progress_check(tx, identity, group_ref, evidence_ref)
    -> tuple[str, ObservationProgress]
```

The checker is synchronous and uses only the caller's business transaction.
The preparation context performs its I/O before that transaction. Both hooks
must be injected for ToolCycle's production implementation; missing material
fails closed. Runtime facade has already consumed both signatures.
The returned string is the original registered model step ID. The default
AgentLedger path stays closed. Observation counts are revalidated in the
counter transaction; already committed events keep the existing replay order.

The event identity is `group_ref + ':observation'`. Root confirmed B is updating
its RunGraph producer and corresponding checkpoint replay coverage. No B files
are edited here. The new producer must use the planned new graph version.

The checker requires the registered actor ToolDecision and its original ordered
mapping, checks the fresh source through the production role/source verifier,
reconstructs all calls and closures, and matches the full canonical registered
group-result document and artifact kind/hash/size/classification. Unknown,
unsettled, superseded closures and succeeded-but-unadopted calls cannot count.

`action_digest` hashes ordered native tool identity/definition and arguments;
list cursor signatures normalize to their original inventory scope/hash/offset.
Preconditions hash applied input/context, epoch, workspace/root identity and exact
execution policy; fresh original sources remain independently mandatory checks.
Evidence hashes native semantic results, including read/search file identities,
hashes/body/coverage, explicit failures, patch journal file plans/results, and
process spec/environment/output hashes/stop state/error/disposal/truncation.
Allocation and timestamp fields are removed only from their explicit native
structures, including nested process and patch references. The complete canonical
original group document and its artifact still match before any normalization.
The ledger rechecks current identity, admission, basis, role decision and step
in the same transaction that records the
event. The existing duplicate lookup still runs before fresh authorization, so
replaying an already committed identical count cannot add a new effect.

Validation:

- Final source/SDK/read suite: 10 passed in 335.477 seconds, no skips.
- Actual approved patch normalization: 1 passed in 30.303 seconds, no skips.
- Actual approved Windows process normalization: 1 passed in 10.283 seconds,
  no skips. All 12 tests in the final file have been executed successfully.
- The forged-material assertion added after the ten-test suite was loaded was
  rerun in its containing test: 1 passed in 49.200 seconds, no skips.
- `python -m unittest tests.runtime.test_agent_ledger -q`: 14 passed in
  41.448 seconds, no skips, after the preparation-hook change.
- Strict mypy passed for both changed production modules.
- `git diff --check` passed for the owned paths.

Tests use real AgentSourceService, ModelGateway with offline SDK HTTP transport,
checkpoint persistence, RoleCandidateService, AgentLedger, Windows workspace and
read gateway. They cover original invocation ordering and whole-group completion,
exact event digests, event step, callback absence, missing result, forged preloaded
bytes, native normalized evidence, repeated identical reads under newly allocated
model/call provenance, actual changed file bytes,
unknown physical outcome, revocation between progress and counter commit,
unadopted success, restart, immutable event conflicts and duplicate replay after
revocation. They make no paid calls and do not fake source/decision authorization.

Composition must inject both hooks as shown. The tests exercise the production
service composition and per-role graph checkpoints, not a complete RunGraph tool
loop, A6 ownership takeover, public Run activation or G3 acceptance.
