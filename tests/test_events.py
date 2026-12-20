import io
import inspect
import json
import unittest
from unittest.mock import patch

from tests.helpers import make_chat

from polyglav.events import (ENVELOPE_FIELDS, EVENT_TYPES, EVENT_VERSION,
                             validate_event)
from polyglav.ui import HeadlessUI, NullUI, UISink


class TestEvents(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.events = []
        self.chat.add_observer(self.events.append)

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _run(self, side_effect):
        self.chat.provider.chat.side_effect = side_effect
        with patch('sys.stdout', new=io.StringIO()):
            return self.chat.chat('hello')

    def test_turn_stream_events_validate(self):
        self._run([[
            {'type': 'thinking', 'content': 'hmm'},
            {'type': 'token', 'content': 'hi'},
            {'type': 'done', 'reason': 'stop',
             'usage': {'prompt_tokens': 10, 'completion_tokens': 2}},
        ]])
        types = [e['type'] for e in self.events]
        self.assertIn('turn.start', types)
        self.assertIn('round.start', types)
        self.assertIn('thinking.delta', types)
        self.assertIn('text.delta', types)
        self.assertIn('round.end', types)
        self.assertIn('usage', types)
        self.assertIn('turn.end', types)
        self.assertEqual(types[0], 'turn.start')
        self.assertEqual(types[-1], 'turn.end')
        for event in self.events:
            self.assertEqual(validate_event(event), [], event)
            self.assertEqual(event['v'], EVENT_VERSION)
            for field in ENVELOPE_FIELDS:
                self.assertIn(field, event)
        turns = [e for e in self.events if e['type'] == 'turn.start']
        self.assertEqual(turns[0]['origin'], '')
        self.assertTrue(turns[0]['mode'])
        end = [e for e in self.events if e['type'] == 'turn.end'][-1]
        self.assertEqual(end['status'], 'ok')
        self.assertEqual(end['usage']['prompt_tokens'], 10)
        deltas = ''.join(e['text'] for e in self.events
                         if e['type'] == 'text.delta')
        self.assertEqual(deltas, 'hi')

    def test_tool_events_validate(self):
        self._run([
            [{'type': 'tool_calls', 'usage': {'prompt_tokens': 10},
              'tool_calls': [{
                  'id': 'call_1', 'type': 'function',
                  'function': {'name': 'list_dir',
                               'arguments': json.dumps({'path': '.'})},
              }]}],
            [{'type': 'token', 'content': 'done'},
             {'type': 'done', 'reason': 'stop'}],
        ])
        types = [e['type'] for e in self.events]
        self.assertIn('tool.start', types)
        self.assertIn('tool.end', types)
        self.assertLess(types.index('tool.start'), types.index('tool.end'))
        for event in self.events:
            self.assertEqual(validate_event(event), [], event)

    def test_unknown_event_and_missing_fields(self):
        self.assertIn('unknown event type',
                      validate_event({'type': 'nope'})[0])
        errors = validate_event({'type': 'text.delta'})
        self.assertTrue(errors)

    def test_event_types_cover_emitted_events(self):
        self.assertIn('round.start', EVENT_TYPES)
        self.assertIn('permission.request', EVENT_TYPES)
        self.assertIn('sub.start', EVENT_TYPES)


class TestUISinkProtocol(unittest.TestCase):

    def _methods(self):
        names = []
        for name, member in inspect.getmembers(UISink):
            if name.startswith('_'):
                continue
            if callable(member) and not name.isupper():
                names.append(name)
        return names

    def test_concrete_sinks_match_protocol(self):
        sinks = [NullUI(), HeadlessUI(stream=False)]
        for sink in sinks:
            for name in self._methods():
                self.assertTrue(callable(getattr(sink, name, None)),
                                f'{type(sink).__name__} missing {name}')

    def test_protocol_methods_have_typed_signatures(self):
        for name in self._methods():
            method = getattr(UISink, name)
            self.assertTrue(
                getattr(method, '__annotations__', None),
                f'{name} has no annotations')


if __name__ == '__main__':
    unittest.main()
