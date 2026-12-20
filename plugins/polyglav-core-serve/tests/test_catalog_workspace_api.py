import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_spec = importlib.util.spec_from_file_location(
    'polyglav_core_serve_catalog_under_test', SRC / 'api_server.py')
server_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server_mod)
HeadlessServer = server_mod.HeadlessServer
ChatHandler = server_mod.ChatHandler

from polyglav.config import Config
from polyglav.embed import Runtime
from polyglav.ui import NullUI
from tests.test_engine import make_engine


class TestCatalogWorkspaceAPI(unittest.TestCase):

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

    def _request(self, method, path, body=None, headers=None):
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            hdrs.setdefault('Content-Type', 'application/json')
        req = Request(f'http://127.0.0.1:{self.port}{path}', data=data,
                      headers=hdrs, method=method)
        return urlopen(req, timeout=10)

    def _json(self, method, path, body=None, headers=None):
        with self._request(method, path, body, headers) as resp:
            return resp.status, json.loads(resp.read())

    def _enable_write(self):
        self.engine.config.apply('mode', 'write')
        self.engine.config.apply('serve.catalog_write', True)
        self.engine.config.apply('serve.config_write', True)

    def test_role_team_catalog_and_runs(self):
        status, data = self._json('GET', '/roles')
        self.assertEqual(status, 200)
        self.assertIn('roles', data)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/roles', {
                'name': 'reviewer', 'system_prompt': 'Review.'})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('mode', 'write')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/roles', {
                'name': 'reviewer', 'system_prompt': 'Review.'})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('serve.catalog_write', True)

        status, data = self._json('POST', '/roles', {
            'name': 'reviewer', 'system_prompt': 'Review.',
            'tool_permission': {'read': 'allow'}, 'tags': ['review']})
        self.assertEqual(status, 201)
        self.assertEqual(data['role']['name'], 'reviewer')
        self.assertEqual(data['role']['tool_permission'], {'read': 'allow'})
        status, data = self._json('GET', '/roles/reviewer')
        self.assertEqual(data['role']['system_prompt'], 'Review.')
        status, data = self._json('PUT', '/roles/reviewer', {
            'system_prompt': 'Review carefully.'})
        self.assertEqual(data['role']['system_prompt'], 'Review carefully.')
        status, data = self._json('POST', '/roles', {
            'name': 'writer', 'system_prompt': 'Write.'})
        self.assertEqual(status, 201)
        status, data = self._json('POST', '/roles/validate', {
            'name': 'bad', 'tool_permission': {'nope': 'allow'}})
        self.assertFalse(data['valid'])
        status, data = self._json('POST', '/roles/validate', {
            'name': 'good', 'tool_permission': {'read': 'allow'}})
        self.assertTrue(data['valid'])
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/roles', {
                'name': 'bad', 'tool_permission': {'nope': 'allow'}})
        self.assertEqual(ctx.exception.code, 400)

        status, data = self._json('POST', '/teams/validate', {
            'name': 'pipe', 'type': 'sequential',
            'stages': [{'role': 'missing-role'}]})
        self.assertFalse(data['valid'])
        status, data = self._json('POST', '/teams', {
            'name': 'pipe', 'type': 'sequential',
            'stages': [{'role': 'reviewer'}, {'role': 'writer'}]})
        self.assertEqual(status, 201)
        self.assertEqual(len(data['team']['stages']), 2)
        status, data = self._json('GET', '/teams')
        self.assertEqual([item['name'] for item in data['teams']], ['pipe'])
        status, data = self._json('GET', '/teams/pipe')
        self.assertEqual(data['team']['stages'][0]['role'], 'reviewer')
        status, data = self._json('PUT', '/teams/pipe', {
            'type': 'sequential',
            'stages': [{'role': 'reviewer'}]})
        self.assertEqual(len(data['team']['stages']), 1)
        status, data = self._json('GET', '/skills')
        self.assertIn('skills', data)
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/skills/missing')
        self.assertEqual(ctx.exception.code, 404)

        status, data = self._json('POST', '/roles/reviewer/run', {
            'task': 'check it', 'session': 'role-api'})
        self.assertEqual(status, 202)
        self.assertEqual(data['role'], 'reviewer')
        turn_id = data['turn_id']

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

        status, data = self._json('POST', '/teams/pipe/run', {
            'task': 'build it', 'session': 'team-api'})
        self.assertEqual(status, 202)
        self.assertEqual(data['team'], 'pipe')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/teams/missing/run', {'task': 'x'})
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/roles/missing/run', {'task': 'x'})
        self.assertEqual(ctx.exception.code, 404)

        status, data = self._json('DELETE', '/teams/pipe')
        self.assertEqual(data, {'deleted': 'pipe'})
        status, data = self._json('DELETE', '/roles/reviewer')
        self.assertEqual(data, {'deleted': 'reviewer'})
        with self.assertRaises(HTTPError) as ctx:
            self._json('DELETE', '/roles/reviewer')
        self.assertEqual(ctx.exception.code, 404)

    def test_plugins_workspace_and_config(self):
        status, data = self._json('GET', '/plugins')
        names = {item['name'] for item in data['plugins']}
        self.assertIn('polyglav-core-serve', names)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/plugins/polyglav-core-groq/disable', {})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('mode', 'write')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/plugins/polyglav-core-groq/disable', {})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('serve.config_write', True)
        status, data = self._json(
            'POST', '/plugins/polyglav-core-groq/disable', {})
        self.assertEqual(status, 200)
        self.assertEqual(data['plugin']['status'], 'disabled')
        status, data = self._json(
            'POST', '/plugins/polyglav-core-groq/enable', {})
        self.assertEqual(data['plugin']['status'], 'loaded')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/plugins/missing-plugin/enable', {})
        self.assertEqual(ctx.exception.code, 404)

        status, data = self._json('GET', '/workspace')
        self.assertIn('workspace', data)
        self.assertIn('root', data['workspace'])
        self.engine.config.apply('mode', 'read')
        with self.assertRaises(HTTPError) as ctx:
            self._json('PATCH', '/workspace', {'mode': 'read'})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('mode', 'write')
        status, data = self._json('PATCH', '/workspace', {
            'catalog_write': True, 'config_write': True,
            'model': 'ollama/m2'})
        self.assertEqual(status, 200)
        self.assertTrue(data['workspace']['catalog_write'])
        self.assertEqual(data['workspace']['model'], 'ollama/m2')
        with self.assertRaises(HTTPError) as ctx:
            self._json('PATCH', '/workspace', {'unknown': 1})
        self.assertEqual(ctx.exception.code, 400)

        status, data = self._json('GET', '/config')
        keys = {item['key']: item for item in data['items']}
        self.assertIn('mode', keys)
        self.assertIn(keys['mode']['origin'], ('local', 'default'))
        self.assertEqual(keys['serve.catalog_write']['origin'], 'local')
        status, data = self._json('PATCH', '/config/temperature',
                                  {'value': 0.3})
        self.assertEqual(status, 200)
        self.assertEqual(data['value'], 0.3)
        with self.assertRaises(HTTPError) as ctx:
            self._json('PATCH', '/config/not.a.key', {'value': 1})
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self._json('PATCH', '/config/temperature', {})
        self.assertEqual(ctx.exception.code, 400)
        status, data = self._json('PATCH', '/config/serve.token',
                                  {'value': 'secret-token-value'})
        self.assertEqual(status, 200)
        self.assertNotIn('secret-token-value', str(data['value']))
        status, data = self._json('GET', '/config')
        keys = {item['key']: item for item in data['items']}
        self.assertNotIn('secret-token-value', str(keys['serve.token']['value']))


