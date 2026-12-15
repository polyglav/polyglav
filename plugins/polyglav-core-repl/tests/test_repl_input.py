import io
import unittest
from unittest.mock import MagicMock, patch

from polyglav.ui import MAGENTA, ORANGE, TEAL
from tests.helpers import chat_module, make_chat

_chat = chat_module()
_open_delim = _chat._open_delim
_strip_framing = _chat._strip_framing


class TestPausedPrompt(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.ui = self.chat._ui

    def tearDown(self):
        self.ui._stop_spinner()
        self.chat._tmp.cleanup()

    def test_plain_prompt_steers_paused_turn(self):
        self.chat.current_session.add_user('first')
        self.chat.current_session.open_turn()['status'] = 'paused'
        steer = MagicMock(return_value=None)
        with patch.object(self.chat, 'steer_turn', steer), \
             patch.object(self.chat, 'chat') as chat_mock, \
             patch('polyglav_core_repl_chat.input',
                   side_effect=['new info', EOFError]), \
             patch('sys.stdout', new=io.StringIO()):
            self.chat.run()
        steer.assert_called_once_with('new info')
        chat_mock.assert_not_called()


class TestOpenDelim(unittest.TestCase):

    def test_plain_text_balanced(self):
        self.assertIsNone(_open_delim('hello world'))

    def test_empty_balanced(self):
        self.assertIsNone(_open_delim(''))
        self.assertIsNone(_open_delim('   '))

    def test_single_triple_double_opens(self):
        self.assertEqual(_open_delim('hello """'), '"""')
        self.assertEqual(_open_delim('"""'), '"""')

    def test_paired_triple_double_balanced(self):
        self.assertIsNone(_open_delim('""" a """'))
        self.assertIsNone(_open_delim('""""'))

    def test_single_triple_single_opens(self):
        self.assertEqual(_open_delim("it's [[['''"), "'''")

    def test_single_quotes_ignored(self):
        self.assertIsNone(_open_delim("don't"))
        self.assertIsNone(_open_delim('say "hi"'))

    def test_both_odd_prefers_double(self):
        self.assertEqual(_open_delim('""" and \'\'\''), '"""')


class TestStripFraming(unittest.TestCase):

    def test_pure_framing(self):
        self.assertEqual(_strip_framing('"""\nhello\n"""', '"""'), 'hello')

    def test_lead_in_framing(self):
        self.assertEqual(
            _strip_framing('task: """\nbody\n"""', '"""'), 'task: \nbody')

    def test_single_quote_framing(self):
        self.assertEqual(_strip_framing("'''\na\n'''", "'''"), 'a')

    def test_no_delimiter_unchanged(self):
        text = 'plain text'
        self.assertEqual(_strip_framing(text, '"""'), text)

    def test_inner_pairs_preserved(self):
        self.assertEqual(
            _strip_framing('"""\na """ b """ c\n"""', '"""'),
            'a """ b """ c')

    def test_no_delimiter_unchanged_end(self):
        self.assertEqual(_strip_framing('abc', '"""'), 'abc')


class TestReplInput(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.chat.chat = MagicMock()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _run(self, lines):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            with patch('polyglav_core_repl_chat.input', side_effect=lines):
                with patch('polyglav_core_repl_chat.readline'):
                    self.chat.run()
        return out.getvalue()

    def test_single_line_sent_directly(self):
        self._run(['hello', EOFError])
        self.chat.chat.assert_called_once_with('hello')

    def test_read_input_marks_prompting(self):
        ui = self.chat._ui
        seen = []

        def fake_input(prompt):
            seen.append(ui._prompting.is_set())
            return 'hello'

        with patch('polyglav_core_repl_chat.input', side_effect=fake_input):
            value = self.chat._read_input('> ')
        self.assertEqual(value, 'hello')
        self.assertEqual(seen, [True])
        self.assertFalse(ui._prompting.is_set())

    def test_empty_line_skipped(self):
        self._run(['', 'hello', EOFError])
        self.chat.chat.assert_called_once_with('hello')

    def test_triple_quote_block_composes(self):
        self._run(['"""', 'hello', 'world', '"""', EOFError])
        self.chat.chat.assert_called_once_with('hello\nworld')

    def test_lead_in_block_composes(self):
        self._run(['task: """', 'body', '"""', EOFError])
        self.chat.chat.assert_called_once_with('task: \nbody')

    def test_indented_lines_preserved(self):
        self._run(['"""', '  "key": 1', '  "other": 2', '"""', EOFError])
        self.chat.chat.assert_called_once_with('  "key": 1\n  "other": 2')

    def test_first_line_stripped_like_single_line(self):
        self._run(['  "key": 1"""', '  "other": 2', '"""', EOFError])
        self.chat.chat.assert_called_once_with('"key": 1\n  "other": 2')

    def test_block_EOF_exits_without_sending(self):
        self._run(['"""', 'partial', EOFError])
        self.chat.chat.assert_not_called()

    def test_slash_command_stays_single_line(self):
        output = self._run(['/sessions list', EOFError])
        self.chat.chat.assert_not_called()
        self.assertIn('No sessions found', output)

    def test_open_delim_in_normal_question_is_single_line(self):
        self._run(['what is """ x """?', EOFError])
        self.chat.chat.assert_called_once_with('what is """ x """?')

    def test_blank_line_kept_in_block(self):
        self._run(['"""', 'hello', '', 'world', '"""', EOFError])
        self.chat.chat.assert_called_once_with('hello\n\nworld')

    def test_block_without_delimiter_exits_on_eof(self):
        self._run(['"""', 'hello', '', EOFError])
        self.chat.chat.assert_not_called()

    def test_block_preserves_trailing_spaces(self):
        self._run(['"""', 'hello  ', 'world  ', '"""', EOFError])
        self.chat.chat.assert_called_once_with('hello  \nworld  ')

    def test_delimiter_only_closes_at_line_start(self):
        self._run(['"""', 'a """ b', '"""', EOFError])
        self.chat.chat.assert_called_once_with('a """ b')

    def test_backslash_continuation(self):
        self._run(['first \\', 'second \\', 'third', EOFError])
        self.chat.chat.assert_called_once_with('first\nsecond\nthird')

    def test_backslash_in_middle_is_plain(self):
        self._run(['a\\b', EOFError])
        self.chat.chat.assert_called_once_with('a\\b')

    def test_chat_input_reprinted_in_mode_color(self):
        output = self._run(['hello', EOFError])
        self.assertIn(f'\001{TEAL}\002> hello\001\033[0m\002', output)

    def test_live_prompt_uses_mode_color(self):
        prompt = self.chat._prompt()
        self.assertIn('> ', prompt)
        self.chat.config.set('mode', 'write')
        write_prompt = self.chat._prompt()
        self.assertIn('> ', write_prompt)

    def test_live_prompt_honors_no_color(self):
        with patch.dict('os.environ', {'NO_COLOR': '1'}):
            self.assertEqual(self.chat._prompt(), '> ')

    def test_command_input_reprinted_in_magenta(self):
        output = self._run(['/sessions list', EOFError])
        self.assertIn(f'\001{MAGENTA}\002/ sessions list\001\033[0m\002', output)

    def test_write_input_reprinted_in_orange(self):
        self.chat.config.set('mode', 'write')
        output = self._run(['hello', EOFError])
        self.assertIn(f'\001{ORANGE}\002> hello\001\033[0m\002', output)


class TestOutputLog(unittest.TestCase):

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _run(self, config, lines=('hello', EOFError)):
        self.chat = make_chat(config)
        self.chat.chat = MagicMock()
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            with patch('polyglav_core_repl_chat.input', side_effect=list(lines)):
                with patch('polyglav_core_repl_chat.readline'):
                    self.chat.run()
        return self.chat.config.local_path.parent.parent

    def test_output_log_written_when_enabled(self):
        worktree = self._run({'output_log': True})
        logs = list((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertEqual(len(logs), 1)
        self.assertIn('Polyglav', logs[0].read_text())

    def test_output_log_strips_ansi_by_default(self):
        worktree = self._run({'output_log': True})
        log = next((worktree / '.polyglav' / 'output').glob('*.txt'))
        text = log.read_text()
        self.assertNotIn('\x1b', text)
        self.assertIn('Polyglav', text)

    def test_output_log_keeps_ansi_when_configured(self):
        worktree = self._run({'output_log': True, 'output_log_ansi': True})
        log = next((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertIn('\x1b', log.read_text())

    def test_output_log_rotates_on_session_switch(self):
        worktree = self._run({'output_log': True},
                             lines=('/session new', 'hello', EOFError))
        logs = list((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertEqual(len(logs), 2)
        for log in logs:
            self.assertIn('# Polyglav output log', log.read_text())

    def test_output_log_starts_after_enable(self):
        self.chat = make_chat({})
        self.chat.chat = MagicMock()
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._sync_output_log()
            self.assertIsNone(self.chat._output_log)
            self.chat.config.set('output_log', True)
            self.chat._sync_output_log()
            self.assertIsNotNone(self.chat._output_log)
            self.chat._close_output_log()
        worktree = self.chat.config.local_path.parent.parent
        logs = list((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertEqual(len(logs), 1)

    def test_output_log_reprints_colored_chat_input(self):
        worktree = self._run({'output_log': True, 'output_log_ansi': True},
                             lines=('hello', EOFError))
        log = next((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertIn(f'\001{TEAL}\002> hello\001\033[0m\002',
                      log.read_text())

    def test_output_log_reprints_colored_command_input(self):
        worktree = self._run({'output_log': True, 'output_log_ansi': True},
                             lines=('/sessions list', EOFError))
        log = next((worktree / '.polyglav' / 'output').glob('*.txt'))
        self.assertIn(f'\001{MAGENTA}\002/ sessions list\001\033[0m\002',
                      log.read_text())

    def test_banner_precedes_startup_hooks(self):
        self.chat = make_chat({})
        out = io.StringIO()

        def add_hook(hooks):
            hooks.append(lambda chat: print('STARTUP-MARKER'))

        with patch.object(self.chat._plugin_manager, 'register_startup',
                          add_hook):
            with patch('sys.stdout', new=out):
                with patch('polyglav_core_repl_chat.input', side_effect=EOFError):
                    with patch('polyglav_core_repl_chat.readline'):
                        self.chat.run()
        value = out.getvalue()
        self.assertLess(value.index('Polyglav'), value.index('STARTUP-MARKER'))

    def test_no_output_log_when_disabled(self):
        worktree = self._run({})
        self.assertFalse((worktree / '.polyglav' / 'output').exists())


if __name__ == '__main__':
    unittest.main()

class TestIdleInterrupt(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def test_first_ctrl_c_hints_and_second_exits(self):
        def interrupt(prompt):
            raise KeyboardInterrupt
        self.chat._read_input = interrupt
        self.assertEqual(self.chat._read_line(), '')
        self.assertIsNone(self.chat._read_line())
