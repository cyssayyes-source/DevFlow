import asyncio
import json
import unittest

from contracts.api import validate_http_response
from contracts.validation import ROOT, read_json
from contracts.desktop_v1 import desktop_to_json
from contracts.events import validate_sse_event
from devflow.api.desktop import DesktopSession
from devflow.api.observation import ObservationApi
from devflow.api.server import DesktopHttpServer, HttpLimits
from devflow.runtime.inputs import InputService
from tests.support.run_queries import run_queries
from tests.api.test_desktop import HEADER, VERSIONS, Runtime, startup
from tests.runtime.support import RuntimeFixture


class ObservationTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.inputs = InputService(self.scheduler, self.store)
        self.api_prefix = read_json(ROOT / 'openapi.v2.json')['servers'][0]['url']

    async def asyncSetUp(self):
        self.session = DesktopSession(self.health, Runtime(self.health), versions=VERSIONS, capabilities=('run.observe',))
        self.queries = run_queries(self.db)
        self.server = await DesktopHttpServer(self.session, observation=ObservationApi(self.queries),
            limits=HttpLimits(connections=4), heartbeat_seconds=0.05).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json('StartupRequest', startup(required_capabilities=['run.observe'])),
                                    host=self.server.host, port=self.server.port)

    async def open(self, path, *, headers=(), authenticated=True, prefix=True):
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        if prefix:
            path = self.api_prefix + path
        parts = [f'GET {path} HTTP/1.1', f'Host: {self.server.host}:{self.server.port}']
        if authenticated:
            parts.append('Authorization: ' + HEADER)
        parts.extend(headers)
        writer.write(('\r\n'.join(parts) + '\r\n\r\n').encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 3)
        return head, reader, writer

    async def response(self, path, **kwargs):
        head, reader, writer = await self.open(path, **kwargs)
        try:
            body = await asyncio.wait_for(reader.read(), 3)
            return int(head.split()[1]), json.loads(body)
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_actual_snapshot_and_input_message_routes(self):
        receipt = self.inputs.guidance(self.run['id'], {'kind': 'guidance', 'text': 'inspect this'}, idempotency_key='g')
        status, body = await self.response('/runs/' + self.run['id'])
        self.assertEqual(status, 200)
        validate_http_response('getRun', status, body, version=2)

        self.assertEqual(body['inputs']['items'], [receipt['input']])
        status, body = await self.response('/runs/' + self.run['id'] + '/inputs?after_input_seq=0&limit=1')
        validate_http_response('listInputs', status, body, version=2)
        self.assertEqual(body['items'], [receipt['input']])
        status, body = await self.response('/sessions/' + self.run['session_id'] + '/messages?limit=1')
        validate_http_response('listMessages', status, body, version=2)
        self.assertEqual(body['items'][0]['content'], 'Inspect workspace')

    async def test_unprefixed_and_unknown_versioned_routes_do_not_alias(self):
        status, body = await self.response('/runs/' + self.run['id'], prefix=False)
        self.assertEqual(status, 404)
        self.assertEqual(body['error_code'], 'NOT_FOUND')
        status, body = await self.response('/unknown')
        self.assertEqual(status, 404)
        self.assertEqual(body['error']['code'], 'NOT_FOUND')

    async def test_authentication_unknown_resource_and_query_errors_are_frozen_api_errors(self):
        for path, expected, options in (
            ('/runs/absent', 401, {'authenticated': False}),
            ('/runs/absent', 404, {}),
            ('/sessions/absent/messages', 404, {}),
            ('/sessions/' + self.run['session_id'] + '/messages?cursor=absent', 422, {}),
            ('/runs/' + self.run['id'], 403, {'headers': ('Origin: http://127.0.0.1',)}),
            ('/runs/' + self.run['id'], 422, {'headers': ('Content-Length: 1',)}),
            ('/runs/' + self.run['id'], 422, {'headers': ('Transfer-Encoding: chunked',)}),
            ('/runs/' + self.run['id'] + '?limit=1.0', 422, {}),
            ('/runs/' + self.run['id'] + '?limit=1&limit=2', 422, {}),
            ('/runs/' + self.run['id'] + '?limit=%31', 422, {}),
            ('/runs/' + self.run['id'] + '/events?after_seq=0', 422, {'headers': ('Last-Event-ID: another:1',)}),
        ):
            with self.subTest(path=path):
                status, body = await self.response(path, **options)
                self.assertEqual(status, expected)
                validate_http_response('getRun', status, body, version=2)

    async def test_persisted_sse_resume_heartbeat_and_new_commit(self):
        end = self.service.get(self.run['id'])['last_event_seq']
        head, reader, writer = await self.open('/runs/' + self.run['id'] + '/events',
                                               headers=(f"Last-Event-ID: {self.run['id']}:{end}",))
        try:
            self.assertIn(b'200 OK', head)
            self.assertIn(b'text/event-stream', head)
            heartbeat = await asyncio.wait_for(reader.readuntil(b'\n\n'), 3)
            self.assertEqual(heartbeat, b': heartbeat\n\n')
            self.inputs.guidance(self.run['id'], {'kind': 'guidance', 'text': '\U0001f600'}, idempotency_key='g')
            found = []
            while len(found) < 2:
                frame = await asyncio.wait_for(reader.readuntil(b'\n\n'), 3)
                if frame.startswith(b':'):
                    continue
                fields = dict(line.split(': ', 1) for line in frame.decode().strip().split('\n'))
                event = json.loads(fields['data'])
                validate_sse_event(fields['id'], fields['event'], event, version=2)
                found.append(event)
            self.assertEqual([event['seq'] for event in found], [end + 1, end + 2])
            self.assertEqual(found[0]['payload']['content'], '\U0001f600')
            self.assertEqual(self.service.get(self.run['id'])['status'], 'queued')
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_expired_cursor_fails_before_stream_headers(self):
        with self.db.transaction() as tx:
            tx.execute('DELETE FROM run_events WHERE run_id=? AND seq=1', (self.run['id'],))
            tx.commit()
        status, body = await self.response('/runs/' + self.run['id'] + '/events?after_seq=0')
        self.assertEqual(status, 410)
        self.assertEqual(body['error']['code'], 'EVENT_CURSOR_EXPIRED')
        validate_http_response('streamRunEvents', status, body, version=2)

    async def test_sse_capacity_preserves_lifecycle_and_close_drains_all_readers(self):
        streams = []
        try:
            for _ in range(2):
                head, reader, writer = await self.open('/runs/' + self.run['id'] + '/events')
                self.assertIn(b'200 OK', head)
                streams.append((reader, writer))
            status, body = await self.response('/runs/' + self.run['id'] + '/events')
            self.assertEqual((status, body['error']['code']), (429, 'STREAM_CAPACITY_EXCEEDED'))
            status, _ = await self.response('/desktop/v1/readiness', prefix=False)
            self.assertEqual(status, 200)
            await asyncio.wait_for(self.server.close(), 3)
            for reader, _ in streams:
                await asyncio.wait_for(reader.read(), 3)
            self.assertEqual(self.server._streams, 0)
            self.assertEqual(self.service.get(self.run['id'])['status'], 'queued')
        finally:
            for _, writer in streams:
                writer.close()
                await writer.wait_closed()


if __name__ == '__main__':
    unittest.main()
