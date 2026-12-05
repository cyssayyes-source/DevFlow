import copy
import unittest
from datetime import datetime, timezone

from contracts.runtime_v2 import (
    preflight_v1_run,
    validate_artifact_projection,
    validate_input_confirmation,
    validate_input_preparation,
    validate_model_acceptance,
    validate_model_retirement,
    validate_model_start,
    validate_question_publication,
    validate_runtime_snapshot,
)
from contracts.validation import ContractError, validate


NOW = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)


def runtime_snapshot(**updates):
    value = {
        "run_id": "run_demo", "status": "running", "pause_status": "active", "execution_epoch": 1,
        "received_input_seq": 2, "applied_input_seq": 1, "context_revision": 1,
        "cancel_requested_at": None, "graph_thread_id": "thread_demo", "graph_version": "graph-1",
        "state_schema_version": 1, "blocking_approval_id": None, "blocking_question_id": None,
    }
    value.update(updates)
    return value


def input_application(**updates):
    value = {
        "batch_id": "batch_demo", "run_id": "run_demo", "execution_epoch": 1,
        "expected_applied_input_seq": 1, "from_seq": 2, "to_seq": 2, "input_ids_hash": "a" * 64,
        "previous_context_revision": 1, "context_revision": 2, "status": "prepared",
        "checkpoint_ref": None, "confirmed_at": None, "abandonment_reason": None,
    }
    value.update(updates)
    return value


def checkpoint_evidence(**updates):
    value = {
        "run_id": "run_demo", "graph_thread_id": "thread_demo", "graph_version": "graph-1",
        "state_schema_version": 1, "execution_epoch": 1, "batch_id": "batch_demo", "from_seq": 2,
        "to_seq": 2, "input_ids_hash": "a" * 64, "previous_context_revision": 1,
        "context_revision": 2, "applied_input_seq": 2, "checkpoint_ref": "checkpoint_demo",
    }
    value.update(updates)
    return value


def model_step(**updates):
    value = {
        "id": "step_demo", "run_id": "run_demo", "version": 1, "status": "prepared",
        "based_input_seq": 1, "context_revision": 1, "input_ref": "input_snapshot",
        "input_hash": "b" * 64, "current_attempt_id": None, "accepted_attempt_id": None, "response_ref": None,
    }
    value.update(updates)
    return value


def attempt(**updates):
    value = {
        "id": "attempt_demo", "run_id": "run_demo", "model_step_id": "step_demo", "attempt_no": 1,
        "execution_epoch": 1, "status": "reserved", "local_finished_at": None,
        "local_retirement_ref": None, "response_complete": False, "response_ref": None,
    }
    value.update(updates)
    return value


def question(**updates):
    value = {
        "question_id": "question_demo", "run_id": "run_demo", "question_key": "target_behavior",
        "question_revision": 1, "version": 1, "status": "preparing", "prompt": "Choose behavior",
        "allow_skip": False, "context_revision": 1, "based_input_seq": 1,
        "response_schema": {
            "type": "object", "additionalProperties": False, "required": ["target_behavior"],
            "properties": {"target_behavior": {"type": "string", "title": "Target", "enum": ["a", "b"]}},
        },
    }
    value.update(updates)
    return value


def question_evidence(**updates):
    value = {
        "run_id": "run_demo", "graph_thread_id": "thread_demo", "graph_version": "graph-1",
        "state_schema_version": 1, "execution_epoch": 1, "question_id": "question_demo",
        "question_revision": 1, "context_revision": 1, "based_input_seq": 1,
        "interrupt_ref": "interrupt_demo", "checkpoint_ref": "checkpoint_question",
    }
    value.update(updates)
    return value


