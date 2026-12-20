import unittest
from unittest.mock import MagicMock

from polyglav.embed import Runtime
from polyglav.events import validate_event
from polyglav.ui import NullUI
from tests.test_embed import make_runtime


def _handler_event(events, result):
    def handler(event):
        events.append(event)
        return result
    return handler


class TestEngineDecisionHandler(unittest.TestCase):

    def setUp(self):
        self.runtime, self._tmp, self.provider = make_runtime()
        self.engine = self.runtime.default_engine()
        self.engine._init_tooling()
        self.events = []

    def tearDown(self):
        self._tmp.cleanup()

    def test_permission_request_event_and_allow(self):
        self.runtime.set_decision_handler(
            _handler_event(self.events, {'decision': 'allow'}), timeout=5)
        engine = self.engine
        self.assertTrue(engine._confirm_tool('list_dir', {'path': '.'}))
        self.assertEqual(len(self.events), 1)
        event = self.events[0]
        self.assertEqual(event['type'], 'permission.request')
        self.assertEqual(validate_event(event), [])
        self.assertEqual(event['name'], 'list_dir')
        self.assertTrue(event['label'])
        self.assertTrue(event['request_id'])
        self.assertTrue(event['deadline'])

    def test_permission_request_deny_and_missing_answer(self):
        self.runtime.set_decision_handler(
            _handler_event(self.events, {'decision': 'deny'}), timeout=5)
        self.assertFalse(self.engine._confirm_tool('list_dir', {'path': '.'}))
        self.runtime.set_decision_handler(
            _handler_event(self.events, None), timeout=5)
        self.assertFalse(self.engine._confirm_tool('list_dir', {'path': '.'}))

    def test_ask_request_event_and_answer(self):
        events = []
        self.runtime.set_decision_handler(
            _handler_event(events, {'answer': '443'}), timeout=5)
        answer = self.engine._request_ask_decision(
            'Which port?', context='tls', options=['80', '443'],
            origin='main')
        self.assertEqual(answer, '443')
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event['type'], 'ask.request')
        self.assertEqual(validate_event(event), [])
        self.assertEqual(event['question'], 'Which port?')
        self.assertEqual(event['context'], 'tls')
        self.assertEqual(event['options'], ['80', '443'])
        self.assertEqual(event['origin'], 'main')
        self.assertTrue(event['request_id'])
        self.assertTrue(event['deadline'])
        self.runtime.set_decision_handler(
            _handler_event(events, {'answer': ''}), timeout=5)
        self.assertIsNone(self.engine._request_ask_decision('q'))
        self.runtime.set_decision_handler(
            _handler_event(events, None), timeout=5)
        self.assertIsNone(self.engine._request_ask_decision('q'))

    def test_no_handler_falls_back_to_ui(self):
        self.runtime.set_decision_handler(None)
        self.assertFalse(self.engine._confirm_tool('list_dir', {'path': '.'}))
        self.assertEqual(self.engine._ask_ui, None)

    def test_sub_engine_inherits_decision_handler(self):
        events = []
        handler = _handler_event(events, {'answer': 'ok'})
        self.runtime.set_decision_handler(handler, timeout=5)
        sub = self.engine._new_sub_engine('', task='x')
        self.assertIs(sub._decision_handler, handler)
        self.assertEqual(sub._ask_ui._engine, sub)
        self.assertEqual(sub._request_ask_decision('q'), 'ok')
        self.assertTrue(events[-1]['sub'])


if __name__ == '__main__':
    unittest.main()
