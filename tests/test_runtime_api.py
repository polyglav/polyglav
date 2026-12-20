import unittest
from unittest.mock import patch

from polyglav.engine import Engine
from tests.test_embed import make_runtime


class TestRuntimeTools(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()
        self.provider.chat.return_value = [
            {'type': 'token', 'content': 'done'},
            {'type': 'done', 'reason': 'stop'},
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def test_list_tools(self):
        tools = self.runtime.list_tools()
        names = [tool['name'] for tool in tools]
        self.assertIn('list_dir', names)
        self.assertIn('ask', names)
        entry = next(tool for tool in tools if tool['name'] == 'list_dir')
        self.assertTrue(entry['description'])
        self.assertTrue(entry['parameters'])
        self.assertIn('category', entry)
        self.assertIn('permission', entry)
        self.assertIn('loop', entry)
        self.assertIn('aliases', entry)
        self.assertEqual([t['name'] for t in tools],
                         sorted(names))

    def test_execute_tool_direct(self):
        result = self.runtime.execute_tool(
            'list_dir', {'path': self._tmp.name}, session='tools')
        self.assertFalse(result['is_error'])
        self.assertEqual(result['permission'], 'allowed')
        self.assertTrue(result['output'])
        unknown = self.runtime.execute_tool('missing_tool', {})
        self.assertTrue(unknown['error'])
        with self.assertRaises(ValueError):
            self.runtime.execute_tool('list_dir', ['bad'])

    def test_execute_tool_loop_returns_handle(self):
        result = self.runtime.execute_tool('delegate', {'task': 'say hi'})
        self.assertTrue(result.get('loop'))
        self.assertTrue(result.get('turn_id'))
        handle = self.runtime.handle(result['turn_id'])
        self.assertIsNotNone(handle)
        finished = handle.wait(timeout=5)
        self.assertEqual(finished.turn_id, result['turn_id'])
        self.assertEqual(finished.status, 'ok')
        events = list(handle.events())
        self.assertEqual(events[0]['type'], 'turn.start')
        self.assertEqual(events[-1]['type'], 'turn.end')


class TestRuntimeProviders(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()

    def tearDown(self):
        self._tmp.cleanup()

    def test_connect_provider_success_masks_key(self):
        with patch.object(Engine, 'check_connection',
                          return_value=(True, 'Connected', ['m1'])) as check:
            result = self.runtime.connect_provider(
                'groq', base_url='https://api.groq.test',
                api_key='gsk-secret-value-123', model='m1')
        self.assertTrue(result['connected'])
        self.assertEqual(result['models'], ['m1'])
        self.assertTrue(check.called)
        entries = self.runtime.provider_entries()
        self.assertEqual(entries[0]['provider'], 'groq')
        self.assertTrue(entries[0]['has_key'])
        self.assertNotIn('secret-value', entries[0]['api_key'])
        self.assertTrue(entries[0]['api_key'].startswith('gsk'))
        self.assertTrue(entries[0]['api_key'].endswith('123'))
        self.assertEqual(self.runtime.config.get('model'), 'groq/m1')
        self.assertIsNotNone(self.runtime.models.find('groq', 'm1'))
        self.assertEqual(self.runtime.current_target()['model'], 'm1')
        self.assertEqual(self.runtime.current_target()['provider'], 'groq')

    def test_connect_provider_failure_not_stored(self):
        with patch.object(Engine, 'check_connection',
                          return_value=(False, 'bad key', [])):
            result = self.runtime.connect_provider(
                'groq', base_url='https://api.groq.test', api_key='bad')
        self.assertFalse(result['connected'])
        self.assertEqual(self.runtime.provider_entries(), [])

    def test_connect_provider_validation(self):
        with self.assertRaises(ValueError):
            self.runtime.connect_provider('unknown-provider')

    def test_remove_provider(self):
        with patch.object(Engine, 'check_connection',
                          return_value=(True, 'ok', [])):
            self.runtime.connect_provider(
                'groq', base_url='https://api.groq.test', api_key='k' * 10)
        self.assertTrue(self.runtime.remove_provider('groq'))
        self.assertFalse(self.runtime.remove_provider('groq'))

    def test_check_provider(self):
        with patch.object(Engine, 'check_connection',
                          return_value=(True, 'ok', ['m1'])) as check:
            result = self.runtime.check_provider('groq')
        self.assertTrue(result['connected'])
        self.assertEqual(result['models'], ['m1'])
        self.assertEqual(check.call_args.kwargs.get('provider'), 'groq')

    def test_provider_models_cache_and_refresh(self):
        with patch.object(Engine, 'list_models',
                          return_value=(['a', 'b'], None)) as probe:
            first = self.runtime.provider_models('groq')
            second = self.runtime.provider_models('groq')
            refreshed = self.runtime.provider_models('groq', refresh=True)
        self.assertFalse(first['cached'])
        self.assertEqual(first['models'], ['a', 'b'])
        self.assertTrue(second['cached'])
        self.assertFalse(refreshed['cached'])
        self.assertEqual(probe.call_count, 2)

    def test_select_model(self):
        target = self.runtime.select_model('ollama', 'other-model')
        self.assertEqual(target['provider'], 'ollama')
        self.assertEqual(target['model'], 'other-model')
        self.assertEqual(self.runtime.config.get('model'),
                         'ollama/other-model')
        self.assertIsNotNone(
            self.runtime.models.find('ollama', 'other-model'))
        with self.assertRaises(ValueError):
            self.runtime.select_model('unknown-provider', 'm')
        with self.assertRaises(ValueError):
            self.runtime.select_model('ollama', '')


if __name__ == '__main__':
    unittest.main()
