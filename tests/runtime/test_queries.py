"""Read snapshot and persisted cursor tests using actual business transactions."""

from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch

from contracts.api import validate_http_response
from contracts.validation import ContractError
from devflow.api.observation import ObservationApi, ObservationRequest
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import QueryError
from tests.support.run_queries import run_queries
from tests.integration.test_patch_gateway import PatchFixture
from tests.runtime.support import RuntimeFixture


class QueryTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.queries = run_queries(self.db)
        self.inputs = InputService(self.scheduler, self.store)

    def guidance(self, text, key):
        return self.inputs.guidance(self.run['id'], {'kind': 'guidance', 'text': text}, idempotency_key=key)

    def test_queued_snapshot_has_actual_trigger_and_zero_budget_without_allocating_account(self):
        snapshot = self.queries.snapshot(self.run['id'])
        validate_http_response('getRun', 200, snapshot, version=2)
        self.assertEqual(snapshot['run'], self.service.get(self.run['id']))
        self.assertEqual(snapshot['messages']['items'][0]['content'], 'Inspect workspace')
        self.assertEqual(snapshot['budget']['consumed']['model_attempts'], 0)
        self.assertEqual(snapshot['budget']['limits']['max_total_tokens'], 10000)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM budget_accounts').fetchone()[0], 0)

    def test_concurrent_input_commit_does_not_split_snapshot_or_lose_following_events(self):
        original = self.queries._inputs
        received = []

        def interleave(connection, run, after, limit):
            received.append(self.guidance('next', 'next'))
            return original(connection, run, after, limit)

        with patch.object(self.queries, '_inputs', side_effect=interleave):
            snapshot = self.queries.snapshot(self.run['id'])
        self.assertEqual(snapshot['run']['received_input_seq'], 0)
        self.assertEqual(snapshot['inputs']['items'], [])
        self.assertEqual(len(snapshot['messages']['items']), 1)
        events = self.queries.events(self.run['id'], after_seq=snapshot['run']['last_event_seq'])
        self.assertEqual([item['type'] for item in events.events], ['message.finalized', 'input.received'])
        current = self.queries.snapshot(self.run['id'])
        self.assertEqual(current['inputs']['items'], [received[0]['input']])
        self.assertEqual(current['messages']['items'][-1]['source_input_entry_id'], received[0]['input']['id'])

    def test_input_and_message_pages_have_stable_order_and_do_not_expose_raw_payloads(self):
        entries = [self.guidance(f'input {i}', str(i))['input'] for i in range(3)]
        snapshot = self.queries.snapshot(self.run['id'], limit=2)
        self.assertEqual(snapshot['inputs']['items'], entries[:2])
        self.assertEqual(snapshot['inputs']['next_after_input_seq'], 2)
        self.assertEqual(self.queries.inputs(self.run['id'], after_input_seq=2)['items'], entries[2:])
        messages = self.queries.messages(self.run['session_id'], cursor=snapshot['messages']['next_cursor'])
        self.assertEqual([item['source_input_entry_id'] for item in messages['items']], [entry['id'] for entry in entries[1:]])
        with self.assertRaisesRegex(QueryError, 'INVALID_INPUT_CURSOR'):
            self.queries.inputs(self.run['id'], after_input_seq=4)

    def test_event_cursor_validation_expiration_gaps_and_uncommitted_events(self):
        original = self.queries.events(self.run['id'])
        self.assertEqual(len(original.events), original.last_event_seq)
        with self.assertRaises(ContractError):
            self.queries.events(self.run['id'], last_event_id='another:1')
        with self.assertRaisesRegex(QueryError, 'INVALID_EVENT_CURSOR'):
            self.queries.events(self.run['id'], after_seq=original.last_event_seq + 1)
        with self.assertRaisesRegex(QueryError, 'INVALID_EVENT_CURSOR'):
            self.queries.events(self.run['id'], after_seq=1.0)
        with self.db.transaction() as tx:
            tx.execute('DELETE FROM run_events WHERE run_id=? AND seq=1', (self.run['id'],))
            self.assertEqual(self.queries.events(self.run['id']), original)
            tx.commit()
        with self.assertRaisesRegex(QueryError, 'EVENT_CURSOR_EXPIRED'):
            self.queries.events(self.run['id'], after_seq=0)
        self.assertEqual(self.queries.events(self.run['id'], after_seq=1).events, original.events[1:])
        self.guidance('next', 'next')
        with self.db.transaction() as tx:
            tx.execute('DELETE FROM run_events WHERE run_id=? AND seq=3', (self.run['id'],))
            tx.commit()
        with self.assertRaisesRegex(QueryError, 'EVENT_HISTORY_INCONSISTENT'):
            self.queries.events(self.run['id'], after_seq=1)

    def test_snapshot_uses_one_query_only_transaction(self):
        original = self.db.snapshot
        statements = []
        count = []

        @contextmanager
        def observe():
            count.append(1)
            with original() as connection:
                self.assertEqual(connection.execute('PRAGMA query_only').fetchone()[0], 1)
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(self.db, 'snapshot', observe):
            self.queries.snapshot(self.run['id'])
        self.assertEqual(len(count), 1)
        self.assertFalse(any(item.startswith(('INSERT', 'UPDATE', 'DELETE')) for item in statements))

    def test_missing_run_and_forged_snapshot_cursor_rejected(self):
        with self.assertRaisesRegex(QueryError, 'RUN_NOT_FOUND'):
            self.queries.snapshot('absent')
        for cursor in ('forged', '', '='):
            with self.subTest(cursor=cursor), self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
                self.queries.snapshot(self.run['id'], tools_cursor=cursor)

    def test_legal_multibyte_history_has_byte_bounded_default_pages(self):
        self.inputs = InputService(self.scheduler, self.store, max_pending_bytes=16777216)
        entries = [self.guidance('\U0001f600' * 16000, str(index))['input'] for index in range(34)]
        body = ObservationApi(self.queries).response(ObservationRequest('getRun', self.run['id'], {}))
        self.assertLess(len(body), 4 * 1024 * 1024)
        import json
        snapshot = json.loads(body)
        self.assertLess(len(snapshot['inputs']['items']), 34)
        collected = list(snapshot['inputs']['items'])
        after = snapshot['inputs']['next_after_input_seq']
        while after is not None:
            page = self.queries.inputs(self.run['id'], after_input_seq=after)
            collected.extend(page['items'])
            after = page['next_after_input_seq']
        self.assertEqual(collected, entries)
        messages = list(snapshot['messages']['items'])
        cursor = snapshot['messages']['next_cursor']
        while cursor is not None:
            page = self.queries.messages(self.run['session_id'], cursor=cursor)
            messages.extend(page['items'])
            cursor = page['next_cursor']
        self.assertEqual(len(messages), 35)
        self.assertEqual(len({message['id'] for message in messages}), 35)


