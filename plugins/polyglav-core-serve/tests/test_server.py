import json
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "polyglav_core_serve",
    Path(__file__).resolve().parents[1] / "src" / "plugin.py")
_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_server)
HeadlessServer = _server.HeadlessServer
ChatHandler = _server.ChatHandler
from tests.test_engine import make_engine


class TestServer(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'server answer'},
            {'type': 'done', 'reason': 'stop'},
        ]
        self.server = HeadlessServer(('127.0.0.1', 0), ChatHandler, engine=self.engine)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.engine._tmp.cleanup()

    def _post(self, path, body):
        req = Request(f'http://127.0.0.1:{self.port}{path}',
                      data=json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='POST')
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read())

    def test_chat(self):
        status, data = self._post('/chat', {'prompt': 'hello'})
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'server answer')
        self.assertEqual(data['status'], 'ok')

    def test_chat_with_session(self):
        status, data = self._post('/chat', {'prompt': 'hello', 'session': 'api'})
        self.assertEqual(status, 200)
        self.assertEqual(data['session'], 'api')
        self.assertEqual(data['status'], 'ok')

    def test_health(self):
        with urlopen(f'http://127.0.0.1:{self.port}/health') as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read()), {'status': 'ok'})

    def test_version(self):
        from polyglav import get_version
        with urlopen(f'http://127.0.0.1:{self.port}/version') as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read()), {'version': get_version()})

    def test_sessions_list(self):
        self._post('/chat', {'prompt': 'hello', 'session': 'api'})
        with urlopen(f'http://127.0.0.1:{self.port}/sessions') as resp:
            data = json.loads(resp.read())
        self.assertIn('api', data['sessions'])

    def test_chat_missing_prompt(self):
        with self.assertRaises(HTTPError) as ctx:
            self._post('/chat', {})
        self.assertEqual(ctx.exception.code, 400)

    def test_cancel_idle(self):
        status, data = self._post('/cancel', {})
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'idle')

    def test_unknown_route(self):
        with self.assertRaises(HTTPError) as ctx:
            self._post('/nope', {'prompt': 'x'})
        self.assertEqual(ctx.exception.code, 404)


class TestServerAuth(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'server answer'},
            {'type': 'done', 'reason': 'stop'},
        ]
        self.server = HeadlessServer(('127.0.0.1', 0), ChatHandler,
                                     engine=self.engine, token='s3cret')
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.engine._tmp.cleanup()

    def _post(self, path, body, token=''):
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        req = Request(f'http://127.0.0.1:{self.port}{path}',
                      data=json.dumps(body).encode('utf-8'),
                      headers=headers, method='POST')
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read())

    def _get(self, path, token=''):
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        req = Request(f'http://127.0.0.1:{self.port}{path}', headers=headers)
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read())

    def test_chat_requires_token(self):
        with self.assertRaises(HTTPError) as ctx:
            self._post('/chat', {'prompt': 'hello'})
        self.assertEqual(ctx.exception.code, 401)

    def test_chat_with_token(self):
        status, data = self._post('/chat', {'prompt': 'hello'}, token='s3cret')
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'server answer')

    def test_chat_with_wrong_token(self):
        with self.assertRaises(HTTPError) as ctx:
            self._post('/chat', {'prompt': 'hello'}, token='nope')
        self.assertEqual(ctx.exception.code, 401)

    def test_chat_with_non_bearer_scheme(self):
        req = Request(f'http://127.0.0.1:{self.port}/chat',
                      data=json.dumps({'prompt': 'hello'}).encode('utf-8'),
                      headers={'Content-Type': 'application/json',
                               'Authorization': 'Token s3cret'}, method='POST')
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 401)

    def test_cancel_requires_token(self):
        with self.assertRaises(HTTPError) as ctx:
            self._post('/cancel', {})
        self.assertEqual(ctx.exception.code, 401)

    def test_sessions_requires_token(self):
        with self.assertRaises(HTTPError) as ctx:
            self._get('/sessions')
        self.assertEqual(ctx.exception.code, 401)

    def test_sessions_with_token(self):
        status, data = self._get('/sessions', token='s3cret')
        self.assertEqual(status, 200)
        self.assertIn('sessions', data)

    def test_health_stays_open(self):
        status, data = self._get('/health')
        self.assertEqual(status, 200)
        self.assertEqual(data, {'status': 'ok'})

    def test_version_stays_open(self):
        status, data = self._get('/version')
        self.assertEqual(status, 200)
        self.assertIn('version', data)


class TestServerBindPolicy(unittest.TestCase):

    def _args(self, host, token=None, allow=False):
        class Args:
            pass
        args = Args()
        args.host = host
        args.port = 0
        args.path = None
        args.mode = None
        if token is not None:
            args.token = token
        if allow:
            args.allow_unauthenticated = True
        return args

    def test_non_loopback_without_token_refuses(self):
        args = self._args('0.0.0.0')
        self.assertEqual(_server._run(args), 2)

    def test_loopback_without_token_is_allowed(self):
        args = self._args('127.0.0.1')
        self.assertFalse(_server._allow_unauthenticated(args, _FakeConfig()))
        self.assertEqual(_server._resolve_token(args, _FakeConfig()), '')

    def test_resolve_token_from_environment(self):
        import os
        from unittest.mock import patch
        args = self._args('127.0.0.1')
        with patch.dict(os.environ, {'POLYGLAV_TOKEN': 'env-token'}):
            self.assertEqual(_server._resolve_token(args, _FakeConfig()), 'env-token')

    def test_resolve_token_from_config(self):
        args = self._args('127.0.0.1')
        config = _FakeConfig({'serve.token': 'cfg-token'})
        self.assertEqual(_server._resolve_token(args, config), 'cfg-token')

    def test_allow_unauthenticated_flag(self):
        args = self._args('0.0.0.0', allow=True)
        self.assertTrue(_server._allow_unauthenticated(args, _FakeConfig()))

    def test_allow_unauthenticated_config(self):
        args = self._args('0.0.0.0')
        config = _FakeConfig({'serve.allow_unauthenticated': True})
        self.assertTrue(_server._allow_unauthenticated(args, config))


