"""Ordered user input and stopped-checkpoint application in the business ledger."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import hashlib
import sqlite3
from typing import Any, Literal, cast
from uuid import uuid4

from contracts.questions import validate_answer, validate_question_publishability
from contracts.validation import loads, validate
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import QuestionProposal
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.human import HumanWaitService, _graph, _json
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import WaitEntry, WaitRequest
from devflow.agent.state.ports import AppliedInputs, GraphIdentity, GraphPosition, InputBatch, WaitBinding
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.run_limits import read_run_limits
from devflow.application.runs.projections import run_projection
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.tools.validation import canonical_bytes


_ACCEPTING = frozenset({'queued', 'running', 'waiting_approval', 'waiting_input', 'recovering', 'recovery_required'})
_TERMINAL = frozenset({'succeeded', 'failed', 'cancelled'})


def _input(row: sqlite3.Row) -> dict[str, Any]:
    payload = loads(row['payload'])
    result = {key: row[key] for key in ('id', 'run_id', 'input_seq', 'kind', 'message_id',
                                      'received_at', 'status', 'payload_hash')}
    if row['kind'] == 'guidance':
        result['text'] = payload['text']
    else:
        result.update(question_id=row['question_id'], question_revision=row['question_revision'],
                      disposition=payload['disposition'])
        if 'values' in payload:
            result['values'] = payload['values']
    if row['not_applied_reason'] is not None:
        result['not_applied_reason'] = row['not_applied_reason']
    validate('api.schema.json', result, 'InputEntry', version=2)
    return result


class InputService:
    """Receiving does not advance a graph, remove pause, or authorize a tool."""

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore,
                 human: HumanWaitService | None = None, *, max_pending: int = 128,
                 max_pending_bytes: int = 1048576) -> None:
        if type(max_pending) is not int or not 1 <= max_pending <= 1024:
            raise ValueError('Invalid pending input limit')
        if type(max_pending_bytes) is not int or not 65536 <= max_pending_bytes <= 16777216:
            raise ValueError('Invalid pending input byte limit')
        self.scheduler, self.store = scheduler, store
        self.database = scheduler.database
        self.human = human or HumanWaitService(scheduler, store)
        self.registry = SqliteArtifactRegistry(self.database)
        self.messages = MessageRepository(self.database)
        self.max_pending, self.max_pending_bytes = max_pending, max_pending_bytes

    def _run(self, tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute('SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r '
                         'JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?', (run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied('RUN_NOT_FOUND')
        return cast(sqlite3.Row, row)

    def _receive(self, tx: SqliteUnitOfWork, run: sqlite3.Row, payload: dict[str, Any], *,
                 question: sqlite3.Row | None = None) -> dict[str, Any]:
        """Caller validates a question and persists its unique intent in this UoW."""
        if run['status'] not in _ACCEPTING or run['cancel_requested_at'] is not None or run['stop_reason'] is not None:
            raise AdmissionDenied('RUN_NOT_ACCEPTING_INPUT')
        content = canonical_bytes(payload)
        if len(content) > 65536:
            raise AdmissionDenied('INPUT_TOO_LARGE')
        backlog = tx.execute("SELECT count(*),coalesce(sum(payload_bytes),0) FROM run_input_entries "
                             "WHERE run_id=? AND status='received'", (run['id'],)).fetchone()
        if backlog[0] >= self.max_pending or backlog[1] + len(content) > self.max_pending_bytes:
            raise AdmissionDenied('INPUT_BACKLOG_FULL')
        input_id, message_id = 'input_' + uuid4().hex, 'message_' + uuid4().hex
        seq, now = run['received_input_seq'] + 1, _stamp(self.scheduler.clock())
        kind = 'guidance' if question is None else 'answer'
        text = payload['text'] if question is None else content.decode('utf-8')
        text_hash = hashlib.sha256(text.encode('utf-8')).hexdigest()
        tx.execute('INSERT INTO run_input_entries (id,run_id,input_seq,kind,message_id,received_at,payload,'
                   'payload_hash,payload_bytes,message_text,message_hash,based_input_seq,context_revision,'
                   'question_id,question_revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (input_id, run['id'], seq, kind, message_id, now, content.decode('utf-8'),
                    hashlib.sha256(content).hexdigest(), len(content), text, text_hash,
                    run['applied_input_seq'], run['context_revision'],
                    None if question is None else question['id'], None if question is None else question['revision']))
        self.messages.create(tx, {'id': message_id, 'session_id': run['session_id'], 'run_id': run['id'],
            'role': 'user', 'status': 'final', 'version': 1, 'content': text, 'content_hash': text_hash,
            'content_offset': len(text), 'created_at': now, 'source_model_step_id': None,
            'source_attempt_id': None, 'source_input_entry_id': input_id, 'based_input_seq': run['applied_input_seq'],
            'context_revision': run['context_revision'], 'usage_class': 'process', 'superseded_reason': None})
        tx.execute('UPDATE runs SET received_input_seq=?,version=version+1 WHERE id=?', (seq, run['id']))
        tx.execute("INSERT INTO tool_call_input_invalidations (call_id,input_id,reason,recorded_at) "
                   "SELECT c.id,?,'superseded_by_input',? FROM tool_calls c WHERE c.run_id=? "
                   "AND c.status='planned' AND c.reservation_id IS NULL AND c.based_input_seq<? "
                   "AND NOT EXISTS (SELECT 1 FROM tool_call_input_invalidations i WHERE i.call_id=c.id)",
                   (input_id, now, run['id'], seq))
        invalidated = tx.execute('SELECT i.call_id,c.operation FROM tool_call_input_invalidations i '
                                 'JOIN tool_calls c ON c.id=i.call_id WHERE i.input_id=?', (input_id,)).fetchall()
        from devflow.runtime.patches import retire_patch_plan

        for call in invalidated:
            result = {'kind': 'input_superseded', 'call_id': call['call_id'], 'input_id': input_id,
                      'reason_code': 'superseded_by_input'}
            tx.execute("UPDATE tool_calls SET status='cancelled',result=?,finished_at=? WHERE id=? "
                       "AND status='planned' AND reservation_id IS NULL", (_json(result), now, call['call_id']))
            if call['operation'] == 'apply_patch':
                retire_patch_plan(tx, call['call_id'], now=now)
        # input.received makes consumers refresh the committed cancelled-call
        # projection; no adapter output or artifact is fabricated for this fact.
        _event(tx, run['id'], 'input.received', {'input_id': input_id, 'input_seq': seq,
                                               'kind': kind, 'status': 'received'}, now)
        return _input(tx.execute('SELECT * FROM run_input_entries WHERE id=?', (input_id,)).fetchone())

    def guidance(self, run_id: str, request: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return self._guidance(run_id, request, idempotency_key=idempotency_key)

    def _guidance(self, run_id: str, request: dict[str, Any], *, idempotency_key: str,
                  admit: Callable[[SqliteUnitOfWork], None] | None = None) -> dict[str, Any]:
        validate('common.schema.json', run_id, 'Id', version=2)
        validate('api.schema.json', request, 'GuidanceRequest', version=2)
        scope = 'input:' + run_id
        with self.database.transaction() as tx:
            run = self._run(tx, run_id)
            receipt = tx.find_receipt(scope, idempotency_key, request)
            if receipt is not None:
                return cast(dict[str, Any], receipt.response_body)
            if admit is not None:
                admit(tx)
            entry = self._receive(tx, run, request)
            if run['blocking_approval_id'] is not None or run['blocking_question_id'] is not None:
                identity = GraphIdentity(run_id, run['graph_thread_id'], run['execution_epoch'],
                                         run['graph_version'], run['state_schema_version'])
                for kind, column, table in (('approval', 'blocking_approval_id', 'approvals'),
                                            ('question', 'blocking_question_id', 'questions')):
                    if run[column] is not None:
                        wait = tx.execute(f'SELECT revision FROM {table} WHERE id=?', (run[column],)).fetchone()
                        if wait is None:
                            raise AdmissionDenied('WAIT_BINDING_CONFLICT')
                        binding = WaitBinding(cast(Literal['approval', 'question'], kind), run[column], wait['revision'])
                        ledger = self.human if kind == 'approval' else QuestionWaitService(self.scheduler, self.store)
                        row = ledger._approval(tx, identity, binding)
                        ledger._invalidate(tx, identity, row, 'CONTEXT_SUPERSEDED')
            run = self._run(tx, run_id)
            response = {'input': entry, 'run': run_projection(run, loads(run['config_snapshot']))}
            validate('api.schema.json', response, 'InputResponse', version=2)
            tx.store_receipt(scope, idempotency_key, request, 200, response, _stamp(self.scheduler.clock()))
            tx.commit()
            return response

    def list(self, run_id: str, *, after_input_seq: int = 0, limit: int = 50) -> dict[str, Any]:
        if type(after_input_seq) is not int or after_input_seq < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid input page bounds')
        with self.database.transaction() as tx:
            run = self._run(tx, run_id)
            rows = tx.execute('SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? '
                              'ORDER BY input_seq LIMIT ?', (run_id, after_input_seq, limit + 1)).fetchall()
            items = [_input(row) for row in rows[:limit]]
            result = {'items': items, 'next_after_input_seq': items[-1]['input_seq'] if len(rows) > limit else None,
                      **{key: run[key] for key in ('received_input_seq', 'applied_input_seq', 'context_revision')}}
            validate('api.schema.json', result, 'InputPage', version=2)
            return result

    @staticmethod
    def _batch(row: sqlite3.Row) -> InputBatch:
        return cast(InputBatch, decode_graph_document(row['batch'].encode(), expected_type=InputBatch))

    def _can_apply(self, tx: SqliteUnitOfWork, identity: GraphIdentity, expected: GraphPosition) -> sqlite3.Row:
        self.scheduler._ready()
        self.scheduler._admit(tx, identity)
        run = self.human._run(tx, identity)
        self.human._parked(tx, identity, expected)
        if run['blocking_approval_id'] is not None or run['blocking_question_id'] is not None or expected.waits:
            raise AdmissionDenied('INPUT_WAIT_CONSUMPTION_REQUIRED')
        if expected.kind != 'boundary' or expected.next_nodes != ('input_sync',):
            raise AdmissionDenied('INPUT_SYNC_BOUNDARY_REQUIRED')
        if tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status IN ('reserved','unknown')",
                      (identity.run_id,)).fetchone():
            raise AdmissionDenied('GRAPH_SEGMENT_UNSETTLED')
        return run

    def prepare_application(self, identity: GraphIdentity, expected: GraphPosition) -> InputBatch | None:
        with self.database.transaction() as tx:
            run = self._can_apply(tx, identity, expected)
            prior = tx.execute("SELECT * FROM input_applications WHERE run_id=? AND status='prepared'", (identity.run_id,)).fetchone()
            if prior is not None:
                if prior['execution_epoch'] != identity.execution_epoch or prior['origin'] != _graph(expected):
                    raise AdmissionDenied('INPUT_BATCH_CONFLICT')
                return self._batch(prior)
            rows = tx.execute("SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? AND status='received' "
                              'ORDER BY input_seq', (identity.run_id, run['applied_input_seq'])).fetchall()
            if not rows:
                if run['received_input_seq'] != run['applied_input_seq']:
                    raise AdmissionDenied('INPUT_PREFIX_UNVERIFIED')
                return None
            ids = tuple(row['id'] for row in rows)
            if tuple(row['input_seq'] for row in rows) != tuple(range(run['applied_input_seq'] + 1, run['received_input_seq'] + 1)):
                raise AdmissionDenied('INPUT_PREFIX_UNVERIFIED')
            entries = [_input(row) for row in rows]
            expected_seq, previous_revision, to_seq = run['applied_input_seq'], run['context_revision'], rows[-1]['input_seq']
        record = self.store.publish_raw(identity.run_id, canonical_bytes({'inputs': entries}))
        batch = InputBatch('batch_' + uuid4().hex, identity.execution_epoch, expected_seq, expected_seq + 1,
                           to_seq, previous_revision, previous_revision + 1, ids,
                           hashlib.sha256(canonical_bytes(list(ids))).hexdigest(), record.reference.artifact_id)
        with self.database.transaction() as tx:
            run = self._can_apply(tx, identity, expected)
            prior = tx.execute("SELECT * FROM input_applications WHERE run_id=? AND status='prepared'", (identity.run_id,)).fetchone()
            if prior is not None:
                if prior['execution_epoch'] != identity.execution_epoch or prior['origin'] != _graph(expected):
                    raise AdmissionDenied('INPUT_BATCH_CONFLICT')
                return self._batch(prior)
            if (run['applied_input_seq'], run['context_revision']) != (expected_seq, previous_revision):
                raise AdmissionDenied('INPUT_WATERMARK_CONFLICT')
            now = _stamp(self.scheduler.clock())
            self.registry.register(tx, record, kind='input_application', created_at=now)
            tx.execute('INSERT INTO input_applications (id,run_id,execution_epoch,expected_applied_input_seq,'
                       'from_seq,to_seq,previous_context_revision,context_revision,input_ids,input_ids_hash,inputs_ref,'
                       "origin,batch,status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)",
                       (batch.batch_id, identity.run_id, batch.execution_epoch, expected_seq, batch.from_seq, to_seq,
                        previous_revision, batch.context_revision, _json(list(ids)), batch.input_ids_hash,
                        batch.inputs_ref, _graph(expected), _graph(batch), now))
            tx.commit()
            return batch

    def reserve_application(self, tx: SqliteUnitOfWork, identity: GraphIdentity, batch: InputBatch,
                            expected: GraphPosition, segment_id: str) -> None:
        with tx._operation():
            run = self._can_apply(tx, identity, expected)
            row = tx.execute('SELECT * FROM input_applications WHERE id=? AND run_id=?',
                             (batch.batch_id, identity.run_id)).fetchone()
            if row is None or self._batch(row) != batch or row['status'] != 'prepared' or row['origin'] != _graph(expected):
                raise AdmissionDenied('INPUT_BATCH_CONFLICT')
            if row['dispatch_segment_id'] is not None:
                raise AdmissionDenied('INPUT_BATCH_ALREADY_DISPATCHED')
            if (run['execution_epoch'], run['applied_input_seq'], run['context_revision']) != (
                    batch.execution_epoch, batch.expected_applied_input_seq, batch.previous_context_revision):
                raise AdmissionDenied('INPUT_WATERMARK_CONFLICT')
            tx.execute('UPDATE input_applications SET dispatch_segment_id=? WHERE id=?', (segment_id, batch.batch_id))

    def confirm_application(self, identity: GraphIdentity, applied: AppliedInputs, segment_id: str) -> None:
        encode_graph_document(applied)
        with self.database.transaction() as tx:
            run = self.human._run(tx, identity)
            batch = applied.batch
            row = tx.execute('SELECT * FROM input_applications WHERE id=? AND run_id=?',
                             (batch.batch_id, identity.run_id)).fetchone()
            if row is None or self._batch(row) != batch or batch.execution_epoch != identity.execution_epoch:
                raise AdmissionDenied('INPUT_BATCH_CONFLICT')
            if row['status'] == 'confirmed':
                if row['dispatch_segment_id'] != segment_id or row['evidence'] != _graph(applied):
                    raise AdmissionDenied('INPUT_CONFIRMATION_CONFLICT')
                return
            if row['status'] != 'prepared' or run['status'] in _TERMINAL:
                raise AdmissionDenied('INPUT_APPLICATION_CLOSED')
            segment = self.human._parked(tx, identity, applied.position, segment_id)
            if (not applied.checkpoint_saved or segment['operation'] != 'apply_inputs'
                    or row['dispatch_segment_id'] != segment_id or applied.position.waits):
                raise AdmissionDenied('INPUT_CHECKPOINT_UNVERIFIED')
            request = loads(segment['request'])
            if request.get('batch') != loads(_graph(batch)) or request.get('expected') != loads(row['origin']):
                raise AdmissionDenied('INPUT_CHECKPOINT_UNVERIFIED')
            if (run['applied_input_seq'], run['context_revision']) != (
                    batch.expected_applied_input_seq, batch.previous_context_revision):
                raise AdmissionDenied('INPUT_WATERMARK_CONFLICT')
            rows = tx.execute('SELECT * FROM run_input_entries WHERE run_id=? AND input_seq BETWEEN ? AND ? ORDER BY input_seq',
                              (identity.run_id, batch.from_seq, batch.to_seq)).fetchall()
            if tuple(row['id'] for row in rows) != batch.input_ids or any(row['status'] != 'received' for row in rows):
                raise AdmissionDenied('INPUT_PREFIX_UNVERIFIED')
            now = _stamp(self.scheduler.clock())
            tx.execute("UPDATE input_applications SET status='confirmed',evidence=?,confirmed_at=? WHERE id=?",
                       (_graph(applied), now, batch.batch_id))
            tx.execute("UPDATE run_input_entries SET status='applied' WHERE run_id=? AND input_seq BETWEEN ? AND ?",
                       (identity.run_id, batch.from_seq, batch.to_seq))
            tx.execute('UPDATE runs SET applied_input_seq=?,context_revision=?,version=version+1 WHERE id=?',
                       (batch.to_seq, batch.context_revision, identity.run_id))
            _event(tx, identity.run_id, 'input.applied', {'batch_id': batch.batch_id, 'from_seq': batch.from_seq,
                'to_seq': batch.to_seq, 'previous_context_revision': batch.previous_context_revision,
                'context_revision': batch.context_revision, 'status': 'applied'}, now)
            tx.commit()

    def check_advance(self, tx: SqliteUnitOfWork, identity: GraphIdentity, expected: GraphPosition) -> None:
        self.human._run(tx, identity)
        self.human._parked(tx, identity, expected)
        if tx.execute("SELECT 1 FROM input_applications WHERE run_id=? AND status='prepared'",
                      (identity.run_id,)).fetchone():
            raise AdmissionDenied('INPUT_CONFIRMATION_REQUIRED')

    async def require_confirmed_inputs(self, identity: GraphIdentity, cursor: dict[str, int],
                                       batch: dict[str, Any] | None) -> Literal['ready', 'pending', 'paused', 'stopping', 'recovery_required']:
        with self.database.transaction() as tx:
            run = self.human._run(tx, identity)
            if run['status'] in ('recovering', 'recovery_required'):
                return 'recovery_required'
            if run['status'] in _TERMINAL or run['status'] == 'cancelling' or run['cancel_requested_at'] or run['stop_reason']:
                return 'stopping'
            if (any(type(value) is not int for value in cursor.values())
                    or cursor != {'applied_input_seq': run['applied_input_seq'], 'context_revision': run['context_revision']}
                    or (run['applied_input_seq'] > 0 and batch is None)):
                raise AdmissionDenied('INPUT_WATERMARK_UNCONFIRMED')
            if batch is not None:
                try:
                    supplied = InputBatch(**batch)
                    encoded = _graph(supplied)
                except (TypeError, ValueError):
                    raise AdmissionDenied('INPUT_WATERMARK_UNCONFIRMED') from None
                row = tx.execute("SELECT batch FROM input_applications WHERE id=? AND run_id=? AND status='confirmed'",
                                 (batch.get('batch_id'), identity.run_id)).fetchone()
                if (row is None or row['batch'] != encoded
                        or (supplied.execution_epoch, supplied.to_seq, supplied.context_revision) != (
                            identity.execution_epoch, run['applied_input_seq'], run['context_revision'])):
                    raise AdmissionDenied('INPUT_WATERMARK_UNCONFIRMED')
            if run['pause_status'] != 'active':
                return 'paused'
            return 'pending' if run['received_input_seq'] != run['applied_input_seq'] else 'ready'


class QuestionWaitService(HumanWaitService):
    """Question semantics over the same entry/consumption evidence protocol."""

    wait_kind: Literal['approval', 'question'] = 'question'
    wait_table = 'questions'
    intent_table = 'question_resume_intents'
    intent_column = 'question_id'
    slot_column = 'blocking_question_id'

    def stage_question(self, identity: GraphIdentity, *, request_id: str, question_key: str,
                       prompt: str, response_schema: dict[str, Any], allow_skip: bool,
                       based_input_seq: int, context_revision: int, expires_at: str | None = None,
                       expiry_action: Literal['replan', 'fail_run'] | None = None,
                       source: QuestionProposal | None = None) -> WaitRequest:
        for value in (request_id, question_key):
            validate('common.schema.json', value, 'Id', version=2)
        if any(type(value) is not int for value in (based_input_seq, context_revision)):
            raise ValueError('Question basis requires integer counters')
        question = {'question_id': request_id, 'run_id': identity.run_id, 'question_key': question_key,
                    'question_revision': 1, 'version': 1, 'status': 'preparing', 'prompt': prompt,
                    'response_schema': response_schema, 'allow_skip': allow_skip,
                    'based_input_seq': based_input_seq, 'context_revision': context_revision}
        if expires_at is not None or expiry_action is not None:
            question.update(expires_at=expires_at, expiry_action=expiry_action)
        validate_question_publishability(question)
        proposal = {'identity': asdict(identity), 'request_id': request_id, 'question': question}
        source_document = None
        if source is not None:
            with self.database.snapshot() as connection:
                candidate = connection.execute('SELECT decision FROM role_candidates WHERE model_step_id=? AND run_id=?',
                    (source.source.model_step_id, identity.run_id)).fetchone()
            if candidate is None or decode_agent_document(candidate['decision'].encode(), expected_type=QuestionProposal) != source:
                raise AdmissionDenied('ROLE_CANDIDATE_BINDING_MISMATCH')
            source_document = candidate['decision']
        if source_document is not None:
            proposal['source'] = loads(source_document)
        elif self.question_source_check is not None:
            raise AdmissionDenied('QUESTION_SOURCE_REQUIRED')
        binding_hash = request_digest(proposal)
        with self.database.snapshot() as connection:
            prior = connection.execute('SELECT * FROM question_proposals WHERE request_id=?', (request_id,)).fetchone()
            if prior is not None:
                if prior['binding_hash'] != binding_hash:
                    raise IdempotencyConflict('Question request binds a different immutable proposal')
                return WaitRequest(**loads(prior['request']))
        record = self.store.publish_raw(identity.run_id, canonical_bytes(proposal))
        request = WaitRequest(request_id, 'question', record.reference.artifact_id, based_input_seq, context_revision)
        with self.database.transaction() as tx:
            self.scheduler._ready()
            self.scheduler._admit(tx, identity)
            run = self._run(tx, identity)
            if (run['received_input_seq'], run['applied_input_seq'], run['context_revision']) != (
                    based_input_seq, based_input_seq, context_revision):
                raise AdmissionDenied('CONTEXT_SUPERSEDED')
            if expires_at is not None and self.scheduler.clock() >= datetime.fromisoformat(expires_at.replace('Z', '+00:00')):
                raise AdmissionDenied('QUESTION_EXPIRED')
            if source is not None:
                self._check_candidate(tx, identity, source, question)
            prior = tx.execute('SELECT * FROM question_proposals WHERE request_id=?', (request_id,)).fetchone()
            if prior is not None:
                if prior['binding_hash'] != binding_hash:
                    raise IdempotencyConflict('Question request binds a different immutable proposal')
                return WaitRequest(**loads(prior['request']))
            now = _stamp(self.scheduler.clock())
            self.registry.register(tx, record, kind='question_proposal', created_at=now)
            tx.execute('INSERT INTO question_proposals VALUES (?,?,?,?,?,?,?,?,?)',
                       (request_id, identity.run_id, identity.execution_epoch, question_key, request.proposal_ref,
                        _json(asdict(request)), _json(question), binding_hash, now))
            if source is not None:
                tx.execute('INSERT INTO question_candidate_sources VALUES (?,?,?)',
                           (request_id, source.source.model_step_id, source_document))
            tx.commit()
        return request

    def _approval(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding) -> sqlite3.Row:
        self._run(tx, identity)
        row = tx.execute('SELECT q.*,p.question,p.request,p.binding_hash FROM questions q '
                         'JOIN question_proposals p USING(request_id) WHERE q.id=?', (binding.wait_id,)).fetchone()
        if row is None or binding.kind != 'question' or (row['run_id'], row['execution_epoch'], row['revision']) != (
                identity.run_id, identity.execution_epoch, binding.revision):
            raise AdmissionDenied('WAIT_BINDING_CONFLICT')
        return cast(sqlite3.Row, row)

    def _check_candidate(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                         source: QuestionProposal, question: dict[str, Any]) -> None:
        if self.question_source_check is None:
            raise AdmissionDenied('QUESTION_SOURCE_VERIFIER_REQUIRED')
        self.question_source_check(tx, identity, source, question)

    def _source(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row) -> None:
        source = tx.execute('SELECT decision FROM question_candidate_sources WHERE request_id=?',
                            (row['request_id'],)).fetchone()
        if source is not None:
            decision = decode_agent_document(source['decision'].encode(), expected_type=QuestionProposal)
            self._check_candidate(tx, identity, decision, loads(row['question']))
        elif self.question_source_check is not None:
            raise AdmissionDenied('QUESTION_SOURCE_REQUIRED')

    def _reason(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                run: sqlite3.Row, row: sqlite3.Row) -> str | None:
        if row['status'] in ('answered', 'skipped'):
            return None
        if run['cancel_requested_at'] is not None or run['stop_reason'] is not None or run['status'] == 'cancelling':
            return 'RUN_STOPPING'
        now = self.scheduler.clock()
        if read_run_limits(tx, identity.run_id).deadline_exceeded(now):
            return 'RUN_DEADLINE_EXCEEDED'
        question = loads(row['question'])
        if 'expires_at' in question and now >= datetime.fromisoformat(question['expires_at'].replace('Z', '+00:00')):
            return 'QUESTION_EXPIRED'
        request = loads(row['request'])
        if (run['received_input_seq'], run['applied_input_seq'], run['context_revision']) != (
                request['based_input_seq'], request['based_input_seq'], request['context_revision']):
            return 'CONTEXT_SUPERSEDED'
        try:
            self._source(tx, identity, row)
        except AdmissionDenied as error:
            return error.code
        return None

    async def prepare_wait(self, identity: GraphIdentity, request: WaitRequest) -> WaitBinding:
        if request.kind != 'question':
            raise AdmissionDenied('WAIT_BINDING_CONFLICT')
        with self.database.transaction() as tx:
            self.scheduler._ready()
            run = self._run(tx, identity)
            proposal = tx.execute('SELECT * FROM question_proposals WHERE request_id=? AND run_id=? AND execution_epoch=?',
                                  (request.request_id, identity.run_id, identity.execution_epoch)).fetchone()
            if proposal is None or proposal['request'] != _json(asdict(request)):
                raise AdmissionDenied('QUESTION_PROPOSAL_REQUIRED')
            prior = tx.execute('SELECT id,revision FROM questions WHERE request_id=?', (request.request_id,)).fetchone()
            if prior is not None:
                return WaitBinding('question', prior['id'], prior['revision'])
            if run['blocking_approval_id'] is not None or run['blocking_question_id'] is not None:
                raise AdmissionDenied('RUN_WAIT_SLOT_OCCUPIED')
            self.scheduler._admit(tx, identity)
            question = loads(proposal['question'])
            validate_question_publishability(question)
            if (run['received_input_seq'], run['applied_input_seq'], run['context_revision']) != (
                    request.based_input_seq, request.based_input_seq, request.context_revision):
                raise AdmissionDenied('CONTEXT_SUPERSEDED')
            self._source(tx, identity, proposal)
            revision = tx.execute('SELECT coalesce(max(revision),0)+1 FROM questions WHERE run_id=? AND question_key=?',
                                  (identity.run_id, proposal['question_key'])).fetchone()[0]
            wait_id = 'question_' + uuid4().hex
            tx.execute('INSERT INTO questions (id,request_id,run_id,execution_epoch,question_key,revision,status,created_at) '
                       "VALUES (?,?,?,?,?,?,'preparing',?)", (wait_id, request.request_id, identity.run_id,
                        identity.execution_epoch, proposal['question_key'], revision, _stamp(self.scheduler.clock())))
            tx.execute('UPDATE runs SET blocking_question_id=?,version=version+1 WHERE id=?', (wait_id, identity.run_id))
            binding = WaitBinding('question', wait_id, revision)
            row = self._approval(tx, identity, binding)
            reason = self._reason(tx, identity, run, row)
            if reason:
                self._invalidate(tx, identity, row, reason)
            tx.commit()
            return binding

    @staticmethod
    def _entry(row: sqlite3.Row) -> WaitEntry:
        return WaitEntry(WaitBinding('question', row['id'], row['revision']), row['entry_dispatch_id'],
                         row['entry_outcome'], row['entry_dispatch_id'])

    def _projection(self, row: sqlite3.Row) -> dict[str, Any]:
        document = cast(dict[str, Any], loads(row['question']))
        document.update(question_id=row['id'], question_revision=row['revision'], version=row['version'], status=row['status'])
        if row['answer_input_id'] is not None:
            document['answer_input_id'] = row['answer_input_id']
        if row['status'] == 'withdrawn':
            document['withdrawal_reason'] = row['invalidation_reason']
        validate('question.schema.json', document, 'QuestionRequest')
        return document

    def _running(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        run = self._run(tx, identity)
        if run['status'] == 'waiting_input':
            tx.execute("UPDATE runs SET status='running',version=version+1 WHERE id=?", (identity.run_id,))
            _event(tx, identity.run_id, 'run.status_changed', {'from': 'waiting_input', 'to': 'running'},
                   _stamp(self.scheduler.clock()))

    def _invalidate(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row, reason: str) -> None:
        if row['status'] in ('answered', 'skipped'):
            return
        question = loads(row['question'])
        if row['status'] in ('preparing', 'pending'):
            status = 'expired' if reason == 'QUESTION_EXPIRED' else 'withdrawn'
            now = _stamp(self.scheduler.clock())
            tx.execute('UPDATE questions SET status=?,invalidation_reason=?,version=version+1 WHERE id=?',
                       (status, reason, row['id']))
            tx.execute('UPDATE runs SET version=version+1 WHERE id=?', (identity.run_id,))
            payload = {'question_id': row['id'], 'question_revision': row['revision'],
                       'version': row['version'] + 1, 'status': status}
            payload.update({'expiry_action': question['expiry_action']} if status == 'expired' else {'reason': reason})
            _event(tx, identity.run_id, 'question.' + status, payload, now)
        fail = reason in ('RUN_DEADLINE_EXCEEDED', 'RUN_STOPPING') or (
            reason == 'QUESTION_EXPIRED' and question['expiry_action'] == 'fail_run')
        if fail:
            code = 'QUESTION_EXPIRED' if reason == 'QUESTION_EXPIRED' else reason
            tx.execute('UPDATE runs SET stop_reason=coalesce(stop_reason,?),version=version+1 WHERE id=?',
                       (code, identity.run_id))
        elif row['wait_position'] is not None and not row['settled']:
            self._intent(tx, row, 'withdraw', {'reason': reason})
            self._running(tx, identity)

    def _publish_wait(self, tx: SqliteUnitOfWork, identity: GraphIdentity, binding: WaitBinding,
                      row: sqlite3.Row, run: sqlite3.Row) -> None:
        if run['status'] != 'running':
            raise AdmissionDenied('WAIT_RUN_STATE_CONFLICT')
        validate_question_publishability(self._projection(row))
        tx.execute("UPDATE questions SET status='pending',version=version+1 WHERE id=?", (binding.wait_id,))
        tx.execute("UPDATE runs SET status='waiting_input',version=version+1 WHERE id=?", (identity.run_id,))
        now = _stamp(self.scheduler.clock())
        _event(tx, identity.run_id, 'question.requested', self._projection(self._approval(tx, identity, binding)), now)
        _event(tx, identity.run_id, 'run.status_changed', {'from': 'running', 'to': 'waiting_input',
                                                          'question_id': binding.wait_id}, now)

    def answer(self, identity: GraphIdentity, binding: WaitBinding, request: dict[str, Any], *,
               idempotency_key: str) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return self._answer(identity, binding, request, idempotency_key=idempotency_key)

    def _answer(self, identity: GraphIdentity, binding: WaitBinding, request: dict[str, Any], *,
                idempotency_key: str, admit: Callable[[SqliteUnitOfWork], None] | None = None) -> dict[str, Any]:
        validate('question.schema.json', request, 'AnswerCommand')
        if any(type(request[key]) is not int for key in ('question_revision', 'expected_question_version')):
            raise ValueError('Answer counters must be integers')
        scope = 'question:' + binding.wait_id
        with self.database.transaction() as tx:
            self._receipt_binding(tx, identity, binding)
            prior = tx.find_receipt(scope, idempotency_key, request)
            if prior is not None:
                if prior.response_status != 200:
                    raise AdmissionDenied(cast(str, prior.response_body['error_code']))
                return cast(dict[str, Any], prior.response_body)
            if admit is not None:
                admit(tx)
            row = self._approval(tx, identity, binding)
            run = self._run(tx, identity)
            if run['status'] != 'waiting_input' or row['status'] != 'pending' or row['wait_position'] is None:
                raise AdmissionDenied('QUESTION_NOT_PENDING')
            if (request['question_revision'], request['expected_question_version']) != (row['revision'], row['version']):
                raise AdmissionDenied('QUESTION_VERSION_CONFLICT')
            now = self.scheduler.clock()
            reason = self._reason(tx, identity, run, row)
            if reason:
                self._invalidate(tx, identity, row, reason)
                tx.store_receipt(scope, idempotency_key, request, 409, {'error_code': reason}, _stamp(now))
                tx.commit()
                raise AdmissionDenied(reason)
            validate_answer(self._projection(row), request, run['status'], now=now)
            entry = InputService(self.scheduler, self.store, self)._receive(tx, run, request, question=row)
            status = 'answered' if request['disposition'] == 'submitted' else 'skipped'
            tx.execute('UPDATE questions SET status=?,answer_input_id=?,version=version+1 WHERE id=?',
                       (status, entry['id'], binding.wait_id))
            intent_id = self._intent(tx, row, 'answer', {'input_id': entry['id'], 'input_seq': entry['input_seq'],
                                                       'disposition': request['disposition']})
            self._running(tx, identity)
            _event(tx, identity.run_id, 'question.answered', {'question_id': binding.wait_id,
                'question_revision': binding.revision, 'version': row['version'] + 1, 'status': status,
                'disposition': request['disposition'], 'input_id': entry['id'], 'input_seq': entry['input_seq']}, _stamp(now))
            run = self._run(tx, identity)
            response = {'input': entry, 'run': run_projection(run, loads(run['config_snapshot'])), 'resume_intent_id': intent_id}
            validate('api.schema.json', response, 'InputResponse', version=2)
            tx.store_receipt(scope, idempotency_key, request, 200, response, _stamp(now))
            tx.commit()
            return response