@unittest.skipUnless(os.name == 'nt', 'Actual Windows patch plans required')
class PatchQueryTests(PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_patch()
        self.queries = run_queries(self.db)

    def planned(self, call_id):
        prepared = self.prepare(call_id=call_id)
        self.gateway.plan(prepared)
        return self.gateway._document(prepared)['patch_manifest']

    async def test_change_pages_preserve_complete_file_counts_and_hide_private_facts(self):
        manifests = [self.planned(f'patch_{index}') for index in range(3)]
        first = self.queries.snapshot(self.run['id'], limit=1)
        collected = list(first['changes'])
        cursor = first['next_changes_cursor']
        while cursor is not None:
            page = self.queries.snapshot(self.run['id'], limit=1, changes_cursor=cursor)
            self.assertEqual(page['run'], first['run'])
            collected.extend(page['changes'])
            cursor = page['next_changes_cursor']
        self.assertEqual(collected, [{'change_set_id': manifest['change_set_id'], 'call_id': manifest['call_id'],
                                     'status': 'planned', 'file_count': 2} for manifest in manifests])
        self.assertEqual(len({item['change_set_id'] for item in collected}), 3)
        # A set summary has no path/image/evidence fields and never omits files
        # from its count just because the outer page contains a single set.
        self.assertNotIn('one.txt', str(collected))
        for manifest in manifests:
            for file in manifest['files']:
                self.assertNotIn(file['before_ref']['artifact_id'], str(collected))
                self.assertNotIn(file['after_ref']['artifact_id'], str(collected))

    async def test_change_cursor_cannot_cross_collections_instances_or_revisions(self):
        self.planned('first')
        self.planned('second')
        page = self.queries.snapshot(self.run['id'], limit=1)
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            self.queries.snapshot(self.run['id'], changes_cursor=page['next_tools_cursor'])
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            self.queries.snapshot(self.run['id'], tools_cursor=page['next_changes_cursor'])
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            run_queries(self.db).snapshot(self.run['id'], changes_cursor=page['next_changes_cursor'])
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            self.queries.snapshot(self.run['id'], changes_cursor='forged')
        from tests.support.conversations import conversation_service
        from devflow.application.common.credentials import ProviderBinding

        config = self.runs.configuration(self.run['id'])
        session = conversation_service(self.db).create_session(workspace_id=self.run['workspace_id'], title='Another Run')
        request = {'text': 'Another task', 'execution_mode': 'controlled_local',
                   'model': config['model'], 'budget': config['budget']}
        prepared = self.runs.prepare(session['id'], request, binding=ProviderBinding(**config['provider_binding']),
            catalog=config['catalog'], graph_version=config['graph_version'], state_schema_version=config['state_schema_version'],
            capabilities=frozenset(config['capabilities']))
        other = self.runs.create(session['id'], request, idempotency_key='other', prepared=prepared)
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            self.queries.snapshot(other['id'], changes_cursor=page['next_changes_cursor'])
        self.planned('third')
        with self.assertRaisesRegex(QueryError, 'SNAPSHOT_CHANGED'):
            self.queries.snapshot(self.run['id'], changes_cursor=page['next_changes_cursor'])

    async def test_snapshot_tracks_real_applied_and_input_disposed_patch_sets(self):
        prepared = self.prepare(call_id='applied')
        await self.approve(prepared)
        applied = await self.gateway.execute(prepared)
        self.assertEqual(applied.status, 'succeeded')
        planned = self.planned('undispatched')
        inputs = InputService(self.scheduler, self.store, self.human)
        inputs.guidance(self.run['id'], {'kind': 'guidance', 'text': 'Replace the remaining plan'}, idempotency_key='guide')
        page = self.queries.snapshot(self.run['id'])
        self.assertEqual([item['status'] for item in page['changes']], ['applied', 'failed'])
        self.assertEqual([item['file_count'] for item in page['changes']], [2, 2])
        self.assertEqual(page['changes'][1]['change_set_id'], planned['change_set_id'])
        self.assertEqual(page['next_changes_cursor'], None)
        with self.db.snapshot() as connection:
            rows = connection.execute('SELECT status FROM file_changes WHERE change_set_id=?',
                                      (planned['change_set_id'],)).fetchall()
        self.assertEqual([row['status'] for row in rows], ['not_applied', 'not_applied'])


if __name__ == '__main__':
    unittest.main()
