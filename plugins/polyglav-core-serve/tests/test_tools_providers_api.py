import importlib.util
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_spec = importlib.util.spec_from_file_location(
    'polyglav_core_serve_tools_under_test', SRC / 'api_server.py')
server_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server_mod)
HeadlessServer = server_mod.HeadlessServer
ChatHandler = server_mod.ChatHandler

from polyglav.engine import Engine
from tests.test_engine import make_engine


class TestToolsProvidersAPI(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'done'},
            {'type': 'done', 'reason': 'stop'},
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

    def _request(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(f'http://127.0.0.1:{self.port}{path}', data=data,
                      headers=headers, method=method)
        return urlopen(req, timeout=10)

    def _json(self, method, path, body=None):
        with self._request(method, path, body) as resp:
            return resp.status, json.loads(resp.read())

    def test_tools_list_and_execute(self):
        status, data = self._json('GET', '/tools')
        self.assertEqual(status, 200)
        names = [tool['name'] for tool in data['tools']]
        self.assertIn('list_dir', names)
        self.assertIn('ask', names)
        self.assertEqual(data['count'], len(data['tools']))
        worktree = str(self.engine.config.local_path.parent.parent)
        status, data = self._json('POST', '/tools/list_dir/execute', {
            'arguments': {'path': worktree}})
        self.assertEqual(status, 200)
        self.assertFalse(data['is_error'])
        self.assertEqual(data['permission'], 'allowed')
        self.assertTrue(data['output'])
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/tools/nope/execute', {'arguments': {}})
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/tools/list_dir/execute',
                       {'arguments': ['bad']})
        self.assertEqual(ctx.exception.code, 400)

    def test_loop_tool_execute_returns_turn(self):
        status, data = self._json('POST', '/tools/delegate/execute', {
            'arguments': {'task': 'say hi'}, 'session': 'tools'})
        self.assertEqual(status, 202)
        self.assertTrue(data['loop'])
        turn_id = data['turn_id']
        self.assertTrue(turn_id)

        def closed():
            _code, payload = self._json('GET', f'/turns/{turn_id}')
            return payload if payload.get('closed') else None

        deadline = time.time() + 5
        final = None
        while time.time() < deadline:
            final = closed()
            if final:
                break
            time.sleep(0.02)
        self.assertIsNotNone(final)
        self.assertEqual(final['result']['status'], 'ok')

    def test_providers_models_and_select(self):
        status, data = self._json('GET', '/providers')
        self.assertEqual(status, 200)
        self.assertEqual(data['providers'], [])
        self.assertEqual(data['current']['model'], 'test-model')
        self.assertIn('ollama', data['available'])

        with patch.object(Engine, 'check_connection',
                          return_value=(True, 'Connected', ['m1'])) as check:
            status, data = self._json('POST', '/providers', {
                'provider': 'groq',
                'base_url': 'https://api.groq.test',
                'api_key': 'gsk-supersecretkey-9876',
                'model': 'm1',
            })
        self.assertEqual(status, 200)
        self.assertTrue(data['connected'])
        self.assertEqual(data['models'], ['m1'])
        self.assertTrue(check.called)
        status, data = self._json('GET', '/providers')
        entry = data['providers'][0]
        self.assertEqual(entry['provider'], 'groq')
        self.assertNotIn('supersecretkey', entry['api_key'])
        self.assertTrue(entry['has_key'])
        self.assertEqual(data['current']['provider'], 'groq')
        self.assertEqual(data['current']['model'], 'm1')

        with patch.object(Engine, 'check_connection',
                          return_value=(True, 'ok', ['m1'])):
            status, data = self._json('POST', '/providers/groq/check', {})
        self.assertEqual(status, 200)
        self.assertTrue(data['connected'])

        with patch.object(Engine, 'list_models',
                          return_value=(['m1', 'm2'], None)) as probe:
            status, data = self._json(
                'GET', '/providers/groq/models?refresh=1')
            self.assertEqual(status, 200)
            self.assertEqual(data['models'], ['m1', 'm2'])
            self.assertFalse(data['cached'])
            status, data = self._json('GET', '/providers/groq/models')
            self.assertTrue(data['cached'])
        self.assertEqual(probe.call_count, 1)

        status, data = self._json('POST', '/models/select', {
            'provider': 'groq', 'model': 'm2'})
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'selected')
        self.assertEqual(data['provider'], 'groq')
        self.assertEqual(data['model'], 'm2')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/models/select', {
                'provider': 'unknown-provider', 'model': 'm'})
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/models/select', {'provider': 'groq'})
        self.assertEqual(ctx.exception.code, 400)

        status, data = self._json('DELETE', '/providers/groq')
        self.assertEqual(data, {'deleted': 'groq'})
        with self.assertRaises(HTTPError) as ctx:
            self._json('DELETE', '/providers/groq')
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/providers', {
                'provider': 'unknown-provider'})
        self.assertEqual(ctx.exception.code, 400)


if __name__ == '__main__':
    unittest.main()
