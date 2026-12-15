import io
import unittest
from unittest.mock import patch

from tests.helpers import make_chat, seed_roles


class TestDelegateTool(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.chat._init_tooling()
        self.sessions_dir = self.chat.config.local_path.parent / 'sessions'

    def tearDown(self):
        self.chat._tmp.cleanup()

    def test_registered_as_read_tool(self):
        schema = self.chat._init_tooling()
        names = [s['function']['name'] for s in schema]
        self.assertIn('delegate', names)
        self.assertNotIn('offload', names)
        entry = self.chat._tool_registry.info('delegate')
        self.assertEqual(entry['permission'], 'delegate')
        self.assertTrue(self.chat._tool_policy.allowed('delegate', 'delegate'))

    def test_delegate_runs_roleless_sibling(self):
        self.chat.provider.chat.side_effect = [
            [{'type': 'token', 'content': 'summary text'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        out = self.chat._run_tool('delegate',
                                  {'task': 'summarize the report'})
        self.assertIn('[delegate] summary text', out)
        self.assertEqual(len(list(self.sessions_dir.glob('sub_*.json'))), 1)

    def test_roleless_sibling_gets_identity_note(self):
        sub = self.chat._new_sub_engine('', task='summarize the report')
        prompt = sub.config.get('system_prompt')
        self.assertIn(str(self.chat.config.get('system_prompt')), prompt)
        self.assertIn('You are a delegated sibling agent, not the root.',
                      prompt)

    def test_role_prompt_skips_sibling_note(self):
        seed_roles(self.chat, 'reader')
        sub = self.chat._new_sub_engine('reader', task='read the report')
        prompt = sub.config.get('system_prompt')
        self.assertEqual(prompt, 'You are the reader.')
        self.assertNotIn('delegated sibling agent', prompt)

    def test_delegate_prints_step_summary(self):
        self.chat.config.set('verbosity.tools', 'all')
        call = {
            'id': 'call_1',
            'type': 'function',
            'function': {'name': 'glob', 'arguments': '{"pattern": "*.py"}'},
        }
        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [call]}],
            [{'type': 'token', 'content': 'done'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._run_tool('delegate', {'task': 'list files'})
        value = out.getvalue()
        self.assertIn('↳ Delegate sibling', value)
        self.assertIn('~ 1 read', value)

    def test_paused_result_names_session_and_pauses_parent(self):
        from polyglav.engine import TurnResult
        res = TurnResult(status='paused', session='sub_test', duration=1.5)
        with patch.object(self.chat, 'run_subagent', return_value=res):
            out = self.chat._run_tool('delegate', {'task': 'work'})
        self.assertIn('[delegate] paused after 1s', out)
        self.assertIn('session sub_test', out)
        self.assertIn('resume="sub_test"', out)
        self.assertTrue(self.chat._pause_after_tool)

    def test_child_pause_pauses_parent(self):
        call = {
            'id': 'call_1',
            'type': 'function',
            'function': {'name': 'delegate', 'arguments': '{"task": "work"}'},
        }

        def interrupt():
            yield {'type': 'token', 'content': 'Partial'}
            raise KeyboardInterrupt()

        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [call]}],
            interrupt(),
        ]
        with patch('sys.stdout', new=io.StringIO()):
            result = self.chat._agent_loop()
        self.assertEqual(result.status, 'paused')
        self.assertEqual(self.chat.provider.chat.call_count, 2)

    def _interrupt_stream(self):
        def gen():
            yield {'type': 'token', 'content': 'partial'}
            raise KeyboardInterrupt()
        return gen()

    def _delegate_part(self):
        for turn in self.chat.current_session.turns:
            for part in turn.get('parts') or []:
                if part.get('name') == 'delegate':
                    return part
        return None

    def test_child_pause_hands_back_to_caller(self):
        self.chat.config.set('verbosity.subruns', 'off')
        call = {
            'id': 'call_1',
            'type': 'function',
            'function': {'name': 'delegate', 'arguments': '{"task": "work"}'},
        }
        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [call]}],
            self._interrupt_stream(),
            [{'type': 'token', 'content': 'child answer'},
             {'type': 'done', 'reason': 'stop'}],
            [{'type': 'token', 'content': 'root answer'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        with patch('sys.stdout', new=io.StringIO()):
            result = self.chat._agent_loop()
        self.assertEqual(result.status, 'paused')
        child = self.chat.current_agent()
        self.assertIsNot(child, self.chat)
        self.assertIsNotNone(child.paused_turn())
        with patch('sys.stdout', new=io.StringIO()):
            resumed = child.steer_turn('go on')
            self.chat.settle_agent(child, resumed.status, resumed.content)
        self.assertIsNone(self.chat.paused_turn())
        self.assertIsNone(self.chat.current_agent().paused_turn())
        part = self._delegate_part()
        self.assertEqual(part['output'], 'child answer')
        last = self.chat.current_session.turns[-1]['parts'][-1]
        self.assertIn('root answer', last['text'])
        self.assertEqual(self.chat.runs.runs()[-1].status, 'done')

    def test_cancel_hands_cancellation_to_caller(self):
        self.chat.config.set('verbosity.subruns', 'off')
        call = {
            'id': 'call_1',
            'type': 'function',
            'function': {'name': 'delegate', 'arguments': '{"task": "work"}'},
        }
        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [call]}],
            self._interrupt_stream(),
            [{'type': 'token', 'content': 'root answer'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        with patch('sys.stdout', new=io.StringIO()):
            self.chat._agent_loop()
            self.assertTrue(self.chat.cancel_turn())
        part = self._delegate_part()
        self.assertIn('[cancelled]', part['output'])
        self.assertIsNone(self.chat.paused_turn())

    def test_delegate_depth_guard(self):
        self.chat._delegate_depth = 1
        out = self.chat._run_tool('delegate', {'task': 'again'})
        self.assertIn('depth limit', out)

    def test_call_rejects_sibling_target(self):
        out = self.chat._run_tool('call', {'target': 'sibling', 'task': 'x'})
        self.assertIn('disabled by tool policy', out)


if __name__ == '__main__':
    unittest.main()
