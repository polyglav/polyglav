import base64
import json
import unittest

from polyglav.attachments import decode_attachments, store_attachments
from polyglav.events import validate_event
from tests.test_embed import make_runtime


class TestAttachments(unittest.TestCase):

    def test_decode_valid_and_errors(self):
        raw = b'hello attachment'
        entries = decode_attachments([{
            'name': '../note.txt',
            'mime': 'text/plain',
            'data_base64': base64.b64encode(raw).decode('ascii'),
        }])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['name'], 'note.txt')
        self.assertEqual(entries[0]['mime'], 'text/plain')
        self.assertEqual(entries[0]['data'], raw)
        self.assertEqual(decode_attachments(None), [])
        with self.assertRaises(ValueError):
            decode_attachments('nope')
        with self.assertRaises(ValueError):
            decode_attachments([{'name': 'x', 'url': 'https://example.test'}])
        with self.assertRaises(ValueError):
            decode_attachments([{'data_base64': 'aGVsbG8='}])
        with self.assertRaises(ValueError):
            decode_attachments([{'name': 'x', 'data_base64': '!!!'}])
        with self.assertRaises(ValueError):
            decode_attachments([{'name': 'x',
                                 'data_base64': base64.b64encode(raw).decode()}],
                               max_bytes=3)

    def test_store_attachments_writes_private_files(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            entries = [{'name': 'note.txt', 'mime': 'text/plain',
                        'data': b'hello'}]
            stored = store_attachments(worktree, 'ses', entries)
            self.assertEqual(len(stored), 1)
            item = stored[0]
            self.assertEqual(item['size'], 5)
            self.assertTrue(item['path'].startswith(
                '.polyglav/attachments/ses/'))
            path = worktree / item['path']
            self.assertEqual(path.read_bytes(), b'hello')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_chat_with_text_attachment(self):
        runtime, tmp, provider = make_runtime()
        try:
            provider.chat.return_value = [
                {'type': 'token', 'content': 'got it'},
                {'type': 'done', 'reason': 'stop'},
            ]
            payload = base64.b64encode(b'attachment body text').decode('ascii')
            handle = runtime.chat(
                'read this', session='attached', attachments=[{
                    'name': 'note.txt', 'mime': 'text/plain',
                    'data_base64': payload,
                }])
            result = handle.wait(timeout=5)
            self.assertEqual(result.status, 'ok')
            events = list(handle.events())
            types = [event['type'] for event in events]
            self.assertEqual(types[0], 'turn.start')
            self.assertIn('attachment', types)
            self.assertLess(types.index('attachment'), types.index('text.delta'))
            attachment_events = [e for e in events if e['type'] == 'attachment']
            self.assertEqual(attachment_events[0]['name'], 'note.txt')
            self.assertEqual(attachment_events[0]['mime'], 'text/plain')
            self.assertEqual(attachment_events[0]['size'], len(b'attachment body text'))
            for event in events:
                if event['type'] == 'attachment':
                    self.assertEqual(validate_event(event), [])
            messages = provider.chat.call_args.args[0]
            user = next(m for m in messages if m.get('role') == 'user')
            self.assertIsInstance(user['content'], list)
            joined = '\n'.join(part.get('text', '')
                               for part in user['content']
                               if part.get('type') == 'text')
            self.assertIn('attachment body text', joined)
            self.assertIn('note.txt', joined)
            turn = handle.engine.current_session.turns[-1]
            kinds = [part['type'] for part in turn['parts']]
            self.assertIn('attachment', kinds)
            part = next(p for p in turn['parts']
                        if p['type'] == 'attachment')
            self.assertEqual(part['name'], 'note.txt')
            self.assertTrue((runtime._worktree() / part['path']).exists())
        finally:
            tmp.cleanup()

    def test_chat_with_image_attachment_provider_support(self):
        runtime, tmp, provider = make_runtime()
        try:
            provider.supports_images = True
            provider.chat.return_value = [
                {'type': 'token', 'content': 'seen'},
                {'type': 'done', 'reason': 'stop'},
            ]
            image = b'\x89PNG\r\n\x1a\nfake'
            handle = runtime.chat(
                'look', session='img', attachments=[{
                    'name': 'pic.png', 'mime': 'image/png',
                    'data_base64': base64.b64encode(image).decode('ascii'),
                }])
            handle.wait(timeout=5)
            messages = provider.chat.call_args.args[0]
            user = next(m for m in messages if m.get('role') == 'user')
            urls = [part['image_url']['url'] for part in user['content']
                    if part.get('type') == 'image_url']
            self.assertEqual(len(urls), 1)
            self.assertTrue(urls[0].startswith('data:image/png;base64,'))
        finally:
            tmp.cleanup()

    def test_attachment_size_limit(self):
        runtime, tmp, provider = make_runtime({'attachment_max_bytes': 3})
        try:
            with self.assertRaises(ValueError):
                runtime.chat('x', attachments=[{
                    'name': 'big.txt', 'mime': 'text/plain',
                    'data_base64': base64.b64encode(b'toolong').decode('ascii'),
                }])
        finally:
            tmp.cleanup()


class TestUsageCost(unittest.TestCase):

    def test_usage_and_turn_cost_events(self):
        runtime, tmp, provider = make_runtime({
            'cost.rates': {
                'default': {'input': 1.0, 'output': 2.0, 'cache_read': 0.5},
            },
        })
        try:
            provider.chat.return_value = [
                {'type': 'token', 'content': 'hi'},
                {'type': 'done', 'reason': 'stop',
                 'usage': {'prompt_tokens': 10,
                           'completion_tokens': 5,
                           'total_tokens': 15}},
            ]
            handle = runtime.chat('costly')
            result = handle.wait(timeout=5)
            self.assertAlmostEqual(result.cost, 0.00002, places=9)
            self.assertAlmostEqual(result.to_dict()['cost'], 0.00002, places=9)
            events = list(handle.events())
            usage_event = next(e for e in events if e['type'] == 'usage')
            round_end = next(e for e in events if e['type'] == 'round.end')
            turn_end = [e for e in events if e['type'] == 'turn.end'][-1]
            self.assertAlmostEqual(usage_event['cost'], 0.00002, places=9)
            self.assertAlmostEqual(round_end['cost'], 0.00002, places=9)
            self.assertAlmostEqual(turn_end['cost'], 0.00002, places=9)
            for event in events:
                self.assertEqual(validate_event(event), [])
        finally:
            tmp.cleanup()


class TestRuntimeMemory(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()

    def tearDown(self):
        self._tmp.cleanup()

    def test_memory_read_write_delete(self):
        self.assertEqual(
            self.runtime.read_memory('role', 'reviewer')['content'], '')
        written = self.runtime.write_memory('role', 'reviewer', 'remember this')
        self.assertTrue(written['exists'])
        self.assertTrue((self.runtime._worktree() / '.polyglav' / 'memory'
                         / 'roles' / 'reviewer.md').exists())
        read = self.runtime.read_memory('role', 'reviewer')
        self.assertEqual(read['content'], 'remember this')
        self.assertTrue(read['exists'])
        self.assertTrue(self.runtime.delete_memory('role', 'reviewer'))
        self.assertFalse(self.runtime.delete_memory('role', 'reviewer'))
        with self.assertRaises(ValueError):
            self.runtime.read_memory('bad-scope', 'x')
        with self.assertRaises(ValueError):
            self.runtime.write_memory('role', '', 'text')


if __name__ == '__main__':
    unittest.main()