class TestWorkspacesHTTP(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.runtimes = {}
        self.providers = {}
        for ws_id in ('one', 'two'):
            root = base / ws_id
            (root / '.polyglav').mkdir(parents=True, exist_ok=True)
            (root / '.polyglav' / 'config.json').write_text(json.dumps({
                'model': 'ollama/test-model',
                'base_url': 'https://test.api.com',
                'tool_calling': False,
            }))
            provider = MagicMock()
            provider.chat.return_value = [
                {'type': 'token', 'content': ws_id},
                {'type': 'done', 'reason': 'stop'},
            ]
            self.providers[ws_id] = provider
            self.runtimes[ws_id] = Runtime.open(
                config=Config(path=str(root), global_dir=str(base / 'global')),
                ui=NullUI(), provider=provider, approve_models=True)
        self.server = HeadlessServer(
            ('127.0.0.1', 0), ChatHandler,
            runtime=self.runtimes['one'], token='global-token',
            workspaces=self.runtimes,
            workspace_tokens={'two': 'peer-token'},
            default_workspace='one')
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for runtime in self.runtimes.values():
            runtime.close()
        self.tmp.cleanup()

    def _json(self, method, path, body=None, token='', workspace=''):
        headers = {}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        if workspace:
            headers['X-Polyglav-Workspace'] = workspace
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(f'http://127.0.0.1:{self.port}{path}', data=data,
                      headers=headers, method=method)
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())

    def test_workspace_selection_and_tokens(self):
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/chat', {'prompt': 'hi'})
        self.assertEqual(ctx.exception.code, 401)
        status, data = self._json('POST', '/chat', {'prompt': 'hi'},
                                  token='global-token')
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'one')
        status, data = self._json('POST', '/chat', {
            'prompt': 'hi', 'session': 'beta'},
            token='peer-token', workspace='two')
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'two')
        self.assertEqual(data['session'], 'beta')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/chat', {'prompt': 'hi'},
                       token='peer-token')
        self.assertEqual(ctx.exception.code, 401)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/chat', {'prompt': 'hi'},
                       token='global-token', workspace='missing')
        self.assertEqual(ctx.exception.code, 404)
        status, data = self._json('GET', '/sessions',
                                  token='global-token')
        self.assertNotIn('beta', data['sessions'])
        status, data = self._json('GET', '/sessions',
                                  token='peer-token', workspace='two')
        self.assertIn('beta', data['sessions'])
        status, data = self._json('GET', '/workspace',
                                  token='peer-token', workspace='two')
        self.assertIn('two', data['workspace']['root'])
        with urlopen(f'http://127.0.0.1:{self.port}/health', timeout=5) as resp:
            self.assertEqual(resp.status, 200)


if __name__ == '__main__':
    unittest.main()
