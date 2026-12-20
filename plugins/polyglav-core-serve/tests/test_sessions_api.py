import importlib.util
import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_spec = importlib.util.spec_from_file_location(
    'polyglav_core_serve_sessions_under_test', SRC / 'api_server.py')
server_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server_mod)
HeadlessServer = server_mod.HeadlessServer
ChatHandler = server_mod.ChatHandler

from tests.test_engine import make_engine


class TestSessionAPI(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'answer'},
            {'type': 'done', 'reason': 'stop',
             'usage': {'prompt_tokens': 5, 'completion_tokens': 2}},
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

    def test_create_list_filter_and_detail(self):
        status, data = self._json('POST', '/sessions',
                                  {'name': 'alpha', 'role': 'reviewer'})
        self.assertEqual(status, 201)
        self.assertEqual(data['session']['name'], 'alpha')
        self.assertEqual(data['session']['role'], 'reviewer')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/sessions', {'name': 'alpha'})
        self.assertEqual(ctx.exception.code, 409)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/sessions', {'name': 'bad/name'})
        self.assertEqual(ctx.exception.code, 400)

        self._json('POST', '/chat', {'prompt': 'hello', 'session': 'beta'})
        status, data = self._json('GET', '/sessions')
        self.assertIn('beta', data['sessions'])
        self.assertEqual(data['total'], len(data['items']))
        by_name = {item['name']: item for item in data['items']}
        self.assertEqual(by_name['beta']['turns'], 1)
        self.assertTrue(by_name['beta']['title'])
        status, data = self._json('GET', '/sessions?role=reviewer')
        self.assertEqual(data['sessions'], ['alpha'])
        status, data = self._json('GET', '/sessions?q=beta')
        self.assertEqual(data['sessions'], ['beta'])
        status, data = self._json('GET', '/sessions?limit=1&offset=0')
        self.assertEqual(len(data['sessions']), 1)
        self.assertGreaterEqual(data['total'], 2)

        status, detail = self._json('GET', '/sessions/beta')
        self.assertEqual(detail['session']['name'], 'beta')
        self.assertEqual(len(detail['turns']), 1)
        self.assertEqual(detail['turns'][0]['usage']['prompt_tokens'], 5)
        self.assertTrue(detail['turns'][0]['turn_id'])
        status, transcript = self._json('GET', '/sessions/beta/transcript')
        self.assertEqual(len(transcript['turns']), 1)
        self.assertTrue(transcript['turns'][0]['parts'])
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/sessions/missing')
        self.assertEqual(ctx.exception.code, 404)

    def test_rename_delete_and_export_import(self):
        self._json('POST', '/chat', {'prompt': 'hello', 'session': 'alpha'})
        status, data = self._json('PATCH', '/sessions/alpha', {'name': 'beta'})
        self.assertEqual(status, 200)
        self.assertEqual(data['old'], 'alpha')
        self.assertEqual(data['session']['name'], 'beta')
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/sessions/alpha')
        self.assertEqual(ctx.exception.code, 404)

        with self._request('GET', '/sessions/beta/export?format=json') as resp:
            doc = json.loads(resp.read())
        self.assertIn('turns', doc)
        self.assertTrue(doc['turns'])
        with self._request('GET', '/sessions/beta/export?format=md') as resp:
            content_type = resp.headers.get('Content-Type', '')
            text = resp.read().decode('utf-8')
        self.assertTrue(content_type.startswith('text/markdown'))
        self.assertIn('hello', text)
        with self.assertRaises(HTTPError) as ctx:
            self._request('GET', '/sessions/beta/export?format=xml')
        self.assertEqual(ctx.exception.code, 400)

        status, imported = self._json('POST', '/sessions/import', {
            'document': doc, 'name': 'copy'})
        self.assertEqual(status, 201)
        self.assertEqual(imported['session']['name'], 'copy')
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/sessions/import', {
                'document': doc, 'name': 'copy'})
        self.assertEqual(ctx.exception.code, 409)
        status, detail = self._json('GET', '/sessions/copy')
        self.assertEqual(len(detail['turns']), 1)

        status, deleted = self._json('DELETE', '/sessions/copy')
        self.assertEqual(deleted, {'deleted': 'copy'})
        with self.assertRaises(HTTPError) as ctx:
            self._json('DELETE', '/sessions/copy')
        self.assertEqual(ctx.exception.code, 404)

    def test_tree_sub_sessions_and_prune(self):
        sessions = self.engine.sessions
        parent = sessions.create(session_name='parent')
        sessions.save(parent)
        child = sessions.create(session_name='child')
        child.parent_id = 'parent'
        parent.sub_sessions = ['child']
        sessions.save(parent)
        sessions.save(child)
        status, data = self._json('GET', '/sessions/parent/tree')
        names = [node['name'] for node in data['tree']]
        self.assertEqual(names, ['parent', 'child'])
        self.assertEqual([node['depth'] for node in data['tree']], [0, 1])
        status, data = self._json('GET', '/sessions/parent/sub-sessions')
        self.assertEqual([item['name'] for item in data['sub_sessions']],
                         ['child'])
        status, data = self._json('POST', '/sessions/prune', {
            'older_than_days': 0, 'dry_run': True, 'keep': 'parent'})
        self.assertTrue(data['dry_run'])
        self.assertIn('child', data['sessions'])
        self.assertNotIn('parent', data['sessions'])
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/sessions/prune', {'older_than_days': -1})
        self.assertEqual(ctx.exception.code, 400)

    def test_runs_endpoints(self):
        status, data = self._json('GET', '/runs')
        self.assertTrue(data['runs'])
        self.assertEqual(data['count'], len(data['runs']))
        run_id = data['runs'][0]['id']
        status, data = self._json('GET', f'/runs/{run_id}')
        self.assertEqual(data['run']['id'], run_id)
        self.assertIn('rollup', data)
        self.assertIn('children', data)
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/runs/999999')
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/runs/not-a-number')
        self.assertEqual(ctx.exception.code, 404)


if __name__ == '__main__':
    unittest.main()
