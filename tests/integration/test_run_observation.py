"""Production native Gateway results are observed only through committed projections."""

import os
import unittest
from unittest.mock import patch

from devflow.runtime.inputs import InputService
from devflow.application.common.errors import QueryError
from tests.support.run_queries import run_queries
from tests.integration.test_readonly_gateway import GatewayFixture


@unittest.skipUnless(os.name == 'nt', 'Windows native adapter required')
class RunObservationTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def test_guidance_cancels_unreserved_call_without_redispatch_or_adapter_output(self):
        prepared = self.prepare('obsolete')
        self.gateway._plan(self.gateway._document(prepared))
        received = InputService(self.scheduler, self.store).guidance(self.run['id'],
            {'kind': 'guidance', 'text': 'new basis'}, idempotency_key='new')
        snapshot = run_queries(self.db).snapshot(self.run['id'])
        self.assertEqual(snapshot['tools'][0]['status'], 'cancelled')
        self.assertEqual(snapshot['tools'][0]['summary'], 'superseded_by_input')
        self.assertNotIn('result_ref', snapshot['tools'][0])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status IN ('planned','started','unknown')").fetchone()[0], 0)
            self.assertEqual(connection.execute('SELECT count(*) FROM tool_observations').fetchone()[0], 0)
        result = self.gateway.result(self.identity, 'obsolete')
        self.assertEqual(result.result['input_id'], received['input']['id'])
        self.assertEqual(await self.gateway.execute(prepared), result)

    async def test_input_racing_argument_projection_reuses_atomic_cancellation(self):
        original = self.gateway._projection
        def project(source, value):
            result = original(source, value)
            if 'arguments_sha256' in value:
                InputService(self.scheduler, self.store).guidance(self.run['id'],
                    {'kind': 'guidance', 'text': 'replace planned call'}, idempotency_key='race')
            return result
        with patch.object(self.gateway, '_projection', side_effect=project):
            result = await self.gateway.execute(self.prepare('race'))
        self.assertEqual((result.status, result.result['kind']), ('cancelled', 'input_superseded'))
        self.assertEqual(self.health.snapshot().status, 'healthy')
        self.assertFalse(result.adopted)

    async def test_native_results_page_exact_snapshot_and_restart_cursors(self):
        expected = [await self.gateway.execute(self.prepare(f'read_{number}')) for number in range(3)]
        queries = run_queries(self.db)
        first = queries.snapshot(self.run['id'], limit=2)
        self.assertEqual([item['call_id'] for item in first['tools']], [item.call_id for item in expected[:2]])
        for summary in first['tools']:
            with self.db.snapshot() as connection:
                row = connection.execute('SELECT classification,run_id FROM artifacts WHERE id=?', (summary['result_ref'],)).fetchone()
            self.assertEqual(tuple(row), ('redacted_projection', self.run['id']))
        cursor = first['next_tools_cursor']
        second = queries.snapshot(self.run['id'], tools_cursor=cursor, limit=2)
        self.assertEqual([item['call_id'] for item in second['tools']], [expected[-1].call_id])
        self.assertEqual(first['run'], second['run'])
        self.assertIsNone(second['next_tools_cursor'])
        with self.assertRaisesRegex(QueryError, 'INVALID_SNAPSHOT_CURSOR'):
            run_queries(self.db).snapshot(self.run['id'], tools_cursor=cursor)
        InputService(self.scheduler, self.store).guidance(self.run['id'], {'kind': 'guidance', 'text': 'new basis'}, idempotency_key='new')
        with self.assertRaisesRegex(QueryError, 'SNAPSHOT_CHANGED'):
            queries.snapshot(self.run['id'], tools_cursor=cursor)
        self.assertEqual(len(queries.events(self.run['id'], after_seq=first['run']['last_event_seq']).events), 2)


if __name__ == '__main__':
    unittest.main()