class RuntimeV2Tests(unittest.TestCase):
    def test_input_application_prepared_and_confirmation_are_cas_shaped(self):
        run = runtime_snapshot()
        application = input_application()
        validate_input_preparation(run, application)
        self.assertEqual(validate_input_confirmation(run, application, checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo"), "confirm")

        stale = copy.deepcopy(run)
        stale["applied_input_seq"] = 0
        with self.assertRaisesRegex(ContractError, "INPUT_APPLICATION_CONFLICT"):
            validate_input_confirmation(stale, application, checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo")

        confirmed = copy.deepcopy(application)
        confirmed.update({"status": "confirmed", "checkpoint_ref": "checkpoint_demo", "confirmed_at": "2026-12-05T02:00:00Z"})
        progressed = runtime_snapshot(received_input_seq=2, applied_input_seq=2, context_revision=2)
        self.assertEqual(validate_input_confirmation(progressed, confirmed, checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo"), "already_confirmed")

    def test_input_checkpoint_must_bind_run_epoch_and_full_identity(self):
        mutations = {
            "run_id": "other_run", "graph_thread_id": "other_thread", "graph_version": "graph-2",
            "state_schema_version": 2, "execution_epoch": 2, "batch_id": "other_batch",
            "from_seq": 1, "to_seq": 3, "input_ids_hash": "b" * 64,
            "previous_context_revision": 0, "context_revision": 3,
            "applied_input_seq": 3, "checkpoint_ref": "other_checkpoint",
        }
        for field, value in mutations.items():
            with self.subTest(field=field), self.assertRaisesRegex(ContractError, "CHECKPOINT_BINDING_CONFLICT"):
                validate_input_confirmation(runtime_snapshot(), input_application(), checkpoint_evidence(**{field: value}), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo")
        with self.assertRaisesRegex(ContractError, "EXECUTION_EPOCH_CONFLICT"):
            validate_input_confirmation(runtime_snapshot(), input_application(execution_epoch=2), checkpoint_evidence(execution_epoch=2), execution_epoch=2, expected_checkpoint_ref="checkpoint_demo")

    def test_confirmation_allows_recovery_bookkeeping_but_never_terminal_or_abandoned(self):
        for state in ("recovering", "cancelling", "recovery_required"):
            with self.subTest(state=state):
                run = runtime_snapshot(status=state, pause_status="paused", cancel_requested_at="2026-12-05T02:00:00Z")
                self.assertEqual(validate_input_confirmation(run, input_application(), checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo"), "confirm")
        for state in ("succeeded", "failed", "cancelled"):
            with self.subTest(state=state), self.assertRaisesRegex(ContractError, "RUN_TERMINAL"):
                validate_input_confirmation(runtime_snapshot(status=state), input_application(), checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo")
        abandoned = input_application(status="abandoned", abandonment_reason="APPLICATION_UNCONFIRMED")
        with self.assertRaisesRegex(ContractError, "INPUT_APPLICATION_NOT_PREPARED"):
            validate_input_confirmation(runtime_snapshot(), abandoned, checkpoint_evidence(), execution_epoch=1, expected_checkpoint_ref="checkpoint_demo")

    def test_preparation_rejects_second_batch_stale_range_and_new_work_while_paused(self):
        validate_input_preparation(runtime_snapshot(), input_application(), existing_prepared=input_application())
        with self.assertRaisesRegex(ContractError, "INPUT_APPLICATION_ALREADY_PREPARED"):
            validate_input_preparation(runtime_snapshot(), input_application(), existing_prepared=input_application(batch_id="other_batch"))
        for updates in ({"to_seq": 3}, {"from_seq": 1}, {"previous_context_revision": 0}, {"context_revision": 3}):
            with self.subTest(updates=updates), self.assertRaises(ContractError):
                validate_input_preparation(runtime_snapshot(), input_application(**updates))
        with self.assertRaisesRegex(ContractError, "RUN_PAUSED"):
            validate_input_preparation(runtime_snapshot(pause_status="requested"), input_application())
        for field in ("blocking_question_id", "blocking_approval_id"):
            with self.subTest(field=field), self.assertRaisesRegex(ContractError, "RUN_WAIT_NOT_CONSUMED"):
                validate_input_preparation(runtime_snapshot(**{field: "waiting_item"}), input_application())

    def test_model_attempt_ownership_requires_local_retirement_before_retry(self):
        run = runtime_snapshot(received_input_seq=1, applied_input_seq=1)
        first = attempt(status="failed", local_finished_at=None)
        retry_step = model_step(status="retry_wait", version=2)
        retry = attempt(id="attempt_retry", attempt_no=2)
        with self.assertRaisesRegex(ContractError, "MODEL_ATTEMPT_NOT_RETIRED"):
            validate_model_start(run, retry_step, retry, expected_step_version=2, previous_attempt=first)

        first["local_finished_at"] = "2026-12-05T02:00:00Z"
        first["local_retirement_ref"] = "retirement_demo"
        validate_model_start(run, retry_step, retry, expected_step_version=2, previous_attempt=first)

    def test_model_start_checks_snapshot_ownership_version_and_current_attempt(self):
        run = runtime_snapshot(received_input_seq=1)
        validate_model_start(run, model_step(), attempt(), expected_step_version=1)
        for bad in (model_step(current_attempt_id="attempt_old"), model_step(run_id="other_run"), model_step(context_revision=0), model_step(version=2)):
            with self.subTest(step=bad), self.assertRaises(ContractError):
                validate_model_start(run, bad, attempt(), expected_step_version=1)
        for bad in (attempt(run_id="other_run"), attempt(model_step_id="other_step"), attempt(execution_epoch=2), attempt(attempt_no=2)):
            with self.subTest(attempt=bad), self.assertRaises(ContractError):
                validate_model_start(run, model_step(), bad, expected_step_version=1)
        for updates in ({"pause_status": "paused"}, {"status": "cancelling"}, {"received_input_seq": 2}):
            with self.subTest(run=updates), self.assertRaises(ContractError):
                validate_model_start({**run, **updates}, model_step(), attempt(), expected_step_version=1)
        for field in ("blocking_question_id", "blocking_approval_id"):
            with self.subTest(field=field), self.assertRaisesRegex(ContractError, "RUN_WAIT_NOT_CONSUMED"):
                validate_model_start({**run, field: "waiting_item"}, model_step(), attempt(), expected_step_version=1)

    def test_superseded_step_preserves_accepted_history_without_reopening(self):
        schema = "https://schemas.devflow.invalid/v2/runtime.schema.json"
        historical = model_step(status="superseded", version=3, accepted_attempt_id="attempt_demo", response_ref="response_demo")
        validate(schema, historical, "ModelStep")
        validate(schema, model_step(status="superseded"), "ModelStep")
        for value in (
            {**historical, "response_ref": None},
            {**historical, "accepted_attempt_id": None},
            {**historical, "status": "retry_wait"},
        ):
            with self.subTest(step=value), self.assertRaises(ContractError):
                validate(schema, value, "ModelStep")
        done = attempt(status="completed", response_complete=True, response_ref="response_demo")
        with self.assertRaisesRegex(ContractError, "MODEL_ATTEMPT_NOT_CURRENT"):
            validate_model_acceptance(runtime_snapshot(received_input_seq=1), historical, done, expected_step_version=3)

    def test_local_retirement_is_bound_to_current_attempt_and_epoch(self):
        run = runtime_snapshot(received_input_seq=1, status="cancelling")
        step = model_step(status="requesting", current_attempt_id="attempt_demo")
        retired = attempt(status="cancelled", local_finished_at="2026-12-05T02:00:00Z", local_retirement_ref="retirement_demo")
        validate_model_retirement(run, step, retired, expected_step_version=1)
        for value in (attempt(status="unknown"), {**retired, "id": "other_attempt"}, {**retired, "execution_epoch": 2}):
            with self.subTest(attempt=value), self.assertRaises(ContractError):
                validate_model_retirement(run, step, value, expected_step_version=1)

    def test_model_acceptance_rejects_late_epoch_and_accepts_idempotent_result(self):
        run = runtime_snapshot(received_input_seq=1, applied_input_seq=1)
        step = model_step(status="requesting", current_attempt_id="attempt_demo")
        done = attempt(status="completed", local_finished_at="2026-12-05T02:00:00Z", local_retirement_ref="retirement_demo", response_complete=True, response_ref="response_demo")
        self.assertEqual(validate_model_acceptance(run, step, done, expected_step_version=1), "accept")

        accepted = model_step(status="completed", version=2, accepted_attempt_id="attempt_demo", response_ref="response_demo")
        self.assertEqual(validate_model_acceptance(run, accepted, done, expected_step_version=2), "already_accepted")
        with self.assertRaises(ContractError):
            validate_model_acceptance(run, accepted, done, expected_step_version=True)

        late = copy.deepcopy(done)
        late["execution_epoch"] = 2
        with self.assertRaisesRegex(ContractError, "EXECUTION_EPOCH_CONFLICT"):
            validate_model_acceptance(run, step, late, expected_step_version=1)

    def test_replaced_partial_cancelled_and_old_context_responses_cannot_be_accepted(self):
        run = runtime_snapshot(received_input_seq=1)
        step = model_step(status="requesting", current_attempt_id="attempt_demo")
        done = attempt(status="completed", response_complete=True, response_ref="response_demo")
        self.assertEqual(validate_model_acceptance({**run, "pause_status": "paused"}, step, done, expected_step_version=1), "accept")
        for old in (attempt(status="failed"), {**done, "id": "old_attempt"}, {**done, "model_step_id": "other_step"}):
            with self.subTest(attempt=old), self.assertRaises(ContractError):
                validate_model_acceptance(run, step, old, expected_step_version=1)
        for state in ("recovering", "cancelling", "failed", "succeeded", "cancelled"):
            with self.subTest(state=state), self.assertRaises(ContractError):
                validate_model_acceptance({**run, "status": state}, step, done, expected_step_version=1)
        with self.assertRaisesRegex(ContractError, "INPUTS_PENDING"):
            validate_model_acceptance({**run, "received_input_seq": 2}, step, done, expected_step_version=1)
        with self.assertRaisesRegex(ContractError, "MODEL_CONTEXT_SUPERSEDED"):
            validate_model_acceptance({**run, "received_input_seq": 2, "applied_input_seq": 2, "context_revision": 2}, step, done, expected_step_version=1)

    def test_question_publication_uses_server_time_and_checkpoint_binding(self):
        run = runtime_snapshot(received_input_seq=1, blocking_question_id="question_demo")
        validate_question_publication(run, question(), question_evidence(), expected_question_version=1, server_now=NOW)
        expired = question(expires_at="2026-12-05T02:00:00Z", expiry_action="replan")
        with self.assertRaisesRegex(ContractError, "QUESTION_EXPIRED"):
            validate_question_publication(run, expired, question_evidence(), expected_question_version=1, server_now=NOW)
        future = question(expires_at="2026-12-05T10:00:01+08:00", expiry_action="replan")
        validate_question_publication(run, future, question_evidence(), expected_question_version=1, server_now=NOW)
        with self.assertRaisesRegex(ContractError, "SERVER_TIME_REQUIRED"):
            validate_question_publication(run, question(), question_evidence(), expected_question_version=1, server_now=NOW.replace(tzinfo=None))

    def test_question_publication_rejects_stale_context_and_wait_identity(self):
        run = runtime_snapshot(received_input_seq=1, blocking_question_id="question_demo")
        for updates in ({"received_input_seq": 2}, {"blocking_question_id": "other_question"}, {"status": "recovering"}):
            with self.subTest(run=updates), self.assertRaises(ContractError):
                validate_question_publication({**run, **updates}, question(), question_evidence(), expected_question_version=1, server_now=NOW)
        for updates in ({"question_id": "other_question"}, {"question_revision": 2}, {"graph_thread_id": "other_thread"}):
            with self.subTest(evidence=updates), self.assertRaises(ContractError):
                validate_question_publication(run, question(), question_evidence(**updates), expected_question_version=1, server_now=NOW)

    def test_question_publication_rejects_unanswerable_generated_questions(self):
        run = runtime_snapshot(received_input_seq=1, blocking_question_id="question_demo")
        schemas = [
            {
                "type": "object", "additionalProperties": False, "required": ["count"],
                "properties": {"count": {"type": "integer", "title": "Count", "minimum": 0.1, "maximum": 0.9}},
            },
            {
                "type": "object", "additionalProperties": False, "required": [f"f{i}" for i in range(16)],
                "properties": {f"f{i}": {"type": "string", "title": "Text", "minLength": 8192, "maxLength": 8192} for i in range(16)},
            },
        ]
        for schema, code in zip(schemas, ("QUESTION_UNANSWERABLE", "QUESTION_ANSWER_TOO_LARGE")):
            with self.subTest(code=code), self.assertRaises(ContractError) as error:
                validate_question_publication(run, question(response_schema=schema), question_evidence(), expected_question_version=1, server_now=NOW)
            self.assertEqual(error.exception.code, code)

    def test_raw_artifact_and_projection_are_distinct(self):
        raw = {"id": "raw", "run_id": "run_demo", "content_hash": "a" * 64, "size": 10, "classification": "restricted_raw", "source_artifact_id": None, "projection_rule_version": None}
        projection = {"id": "projection", "run_id": "run_demo", "content_hash": "b" * 64, "size": 8, "classification": "redacted_projection", "source_artifact_id": "raw", "projection_rule_version": 1}
        validate_artifact_projection(raw, projection)
        with self.assertRaisesRegex(ContractError, "ARTIFACT_PROJECTION_CONFLICT"):
            validate_artifact_projection(raw, {**projection, "source_artifact_id": "other"})
        for value in ({**projection, "id": "raw"}, {**projection, "run_id": "other_run"}):
            with self.subTest(projection=value), self.assertRaisesRegex(ContractError, "ARTIFACT_PROJECTION_CONFLICT"):
                validate_artifact_projection(raw, value)
        with self.assertRaises(ContractError):
            validate_artifact_projection({**raw, "security_class": "restricted_raw"}, projection)

    def test_v1_nonterminal_is_recovery_only_and_terminal_is_read_only(self):
        v1 = {
            "id": "run_demo", "session_id": "session_demo", "workspace_id": "workspace_demo", "status": "running", "version": 1,
            "execution_mode": "controlled_local", "pause_status": "active", "pause_generation": 0, "received_input_seq": 0,
            "applied_input_seq": 0, "context_revision": 0, "blocking_approval_id": None, "blocking_question_id": None,
            "last_event_seq": 0, "validation_status": "not_run", "retry_of_run_id": None, "created_at": "2026-12-05T02:00:00Z", "finished_at": None,
        }
        for state in ("queued", "running", "recovering", "recovery_required", "cancelling", "waiting_input", "waiting_approval"):
            record = {**v1, "status": state}
            if state == "waiting_input":
                record["blocking_question_id"] = "question_demo"
            if state == "waiting_approval":
                record["blocking_approval_id"] = "approval_demo"
            with self.subTest(state=state):
                self.assertEqual(preflight_v1_run(record), "recovery_required")
        for state in ("succeeded", "failed", "cancelled"):
            terminal = {**v1, "status": state, "finished_at": "2026-12-05T02:01:00Z", "result_message_id": "message_demo"}
            with self.subTest(state=state):
                self.assertEqual(preflight_v1_run(terminal), "read_only")
        with self.assertRaises(ContractError):
            preflight_v1_run({**v1, "execution_epoch": 1})

    def test_snapshot_guards_do_not_claim_db_race_protection(self):
        with self.assertRaisesRegex(ContractError, "INPUT_WATERMARK_CONFLICT"):
            validate_runtime_snapshot(runtime_snapshot(applied_input_seq=3))

    def test_helpers_preserve_inputs_and_redact_invalid_record_values(self):
        run, batch, checkpoint = runtime_snapshot(), input_application(), checkpoint_evidence()
        originals = copy.deepcopy((run, batch, checkpoint))
        validate_input_confirmation(run, batch, checkpoint, execution_epoch=1, expected_checkpoint_ref="checkpoint_demo")
        self.assertEqual((run, batch, checkpoint), originals)
        secret = "private-value-never-echo"
        with self.assertRaises(ContractError) as error:
            validate_runtime_snapshot({**run, "unexpected": secret})
        self.assertNotIn(secret, str(error.exception))


if __name__ == "__main__":
    unittest.main()
