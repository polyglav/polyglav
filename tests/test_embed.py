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


def make_runtime(extra: dict | None = None):
    temp_dir = tempfile.TemporaryDirectory()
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
    runtime = Runtime.open(config=config, ui=NullUI(), approve_models=True)
    runtime.engine.provider = MagicMock()
    return runtime, temp_dir


class TestEmbedRuntime(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp = make_runtime()
        self.runtime.engine.provider.chat.return_value = [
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


class TestTurnCancellation(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp = make_runtime()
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
        self.runtime.engine.provider.chat.side_effect = self._slow_stream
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
        turns = self.runtime.engine.current_session.turns
        self.assertEqual(turns[-1]['status'], 'cancelled')

    def test_cancel_before_tool_execution(self):
        engine = self.runtime.engine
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

        self.runtime.engine.provider.chat.side_effect = two_rounds
        engine = self.runtime.engine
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


if __name__ == '__main__':
    unittest.main()
