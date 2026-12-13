import io
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from polyglav.sessions import turns
from polyglav.sessions.manager import Session
from tests.helpers import make_chat, seed_roles


def add_turn(session, user='hello', answer='hi', thinking=None, tools=None,
             status='ok', duration=None):
    session.add_user(user)
    if thinking:
        session.add_thinking(thinking)
    for name, args, output in (tools or []):
        part = session.add_tool(name, args)
        turns.finish_tool(part, output)
    if answer is not None:
        session.add_text(answer)
    session.end_turn(status)
    turn = session.turns[-1]
    if duration is not None:
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        turn['started_at'] = start.isoformat()
        turn['ended_at'] = (start + timedelta(seconds=duration)).isoformat()
    return turn


class TestHistoryCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        seed_roles(self.chat, 'researcher', 'writer')

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def _many(self, count):
        for i in range(1, count + 1):
            add_turn(self.chat.current_session, user=f'prompt {i}')

    def _saved(self, name, user='saved prompt'):
        s = Session(name)
        add_turn(s, user=user)
        self.chat.sessions.save(s)
        return s

    def test_default_lists_last_ten(self):
        self._many(12)
        out = self._dispatch('/history')
        self.assertIn('- 12 turns', out)
        self.assertIn('#12  [ok]', out)
        self.assertIn('#3 ', out)
        self.assertNotIn('#2 ', out)

    def test_all_lists_every_turn(self):
        self._many(12)
        out = self._dispatch('/history all')
        self.assertIn('#1 ', out)
        self.assertIn('#12 ', out)

    def test_limit_shows_last_n(self):
        self._many(12)
        out = self._dispatch('/history -3')
        self.assertIn('#10 ', out)
        self.assertIn('#11 ', out)
        self.assertIn('#12 ', out)
        self.assertNotIn('#9 ', out)

    def test_line_fields(self):
        add_turn(self.chat.current_session, user='hello world', duration=3.4,
                 tools=[('web_search', {'query': 'x'}, 'r1'),
                        ('file_read', {'path': 'a'}, 'r2')])
        out = self._dispatch('/history 1')
        self.assertIn('#1  [ok]  3s  1 read, 1 search  hello world', out)

    def test_single_tool_label(self):
        add_turn(self.chat.current_session,
                 tools=[('web_search', {'query': 'x'}, 'r')])
        out = self._dispatch('/history 1')
        self.assertIn('1 search  ', out)

    def test_running_turn_has_no_duration(self):
        self.chat.current_session.add_user('live')
        out = self._dispatch('/history 1')
        self.assertIn('[running]  -  ', out)

    def test_command_turn_shows_command(self):
        self.chat.current_session.add_command('/model llama3.3')
        out = self._dispatch('/history 1')
        self.assertIn('/model llama3.3', out)

    def test_prompt_first_line_only(self):
        add_turn(self.chat.current_session, user='first line\nsecond line')
        out = self._dispatch('/history 1')
        self.assertIn('first line', out)
        self.assertNotIn('second line', out)

    def test_long_prompt_is_clipped(self):
        add_turn(self.chat.current_session, user='x' * 200)
        out = self._dispatch('/history 1')
        self.assertIn('x' * 80 + '...', out)
        self.assertNotIn('x' * 200, out)

    def _call_session(self):
        session = self.chat.current_session
        session.add_user('do work')
        part = session.add_tool('run_command', {'command': 'pytest'})
        part['category'] = 'exec'
        turns.finish_tool(part, 'exit 0', duration=1.2)
        part = session.add_tool('file_read', {'path': 'a.py'})
        part['category'] = 'read'
        turns.finish_tool(part, 'code', duration=0.1)
        part = session.add_tool('call', {'target': 'researcher', 'task': 'x'})
        part['category'] = 'call'
        part['sub_sessions'] = ['sub_child']
        turns.finish_tool(part, 'done', duration=10.0)
        session.add_text('answer')
        session.end_turn('ok')
        child = Session('sub_child', role='researcher')
        child.add_user('sub work')
        part = child.add_tool('web_search', {'query': 'x'})
        part['category'] = 'search'
        turns.finish_tool(part, 'results', duration=2.0)
        child.add_text('sub answer')
        child.end_turn('ok')
        self.chat.sessions.save(child)
        return session

    def test_single_turn_lists_events(self):
        self._call_session()
        out = self._dispatch('/history 1')
        self.assertIn('#1.1 user  do work', out)
        self.assertIn('#1.2 run_command', out)
        self.assertIn('#1.4 call', out)
        self.assertIn('sub_child', out)
        self.assertIn('/print <n>.<part>', out)

    def test_single_turn_event_details(self):
        self._call_session()
        out = self._dispatch('/history 1')
        self.assertIn('#1.2 run_command  {"command": "pytest"}  exit 0', out)
        self.assertIn('#1.4 call', out)
        self.assertIn('-> sub_child', out)

    def test_tree_lists_sub_sessions(self):
        self._call_session()
        out = self._dispatch('/history --tree')
        self.assertIn('sub_child - 1 turns [researcher]', out)

    def test_sub_target_expands_events(self):
        self._call_session()
        out = self._dispatch('/history sub:sub_child 1')
        self.assertIn('#1.1 user  sub work', out)
        self.assertIn('web_search', out)

    def test_parts_include_user_and_assistant(self):
        add_turn(self.chat.current_session, user='the prompt',
                 thinking='a thought',
                 tools=[('file_read', {'path': 'a.py'}, 'code')],
                 answer='the answer')
        out = self._dispatch('/history 1')
        self.assertIn('#1.1 user  the prompt', out)
        self.assertIn('#1.2 thinking  a thought', out)
        self.assertIn('#1.3 file_read', out)
        self.assertIn('code', out)
        self.assertIn('#1.4 text  the answer', out)

    def test_full_part_via_print(self):
        add_turn(self.chat.current_session, user='prompt',
                 answer='y' * 5000)
        capped = self._dispatch('/history 1')
        self.assertIn('#1.2 text', capped)
        self.assertNotIn('y' * 5000, capped)
        full = self._dispatch('/print 1.2 --full')
        self.assertIn('y' * 5000, full)

    def test_thoughts_preview_dim(self):
        add_turn(self.chat.current_session,
                 thinking='Thinking about the answer\nmore details')
        out = self._dispatch('/history 1')
        self.assertIn('#1.2 thinking  Thinking about the answer', out)
        self.assertNotIn('more details', out)
        self.assertIn('\033[90m', out)

    def test_run_session_target(self):
        self._saved('other', user='other prompt')
        add_turn(self.chat.current_session, user='current prompt')
        before = self.chat.current_session
        out = self._dispatch('/history session:other')
        self.assertIn('other - 1 turns', out)
        self.assertIn('other prompt', out)
        self.assertNotIn('current prompt', out)
        self.assertIs(self.chat.current_session, before)

    def test_run_bare_session_name(self):
        self._saved('other', user='other prompt')
        out = self._dispatch('/history session:other')
        self.assertIn('other - 1 turns', out)

    def test_run_id_uses_live_session(self):
        add_turn(self.chat.current_session, user='live run prompt')
        run_id = self.chat.current_run.id
        before = self.chat.current_session
        out = self._dispatch(f'/history session:#{run_id}')
        self.assertIn('live run prompt', out)
        self.assertIs(self.chat.current_session, before)

    def test_session_id_uses_live_session(self):
        add_turn(self.chat.current_session, user='coded prompt')
        out = self._dispatch(f'/history session:#{self.chat.current_run.session_id}')
        self.assertIn('coded prompt', out)

    def test_session_id_reads_saved_session(self):
        s = self.chat.sessions.create()
        add_turn(s, user='saved coded prompt')
        self.chat.sessions.save(s)
        out = self._dispatch(f'/history session:#{s.session_id}')
        self.assertIn('saved coded prompt', out)

    def test_run_id_falls_back_to_saved_session(self):
        run = self.chat.runs.start(role='', session='saved_run')
        self._saved('saved_run', user='saved run prompt')
        out = self._dispatch(f'/history session:#{run.id}')
        self.assertIn('saved_run - 1 turns', out)
        self.assertIn('saved run prompt', out)

    def test_run_role_uses_live_run(self):
        self.chat.provider.chat.side_effect = [
            [{'type': 'token', 'content': 'found'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        self.chat.run_subagent('researcher', 'research prompt')
        out = self._dispatch('/history session:researcher')
        self.assertIn('research prompt', out)

    def test_run_role_falls_back_to_saved_session(self):
        self._saved('writer', user='writer prompt')
        out = self._dispatch('/history session:writer')
        self.assertIn('writer prompt', out)

    def test_unknown_target(self):
        out = self._dispatch('/history session:nope')
        self.assertIn('Target not found: nope', out)

    def test_unknown_positional(self):
        out = self._dispatch('/history foo')
        self.assertIn('Invalid turn: foo', out)

    def test_too_many_positionals(self):
        out = self._dispatch('/history 1 2')
        self.assertIn('Usage: /history', out)

    def test_missing_run_value(self):
        out = self._dispatch('/history session:')
        self.assertIn('Usage: /history', out)

    def test_empty_session_header(self):
        out = self._dispatch('/history')
        self.assertIn('- 0 turns', out)
        self.assertIn('/print <n>.<part> prints one part in full', out)

    def test_role_in_header(self):
        self.chat.current_session.role = 'assistant'
        add_turn(self.chat.current_session, user='hi')
        out = self._dispatch('/history')
        self.assertIn('- 1 turns [assistant]', out)


if __name__ == '__main__':
    unittest.main()
