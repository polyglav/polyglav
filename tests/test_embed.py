import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from polyglav.config import Config
from polyglav.embed import Runtime, TurnHandle
from polyglav.ui import NullUI


def make_runtime(extra: dict | None = None, provider=None):
    temp_dir = tempfile.TemporaryDirectory()
    if provider is None:
        provider = MagicMock()
    Config.GLOBAL_DIR = Path(temp_dir.name) / 'global-home'
    data = {
        'tool_calling': True,
        'model': 'ollama/test-model',
        'base_url': 'https://test.api.com',
        'api_key': '',
        'stream_retry_delay': 0,
    }
    if extra:
        data.update(extra)
    config_dir = Path(temp_dir.name) / '.polyglav'
    config_dir.mkdir(parents=True, exist_ok=True)
    with open(config_dir / 'config.json', 'w') as f:
        json.dump(data, f)
    config = Config(path=temp_dir.name)
    runtime = Runtime.open(config=config, ui=NullUI(), approve_models=True,
                           provider=provider)
    return runtime, temp_dir, provider


class TestEmbedRuntime(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()
        self.provider.chat.return_value = [
            {'type': 'token', 'content': 'hi'},
            {'type': 'done', 'reason': 'stop',
             'usage': {'prompt_tokens': 3, 'completion_tokens': 1}},
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def test_turn_id_and_event_stream(self):
        handle = self.runtime.chat('hello')
        self.assertIsInstance(handle, TurnHandle)
        result = handle.wait(timeout=5)
        self.assertEqual(result.turn_id, handle.turn_id)
        self.assertTrue(result.turn_id)
        self.assertEqual(result.to_dict()['turn_id'], handle.turn_id)
        events = list(handle.events())
        types = [e['type'] for e in events]
        self.assertEqual(types[0], 'turn.start')
        self.assertEqual(types[-1], 'turn.end')
        self.assertIn('text.delta', types)
        for event in events:
            self.assertEqual(event['turn_id'], handle.turn_id)
        turn = self.runtime.engine.current_session.turns[-1]
        self.assertEqual(turn['turn_id'], handle.turn_id)
        self.assertEqual(self.runtime.handle(handle.turn_id), handle)

    def test_sink_receives_events(self):
        seen = []

        class Sink:
            def emit(self, event):
                seen.append(event)

        handle = self.runtime.chat('hello', sink=Sink())
        handle.wait(timeout=5)
        self.assertTrue(seen)
        self.assertTrue(all(e['turn_id'] == handle.turn_id for e in seen))

    def test_runtime_run_helper(self):
        result = self.runtime.run('hello')
        self.assertEqual(result.content, 'hi')

    def test_session_persists_across_turns(self):
        first = self.runtime.run('hello', session='named')
        second = self.runtime.run('again', session='named')
        self.assertEqual(first.session, 'named')
        self.assertEqual(second.session, 'named')
        self.assertEqual(
            len(self.runtime.sessions.read('named').turns), 2)

    def test_cancel_requires_running_turn(self):
        self.assertFalse(self.runtime.cancel('missing'))

    def test_rename_session_in_jsonl_storage(self):
        runtime, tmp, provider = make_runtime({'session.storage': 'jsonl'})
        try:
            provider.chat.return_value = [
                {'type': 'token', 'content': 'hi'},
                {'type': 'done', 'reason': 'stop'},
            ]
            runtime.run('hello', session='alpha')
            self.assertTrue(
                (runtime.sessions.sessions_dir / 'alpha.jsonl').exists())
            self.assertTrue(runtime.rename_session('alpha', 'beta'))
            self.assertFalse(
                (runtime.sessions.sessions_dir / 'alpha.jsonl').exists())
            self.assertTrue(
                (runtime.sessions.sessions_dir / 'beta.jsonl').exists())
            renamed = runtime.sessions.read('beta')
            self.assertEqual(renamed.session_name, 'beta')
            self.assertEqual(len(renamed.turns), 1)
        finally:
            tmp.cleanup()


class TestTurnCancellation(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()
        self.started = threading.Event()

    def tearDown(self):
        self._tmp.cleanup()

    def _slow_stream(self, messages, tools=None):
        self.started.set()
        yield {'type': 'token', 'content': 'a'}
        for _ in range(200):
            time.sleep(0.01)
            yield {'type': 'token', 'content': 'b'}

    def test_cancel_between_tokens(self):
        self.provider.chat.side_effect = self._slow_stream
        handle = self.runtime.chat('hello')
        self.assertTrue(self.started.wait(timeout=5))
        self.assertFalse(self.runtime.cancel('other-turn'))
        self.assertTrue(handle.cancel())
        result = handle.wait(timeout=5)
        self.assertEqual(result.status, 'cancelled')
        events = list(handle.events())
        ends = [e for e in events if e['type'] == 'round.end']
        self.assertEqual(ends[-1]['status'], 'cancelled')
        turn_end = [e for e in events if e['type'] == 'turn.end'][-1]
        self.assertEqual(turn_end['status'], 'cancelled')
        turns = self.runtime.default_engine().current_session.turns
        self.assertEqual(turns[-1]['status'], 'cancelled')

    def test_cancel_before_tool_execution(self):
        engine = self.runtime.default_engine()
        engine._init_tooling()
        engine._turn_running = True
        engine._current_turn_id = 'turn-x'
        engine._cancel_requested = True
        tool_calls = [{
            'id': 'call_1', 'type': 'function',
            'function': {'name': 'list_dir',
                         'arguments': json.dumps({'path': '.'})},
        }]
        executed = engine._execute_tool_calls(tool_calls)
        self.assertEqual(executed, [])
        parts = [p for t in engine.current_session.turns
                 for p in t.get('parts') or [] if p['type'] == 'tool']
        self.assertEqual(parts[-1]['output'], '[cancelled]')

    def test_cancel_before_next_round(self):
        calls = []

        def two_rounds(messages, tools=None):
            calls.append(1)
            if len(calls) == 1:
                yield {'type': 'tool_calls',
                       'tool_calls': [{
                           'id': 'call_1', 'type': 'function',
                           'function': {'name': 'list_dir',
                                        'arguments': json.dumps({'path': '.'})},
                       }]}
            else:
                yield {'type': 'token', 'content': 'done'}
                yield {'type': 'done', 'reason': 'stop'}

        self.provider.chat.side_effect = two_rounds
        engine = self.runtime.default_engine()
        original = engine._execute_tool_calls

        def cancel_after_tools(*args, **kwargs):
            result = original(*args, **kwargs)
            engine.request_cancel(engine._current_turn_id)
            return result

        engine._execute_tool_calls = cancel_after_tools
        handle = self.runtime.chat('hello')
        result = handle.wait(timeout=5)
        self.assertEqual(result.status, 'cancelled')
        self.assertEqual(len(calls), 1)


    def test_rename_session_updates_references_and_sidecars(self):
        sessions = self.runtime.sessions
        parent = sessions.create(session_name='parent')
        child = sessions.create(session_name='child')
        child.parent_id = 'parent'
        parent.sub_sessions = ['child']
        sessions.save(parent)
        sessions.save(child)
        tools_log = sessions.sessions_dir / 'child.tools.log'
        tools_log.write_text('log\n')
        sessions.write_summary('child', 'summary')
        self.assertTrue(sessions.rename('child', 'child2'))
        self.assertIsNone(sessions.read('child'))
        renamed = sessions.read('child2')
        self.assertEqual(renamed.session_name, 'child2')
        self.assertEqual(renamed.session_id, '')
        parent_read = sessions.read('parent')
        self.assertEqual(parent_read.sub_sessions, ['child2'])
        self.assertTrue((sessions.sessions_dir / 'child2.tools.log').exists())
        self.assertFalse(tools_log.exists())
        self.assertTrue(sessions.summary_path('child2').exists())
        self.assertFalse(sessions.summary_path('child').exists())
        with self.assertRaises(ValueError):
            sessions.rename('parent', 'child2')
        with self.assertRaises(ValueError):
            sessions.rename('parent', 'bad/name')
        self.assertFalse(sessions.rename('missing', 'other'))

    def test_runtime_rename_and_delete_session(self):
        self.runtime.run('hello', session='alpha')
        self.assertTrue(self.runtime.rename_session('alpha', 'beta'))
        self.assertIsNone(self.runtime.sessions.read('alpha'))
        self.assertIsNotNone(self.runtime.sessions.read('beta'))
        self.assertTrue(self.runtime.delete_session('beta'))
        self.assertIsNone(self.runtime.sessions.read('beta'))
        self.assertFalse(self.runtime.delete_session('beta'))


class TestRuntimePool(unittest.TestCase):

    def tearDown(self):
        self._tmp.cleanup()

    def test_sessions_use_distinct_engines_and_run_concurrently(self):
        started = threading.Event()
        gate = threading.Event()

        def side(messages, tools=None):
            text = messages[-1].get('content', '')
            if text == 'slow':
                started.set()
                gate.wait(5)
                yield {'type': 'token', 'content': 'slow-done'}
            else:
                yield {'type': 'token', 'content': 'fast-done'}
            yield {'type': 'done', 'reason': 'stop'}

        provider = MagicMock()
        provider.chat.side_effect = side
        self.runtime, self._tmp, _ = make_runtime(provider=provider)
        slow = self.runtime.chat('slow', session='one')
        self.assertTrue(started.wait(5))
        fast = self.runtime.chat('fast', session='two')
        fast_result = fast.wait(timeout=5)
        self.assertEqual(fast_result.content, 'fast-done')
        self.assertIsNot(slow.engine, fast.engine)
        self.assertFalse(slow.closed)
        gate.set()
        slow_result = slow.wait(timeout=5)
        self.assertEqual(slow_result.content, 'slow-done')
        self.assertEqual(slow_result.session, 'one')
        self.assertEqual(fast_result.session, 'two')
        self.assertIn('one', self.runtime.sessions.list())
        self.assertIn('two', self.runtime.sessions.list())

    def test_same_session_serializes_turns(self):
        order = []

        started = threading.Event()

        def side(messages, tools=None):
            text = messages[-1].get('content', '')
            order.append(f'start:{text}')
            if text == 'first':
                started.set()
            time.sleep(0.05)
            yield {'type': 'token', 'content': text}
            order.append(f'end:{text}')
            yield {'type': 'done', 'reason': 'stop'}

        provider = MagicMock()
        provider.chat.side_effect = side
        self.runtime, self._tmp, _ = make_runtime(provider=provider)
        first = self.runtime.chat('first', session='shared')
        self.assertTrue(started.wait(5))
        second = self.runtime.chat('second', session='shared')
        self.assertEqual(first.wait(timeout=5).content, 'first')
        self.assertEqual(second.wait(timeout=5).content, 'second')
        self.assertEqual(order, ['start:first', 'end:first',
                                 'start:second', 'end:second'])

    def test_eviction_preserves_session_data(self):
        provider = MagicMock()
        provider.chat.return_value = [
            {'type': 'token', 'content': 'hi'},
            {'type': 'done', 'reason': 'stop'},
        ]
        self.runtime, self._tmp, _ = make_runtime(
            {'serve.max_sessions': 1}, provider=provider)
        self.runtime.run('one', session='alpha')
        self.assertEqual(len(self.runtime.engines()), 1)
        self.runtime.run('two', session='beta')
        self.assertEqual(len(self.runtime.engines()), 1)
        self.assertEqual([e.current_session.session_name
                          for e in self.runtime.engines()], ['beta'])
        self.runtime.run('three', session='alpha')
        session = self.runtime.sessions.read('alpha')
        self.assertIsNotNone(session)
        self.assertEqual(len(session.turns), 2)

    def test_idle_sweep_evicts_after_idle_seconds(self):
        provider = MagicMock()
        provider.chat.return_value = [
            {'type': 'token', 'content': 'hi'},
            {'type': 'done', 'reason': 'stop'},
        ]
        self.runtime, self._tmp, _ = make_runtime(
            {'serve.session_idle_seconds': 0.01}, provider=provider)
        self.runtime.run('one', session='alpha')
        self.assertEqual(len(self.runtime.engines()), 1)
        time.sleep(0.05)
        self.runtime.run('two', session='beta')
        self.assertEqual(len(self.runtime.engines()), 1)
        self.assertEqual([e.current_session.session_name
                          for e in self.runtime.engines()], ['beta'])


if __name__ == '__main__':
    unittest.main()
