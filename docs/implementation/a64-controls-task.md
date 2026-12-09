# A64 Same-Run Controls

Root owns runtime/desktop_controls.py, execution_owner.py, bootstrap.py and HTTP server integration.

## Runtime transaction helpers (agent run_authorization_review)

Edit only runtime/scheduler.py, inputs.py, human.py. Extract existing transaction bodies without behavior changes:
- RunScheduler._set_pause_in(tx, command) -> ControlReceipt
- InputService._guidance_in(tx, run_id, request, *, idempotency_key) -> dict
- QuestionWaitService._answer_in(tx, identity, binding, request, *, idempotency_key) -> dict
- HumanWaitService._decide_in(tx, identity, binding, request, *, idempotency_key) -> dict

Keep existing public methods and lifecycle gates, validation, internal receipt scopes and responses. Wrappers open transaction, call helper, commit and return. Helpers do not commit, except the existing answer invalidation/refusal path must retain its intentional committed refusal behavior: implement a documented private exception carrying that refusal, let public wrapper commit before raising AdmissionDenied; root control facade can do the same. Do not add a second business implementation. Report exact exception signature. Preserve idempotent prior return behavior.

## HTTP adapter (agent generation_contract)

Edit only backend/src/devflow/api/controls.py and tests/api/test_controls.py. Frozen contracts/api.py validate_http_request/response version2, no schema change.

DesktopControlsApi(session, service), service.owner is the original AgentExecutionOwner, service.shutdown.owner same owner. Validate original DesktopSession health and DesktopLifecycle execution is service.shutdown.
async response(method, path, query, authorization, body, last_event_id, idempotency_key, hitl_version) -> (status, encoded bytes).
Authenticate, require run.control capability. Six POST routes: /api/v2/runs/{id}/pause, /continue, /inputs, /cancel; /api/v2/questions/{id}/answer; /api/v2/approvals/{id}/decision. Reject other mutation paths including retry/recovery. is_controls_path must distinguish these and reject unsupported mutation paths without hijacking GET observation /runs/{id}/inputs (root dispatch handles method).
Validate strict JSON and fixed two headers Idempotency-Key and X-DevFlow-HITL-Version, empty query and Last-Event-ID absent, body <=16KiB. Frozen operation IDs pauseRun/continueRun/submitGuidance/cancelRun/answerQuestion/decideApproval.
service.execute(operation_id, resource_id, body_dict, *, idempotency_key) returns (HTTP status, original response dict), async. API never performs business mutations or loads secrets. Response validate with frozen v2 contract before canonical encoding. Fixed bounded error envelope like observation.error_response but supports fixed AdmissionDenied codes; never emit arbitrary exception text. IdempotencyConflict ->409 IDEMPOTENCY_CONFLICT; storage/artifact faults ->503 SERVICE_UNAVAILABLE; unavailable capability ->503. Runtime service validates stored receipts before return.
Unit adapter tests may use a small explicit fake service; actual owner/SQLite/socket consumers are root integration tests, do not claim the fake is production proof.

## Scope

No retry creation or old-owner recovery, no GraphPort/schema change. C separately gates recovery under run.recover. Public writes require native-confirmed original owner; replay checks original receipt before current version/status. Pause/cancel full frozen responses must commit atomically with original business receipt. Original control tasks retained across passive caller cancellation and included in owner drain/capture. Emergency cancel signals original retained objects even when health/storage rejects persistence, and must not invent terminal/retirement facts.

No commits by agents. No A2 tool/catalog edits. Run focused tests only and report every active command before returning.

Agent run_authorization_review is authorized now to implement the transaction helpers above and run the existing focused scheduler/HITL tests. Root will consume the helper exception signature.
