import base64
import importlib.util
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_spec = importlib.util.spec_from_file_location(
    'polyglav_core_serve_attachments_under_test', SRC / 'api_server.py')
server_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server_mod)
HeadlessServer = server_mod.HeadlessServer
ChatHandler = server_mod.ChatHandler

from tests.test_engine import make_engine


class TestAttachmentsMemoryAPI(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.engine.provider.chat.return_value = [
            {'type': 'token', 'content': 'ok answer'},
            {'type': 'done', 'reason': 'stop',
             'usage': {'prompt_tokens': 10, 'completion_tokens': 5}},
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

    def _attachment(self, name='note.txt', mime='text/plain',
                    text='file contents'):
        return {
            'name': name,
            'mime': mime,
            'data_base64': base64.b64encode(text.encode('utf-8')).decode('ascii'),
        }

    def test_chat_and_turn_attachments(self):
        status, data = self._json('POST', '/chat', {
            'prompt': 'read it', 'session': 'files',
            'attachments': [self._attachment()]})
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'ok answer')
        self.assertIn('cost', data)
        messages = self.engine.provider.chat.call_args.args[0]
        user = next(m for m in messages if m.get('role') == 'user')
        self.assertIsInstance(user['content'], list)
        joined = '\n'.join(part.get('text', '')
                           for part in user['content']
                           if part.get('type') == 'text')
        self.assertIn('file contents', joined)
        worktree = self.engine.config.local_path.parent.parent
        files = list((worktree / '.polyglav' / 'attachments' / 'files')
                     .glob('*/*'))
        self.assertTrue(files)
        self.assertEqual(files[0].read_text(), 'file contents')

        status, data = self._json('POST', '/chat', {
            'prompt': 'read again', 'session': 'files',
            'attachments': [self._attachment('second.txt', text='second')]})
        self.assertEqual(status, 200)
        self.assertEqual(data['content'], 'ok answer')

    def test_turn_attachment_event_and_transcript(self):
        status, data = self._json('POST', '/turns', {
            'prompt': 'stream it', 'session': 'stream-files',
            'attachments': [self._attachment('stream.txt', text='stream body')]})
        self.assertEqual(status, 202)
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
        types = []
        with urlopen(
                f'http://127.0.0.1:{self.port}/turns/{turn_id}/events',
                timeout=10) as resp:
            for raw in resp:
                line = raw.decode('utf-8').strip()
                if line.startswith('data:'):
                    types.append(json.loads(line[5:].strip())['type'])
        self.assertIn('attachment', types)
        self.assertLess(types.index('attachment'), types.index('tool.end')
                        if 'tool.end' in types else len(types))
        status, transcript = self._json(
            'GET', '/sessions/stream-files/transcript')
        parts = transcript['turns'][0]['parts']
        attached = [p for p in parts if p.get('type') == 'attachment']
        self.assertEqual(len(attached), 1)
        self.assertEqual(attached[0]['name'], 'stream.txt')
        self.assertTrue(attached[0]['path'].startswith(
            '.polyglav/attachments/stream-files/'))
        with self._request('GET',
                           '/sessions/stream-files/export?format=json') as resp:
            doc = json.loads(resp.read())
        export_parts = doc['turns'][0]['parts']
        self.assertTrue(any(p.get('type') == 'attachment'
                            for p in export_parts))
        with self._request('GET',
                           '/sessions/stream-files/export?format=md') as resp:
            markdown = resp.read().decode('utf-8')
        self.assertIn('stream.txt', markdown)
        self.assertIn('Attachment:', markdown)

    def test_invalid_attachments_return_400(self):
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/turns', {
                'prompt': 'x', 'attachments': [{
                    'name': 'x', 'url': 'https://example.test/a'}]})
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/chat', {
                'prompt': 'x', 'attachments': [{
                    'name': 'x', 'data_base64': '***'}]})
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/turns', {'prompt': 'x', 'attachments': 'bad'})
        self.assertEqual(ctx.exception.code, 400)
        self.engine.config.apply('attachment_max_bytes', 2)
        with self.assertRaises(HTTPError) as ctx:
            self._json('POST', '/chat', {
                'prompt': 'x', 'attachments': [self._attachment(text='hello')]})
        self.assertEqual(ctx.exception.code, 400)

    def test_cost_in_chat_result(self):
        self.engine.config.apply('cost.rates', {
            'default': {'input': 2.0, 'output': 4.0}})
        status, data = self._json('POST', '/chat', {'prompt': 'cost'})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(data['cost'], 0.00004, places=9)

    def test_memory_endpoints(self):
        status, data = self._json('GET', '/memory/role/reviewer')
        self.assertEqual(status, 200)
        self.assertFalse(data['exists'])
        self.assertEqual(data['content'], '')
        with self.assertRaises(HTTPError) as ctx:
            self._json('PUT', '/memory/role/reviewer', {'content': 'hello'})
        self.assertEqual(ctx.exception.code, 403)
        self.engine.config.apply('mode', 'write')
        status, data = self._json('PUT', '/memory/role/reviewer',
                                  {'content': 'hello memory'})
        self.assertEqual(status, 200)
        self.assertTrue(data['exists'])
        status, data = self._json('GET', '/memory/role/reviewer')
        self.assertEqual(data['content'], 'hello memory')
        self.assertTrue(data['exists'])
        with self.assertRaises(HTTPError) as ctx:
            self._json('GET', '/memory/bad-scope/x')
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self._json('PUT', '/memory/role/reviewer', {'content': 42})
        self.assertEqual(ctx.exception.code, 400)
        status, data = self._json('DELETE', '/memory/role/reviewer')
        self.assertEqual(data, {'deleted': 'role/reviewer'})
        with self.assertRaises(HTTPError) as ctx:
            self._json('DELETE', '/memory/role/reviewer')
        self.assertEqual(ctx.exception.code, 404)


if __name__ == '__main__':
    unittest.main()