class _FakeConfig:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


if __name__ == '__main__':
    unittest.main()


class TestTurnStreaming(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'streamed'},
            {'type': 'done', 'reason': 'stop',
             'usage': {'prompt_tokens': 4, 'completion_tokens': 2}},
        ]
        self.server = HeadlessServer(('127.0.0.1', 0), ChatHandler,
                                     engine=self.engine)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.engine._tmp.cleanup()

    def _request(self, path, body=None, method=None, headers=None):
        url = f'http://127.0.0.1:{self.port}{path}'
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            hdrs.setdefault('Content-Type', 'application/json')
        req = Request(url, data=data, headers=hdrs, method=method)
        return urlopen(req)

    def _post_json(self, path, body):
        with self._request(path, body, method='POST') as resp:
            return resp.status, json.loads(resp.read())

    def _get_json(self, path):
        with self._request(path) as resp:
            return resp.status, json.loads(resp.read())

    def _read_sse(self, path):
        events = []
        with self._request(path) as resp:
            content_type = resp.headers.get('Content-Type', '')
            current = {}
            for raw in resp:
                line = raw.decode('utf-8').rstrip('\r\n')
                if not line:
                    if current:
                        if 'data' in current:
                            events.append(current)
                        current = {}
                    continue
                if line.startswith(':'):
                    continue
                key, _, value = line.partition(':')
                current[key.strip()] = value.strip()
        return content_type, events

    def _wait_closed(self, turn_id, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status, data = self._get_json(f'/turns/{turn_id}')
            if data.get('closed'):
                return data
            time.sleep(0.02)
        self.fail('turn did not finish')

    def test_post_turns_streams_and_cancels_unknown(self):
        status, data = self._post_json('/turns', {'prompt': 'hello'})
        self.assertEqual(status, 202)
        self.assertTrue(data['turn_id'])
        turn_id = data['turn_id']
        content_type, events = self._read_sse(f'/turns/{turn_id}/events')
        self.assertTrue(content_type.startswith('text/event-stream'))
        types = [json.loads(e['data'])['type'] for e in events]
        self.assertEqual(types[0], 'turn.start')
        self.assertEqual(types[-1], 'turn.end')
        self.assertIn('text.delta', types)
        seqs = [int(e['id']) for e in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(set(seqs)), len(seqs))
        payload = json.loads(events[0]['data'])
        self.assertEqual(payload['turn_id'], turn_id)
        after = int(events[0]['id'])
        _ct, replay = self._read_sse(
            f'/turns/{turn_id}/events?after={after}')
        self.assertTrue(replay)
        self.assertTrue(all(int(e['id']) > after for e in replay))
        self.assertEqual(json.loads(replay[-1]['data'])['type'], 'turn.end')
        status, final = self._get_json(f'/turns/{turn_id}')
        self.assertEqual(final['status'], 'ok')
        self.assertEqual(final['result']['turn_id'], turn_id)
        with self.assertRaises(HTTPError) as ctx:
            self._post_json('/turns/nope/cancel', {})
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._post_json(f'/turns/{turn_id}/cancel', {})
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._request('/turns/nope/events').read()
        self.assertEqual(ctx.exception.code, 404)

    def test_chat_returns_turn_id_and_events_replay(self):
        status, data = self._post_json('/chat', {'prompt': 'hello'})
        self.assertEqual(status, 200)
        turn_id = data['turn_id']
        self.assertTrue(turn_id)
        _ct, events = self._read_sse(f'/turns/{turn_id}/events')
        self.assertIn('turn.start', [json.loads(e['data'])['type']
                                     for e in events])

    def test_cancel_running_turn(self):
        started = threading.Event()

        def slow(messages, tools=None):
            started.set()
            yield {'type': 'token', 'content': 'a'}
            for _ in range(200):
                time.sleep(0.01)
                yield {'type': 'token', 'content': 'b'}

        self.engine.provider.chat.side_effect = slow
        status, data = self._post_json('/turns', {'prompt': 'hello'})
        turn_id = data['turn_id']
        self.assertTrue(started.wait(5))
        status, data = self._post_json(f'/turns/{turn_id}/cancel', {})
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'cancelling')
        final = self._wait_closed(turn_id)
        self.assertEqual(final['status'], 'cancelled')

    def test_legacy_cancel_cancels_running_turn(self):
        started = threading.Event()

        def slow(messages, tools=None):
            started.set()
            yield {'type': 'token', 'content': 'a'}
            for _ in range(200):
                time.sleep(0.01)
                yield {'type': 'token', 'content': 'b'}

        self.engine.provider.chat.side_effect = slow
        status, data = self._post_json('/turns', {'prompt': 'hello'})
        turn_id = data['turn_id']
        self.assertTrue(started.wait(5))
        status, data = self._post_json('/cancel', {})
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'cancelled')
        self.assertEqual(data['turns'], 1)
        final = self._wait_closed(turn_id)
        self.assertEqual(final['status'], 'cancelled')
