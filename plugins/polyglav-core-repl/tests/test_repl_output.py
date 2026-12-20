import io
import signal
import unittest
from unittest.mock import patch

from polyglav.ui import (
    CYAN, DIM, ITALIC_GRAY, MAGENTA, ORANGE, RED, YELLOW,
)

from tests.helpers import chat_module, make_chat

_display_width = chat_module()._display_width


class TestReplOutput(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.chat.config.set('verbosity.tools', 'all')
        self.ui = self.chat._ui

    def tearDown(self):
        self.ui._stop_spinner()
        self.chat._tmp.cleanup()

    def _capture(self, fn):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            fn()
        return out.getvalue()

    def test_header(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            with patch('polyglav_core_repl_chat.input', side_effect=EOFError):
                self.chat.run()
        value = out.getvalue()
        self.assertIn('Polyglav v', value)
        self.assertIn('/help to list commands', value)
        self.assertIn('@ Read mode (ollama/test-model)', value)
        self.assertIn(DIM, value)

    def test_prompt_uses_mode_color(self):
        self.assertIn('> ', self.chat._prompt())
        self.assertEqual(self.chat._cont_prompt(), '... ')
        self.chat.config.set('mode', 'write')
        self.assertIn('> ', self.chat._prompt())

    def test_command_reprint(self):
        value = self._capture(lambda: self.chat._reprint_line('/mode write'))
        self.assertIn(MAGENTA, value)
        self.assertIn('mode write', value)

    def test_short_reprint_clears_one_row(self):
        value = self._capture(lambda: self.chat._reprint_line('hello'))
        self.assertEqual(value.count('\033[A'), 1)
        self.assertIn('\033[A\r\033[K', value)
        self.assertNotIn('\033[J', value)

    def test_wrapped_reprint_clears_all_rows(self):
        with patch('polyglav_core_repl_chat._terminal_columns', return_value=10):
            value = self._capture(lambda: self.chat._reprint_line('x' * 25))
        self.assertEqual(value.count('\033[A'), 3)
        self.assertIn('\033[A\r\033[K', value)
        self.assertNotIn('\033[J', value)
        self.assertIn('> ' + 'x' * 25, value)

    def test_reprint_skips_clearing_on_width_race(self):
        self.chat._input_columns = 40
        with patch('polyglav_core_repl_chat._terminal_columns', return_value=10):
            value = self._capture(lambda: self.chat._reprint_line('hello'))
        self.assertNotIn('\033[A', value)
        self.assertNotIn('\033[J', value)
        self.assertIn('> hello', value)

    def test_reprint_uses_raw_width_for_trailing_spaces(self):
        with patch('polyglav_core_repl_chat._terminal_columns', return_value=10):
            value = self._capture(
                lambda: self.chat._reprint_line('x' * 7, raw='x' * 7 + '    '))
        self.assertEqual(value.count('\033[A'), 2)
        self.assertNotIn('\033[J', value)

    def test_run_installs_resize_guard(self):
        calls = []

        def fake_signal(sig, handler):
            calls.append((sig, handler))
            return signal.SIG_DFL

        with patch('signal.signal', side_effect=fake_signal):
            with patch('sys.stdout', new=io.StringIO()):
                with patch('polyglav_core_repl_chat.input', side_effect=EOFError):
                    with patch('polyglav_core_repl_chat.readline'):
                        self.chat.run()
        handlers = [handler for sig, handler in calls
                    if sig == signal.SIGWINCH]
        self.assertEqual(len(handlers), 2)
        self.assertTrue(callable(handlers[0]))

    def test_display_width_counts_wide_and_combining(self):
        self.assertEqual(_display_width('abc'), 3)
        self.assertEqual(_display_width('漢字'), 4)
        self.assertEqual(_display_width('e\u0301'), 1)

    def test_thinking_and_footer(self):
        self.chat.config.set('verbosity.thinking', 'main')

        def run():
            self.ui.thinking_begin()
            self.ui.thinking('reason')
            self.ui.thinking_end(1.0)

        value = self._capture(run)
        self.assertIn('reason', value)
        self.assertIn('✓ Thought 1s', value)
        self.assertIn(DIM, value)
        value = self._capture(
            lambda: self.ui.footer(1.0, {'total': 42}))
        self.assertIn('✓ Done (1s, 42 tokens)', value)

    def test_tool_output_hidden(self):
        value = self._capture(lambda: (
            self.ui.activity('→', 'Write', 'hello.py', ['+ secret']),
            self.ui.tool_result('+ secret')))
        self.assertIn('→ Write hello.py', value)
        self.assertNotIn('+ secret', value)
        self.assertIn('/print', value)
        self.assertIn(ITALIC_GRAY, value)

    def test_flat_stage_lines(self):
        def run():
            self.ui.status_begin('Call writer (1/2)', name='writer')
            self.ui.status_end('(0s, 120 tokens)')

        value = self._capture(run)
        self.assertIn('↳ Call writer (1/2)', value)
        self.assertIn('✓ Worked: writer (0s, 120 tokens)', value)
        self.chat.config.set('verbosity.subruns', 'full')
        value = self._capture(
            lambda: self.ui.sub_result('[call writer] Draft done.', role='writer'))
        self.assertIn('↲ Draft done.', value)

    def test_ask_block(self):
        with patch('polyglav.ui.input', return_value='2') as inp:
            value = self._capture(
                lambda: self.ui.ask('Which?', options=['a', 'b']))
        self.assertIn('? Which?', value)
        self.assertIn(ORANGE, value)
        self.assertIn('  1) a', value)
        self.assertIn('  2) b', value)
        prompt = inp.call_args[0][0]
        self.assertEqual(prompt, '> ')
        self.assertNotIn('\033[', prompt)

    def test_ask_context_is_indented_per_line(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('Which?', context='line one\nline two',
                                    options=['a']))
        self.assertIn('  line one', value)
        self.assertIn('  line two', value)
        self.assertNotIn(DIM, value)

    def test_ask_question_honors_no_color(self):
        with patch.dict('os.environ', {'NO_COLOR': '1'}):
            with patch('polyglav.ui.input', return_value='1'):
                value = self._capture(
                    lambda: self.ui.ask('Which?', options=['a']))
        self.assertNotIn(ORANGE, value)

    def test_warning_and_error(self):
        def run():
            self.ui.warning('careful')
            self.ui.error('provider', 'boom')

        value = self._capture(run)
        self.assertIn('! careful', value)
        self.assertIn(YELLOW, value)
        self.assertIn('✗ [provider] boom', value)
        self.assertIn(RED, value)


if __name__ == '__main__':
    unittest.main()
