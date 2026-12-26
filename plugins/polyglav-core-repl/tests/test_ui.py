import io
import os
import sys
import time
import unittest
from unittest.mock import patch

from tests.helpers import make_chat
from polyglav.engine import Engine
from polyglav.ui import (BRIGHT_BLUE, HeadlessUI, DIM, GREEN, ITALIC_GRAY,
                         RED, ORANGE, _hidden_input)


class TestTeeStream(unittest.TestCase):

    def test_strips_cursor_save_and_restore(self):
        import tempfile
        from pathlib import Path
        from polyglav.ui import TeeStream
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'log.txt'
            tee = TeeStream(io.StringIO(), path)
            tee.write('\x1b7hello\x1b8\n')
            tee.close()
            self.assertEqual(path.read_text(), 'hello\n')

    def test_skips_transient_status_frames(self):
        import tempfile
        from pathlib import Path
        from polyglav.ui import TeeStream
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'log.txt'
            tee = TeeStream(io.StringIO(), path)
            tee.write('\r\033[K⠋ Thinking')
            tee.write('\r\033[0m\033[K')
            tee.write('body\n')
            tee.close()
            self.assertEqual(path.read_text(), 'body\n')

    def test_carriage_return_overwrites_pending_line(self):
        import tempfile
        from pathlib import Path
        from polyglav.ui import TeeStream
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'log.txt'
            tee = TeeStream(io.StringIO(), path)
            tee.write('abc\rdef\n')
            tee.close()
            self.assertEqual(path.read_text(), 'def\n')

    def test_ansi_log_keeps_transient_writes(self):
        import tempfile
        from pathlib import Path
        from polyglav.ui import TeeStream
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'log.txt'
            tee = TeeStream(io.StringIO(), path, ansi=True)
            tee.write('\rframe')
            tee.write('body\n')
            tee.close()
            self.assertEqual(path.read_bytes().decode(), '\rframebody\n')


class TestGlyphActivityLines(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.chat.config.set('verbosity.tools', 'all')
        self.chat._init_tooling()
        self.chat._show_tool_status = Engine._show_tool_status.__get__(self.chat)

    def tearDown(self):
        self.chat._ui._stop_spinner()
        self.chat._tmp.cleanup()

    def _capture_status(self, name, args):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._show_tool_status(name, args)
        return out.getvalue()

    def test_verbosity_default_normal(self):
        self.assertEqual(self.chat.config.get('verbosity'), 'normal')

    def test_repl_activity_renders_glyph_line(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.activity('→', 'Write', 'a.md', ['+ hi'])
        value = out.getvalue()
        self.assertIn('→ Write a.md', value)
        self.assertNotIn('+ hi', value)

    def test_call_activity_is_bright_blue(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.activity('↳', 'Call', 'writer', [])
        self.assertIn(BRIGHT_BLUE, out.getvalue())

    def test_delegate_activity_is_bright_blue(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.activity('↳', 'Delegate', 'writer', [])
        self.assertIn(BRIGHT_BLUE, out.getvalue())

    def test_large_params_are_omitted(self):
        self.chat.config.set('verbosity.tools', 'all')
        value = self._capture_status(
            'plan_write', {'content': 'x' * 100, 'status': 'draft'})
        self.assertNotIn('chars>', value)
        self.assertNotIn('content=', value)
        self.assertNotIn('status=draft', value)
        self.assertIn('plan_write', value)

    def test_core_verdict_lines_are_hidden(self):
        self.chat.config.set('verbosity.subruns', 'full')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.sub_result('VERDICT: PASS\nok', role='writer')
        value = out.getvalue()
        self.assertNotIn('VERDICT', value)
        self.assertIn('ok', value)

    def test_model_stream_keeps_verdict(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.token('VERDICT: PASS\n')
        self.assertIn('VERDICT: PASS', out.getvalue())

    def test_headless_activity_renders_when_verbose(self):
        ui = HeadlessUI(auto='deny', verbose=True)
        err = io.StringIO()
        with patch('sys.stderr', new=err):
            ui.activity('$', 'Run', 'echo hi', [])
        self.assertIn('$ Run echo hi', err.getvalue())

    def test_repl_tool_error_renders_first_line(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.tool_error('Error: boom\nsecond line')
        value = out.getvalue()
        self.assertIn('✗ Error: boom', value)
        self.assertNotIn('second line', value)

    def test_headless_tool_error_renders_when_verbose(self):
        ui = HeadlessUI(auto='deny', verbose=True)
        err = io.StringIO()
        with patch('sys.stderr', new=err):
            ui.tool_error('Error: boom')
        self.assertIn('! Error: boom', err.getvalue())

    def test_headless_tool_error_silent_when_not_verbose(self):
        ui = HeadlessUI(auto='deny', verbose=False)
        err = io.StringIO()
        with patch('sys.stderr', new=err):
            ui.tool_error('Error: boom')
        self.assertEqual(err.getvalue(), '')

    def test_headless_thinking_marker_in_verbose_mode(self):
        ui = HeadlessUI(auto='deny', verbose=True)
        err = io.StringIO()
        with patch('sys.stderr', new=err):
            ui.thinking_end(2.5)
        self.assertIn('✓ Thought 2s', err.getvalue())

    def test_headless_thinking_marker_honors_disabled_duration(self):
        ui = HeadlessUI(auto='deny', verbose=True,
                        show_thought_duration=False)
        err = io.StringIO()
        with patch('sys.stderr', new=err):
            ui.thinking_end(2.5)
        self.assertNotIn('Thought', err.getvalue())

    def test_status_renders_glyph_when_mapped(self):
        value = self._capture_status('write_file', {'path': 'a.md', 'content': 'x'})
        self.assertIn('→ Write a.md', value)
        self.assertNotIn('[write_file:', value)

    def test_status_falls_back_to_oneliner_for_unmapped_category(self):
        params = {'type': 'object', 'properties': {}, 'required': []}
        self.chat._tool_registry.register(
            'xyz_case', 'Do something', params, category='custom')(lambda: 'ok')
        value = self._capture_status('xyz_case', {})
        self.assertIn('* xyz_case xyz_case', value)

    def test_glyph_ascii_preset(self):
        self.chat.config.set('glyphs', 'ascii')
        self.assertIn('> Write a.md', self._capture_status(
            'file_write', {'path': 'a.md', 'content': 'x'}))
        self.assertIn('< Read a.md', self._capture_status(
            'file_read', {'path': 'a.md'}))

    def test_glyph_override_by_category(self):
        self.chat.config.set('glyphs', {'write': 'W'})
        value = self._capture_status(
            'file_write', {'path': 'a.md', 'content': 'x'})
        self.assertIn('W Write a.md', value)

    def test_glyph_override_default(self):
        self.chat.config.set('glyphs', {'default': '+'})
        value = self._capture_status('list_dir', {'path': '.'})
        self.assertIn('+ List .', value)

    def test_ascii_spinner_frames(self):
        self.chat.config.set('glyphs', 'ascii')
        self.assertEqual(self.chat._ui._spinner_frames(), tuple('|/-\\'))


class TestThinkingSpinner(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.chat.config.set('verbosity.tools', 'all')

    def tearDown(self):
        self.chat._ui._stop_spinner()
        self.chat._tmp.cleanup()

    def test_spinner_starts_when_thinking_hidden(self):
        self.chat.config.set('verbosity.thinking', 'main')
        self.chat._ui.thinking_begin()
        self.assertIsNotNone(self.chat._ui._spinner_thread)
        self.assertTrue(self.chat._ui._spinner_thread.is_alive())

    def test_spinner_does_not_toggle_terminal_echo(self):
        try:
            import termios
        except ImportError:
            self.skipTest('termios unavailable')
        with patch.object(termios, 'tcsetattr') as set_attr, \
             patch.object(self.chat._ui, '_stdin_pending', return_value=False), \
             patch('sys.stdout', new=io.StringIO()):
            self.chat._ui._start_spinner()
            self.chat._ui._stop_spinner()
        set_attr.assert_not_called()

    def test_spinner_starts_when_thinking_visible(self):
        self.chat.config.set('verbosity.thinking', 'all')
        self.chat._ui.thinking_begin()
        self.assertIsNotNone(self.chat._ui._spinner_thread)
        self.assertTrue(self.chat._ui._spinner_thread.is_alive())

    def test_thinking_end_stops_spinner(self):
        self.chat.config.set('verbosity.thinking', 'main')
        self.chat._ui.thinking_begin()
        thread = self.chat._ui._spinner_thread
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.thinking_end(2.5)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(self.chat._ui._spinner_thread)
        value = out.getvalue()
        self.assertNotIn('\033[u', value)
        self.assertNotIn('\033[J', value)
        self.assertIn('✓ Thought 2s', value)

    def test_thinking_end_without_spinner_is_clean(self):
        self.chat.config.set('verbosity.thinking', 'main')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.thinking_end(1.0)
        self.assertIsNone(self.chat._ui._spinner_thread)
        self.assertIn('✓ Thought 1s', out.getvalue())

    def test_status_begin_and_end_use_label(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.status_begin('Delegating to writer...')
            thread = self.chat._ui._spinner_thread
            self.assertIsNotNone(thread)
            self.assertTrue(thread.is_alive())
            self.assertEqual(self.chat._ui._spinner_label,
                             'Delegating to writer')
            self.chat._ui.status_end()
        self.assertFalse(thread.is_alive())
        self.assertIsNone(self.chat._ui._spinner_thread)
        self.assertIn('↳ Delegating to writer', out.getvalue())
        self.assertNotIn('\033[u', out.getvalue())
        self.assertNotIn('\033[J', out.getvalue())

    def test_status_metrics_label(self):
        from polyglav.ui import StatusMetrics
        metrics = StatusMetrics()
        metrics.chars = 4936
        value = metrics.label('Call writer')
        self.assertRegex(value, r'Call writer \d+s \(~1,234 tokens\)')

    def test_tool_call_progress_updates_spinner(self):
        self.chat._ui.tool_call_progress('plan_write', 1234)
        self.assertIsNotNone(self.chat._ui._spinner_thread)
        self.assertEqual(self.chat._ui._spinner_label, 'plan_write')
        self.chat._ui._stop_spinner()

    def test_word_buffer_flushes_long_token(self):
        self.chat.config.set('streaming', 'word')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.token('x' * 200)
        self.assertEqual(out.getvalue(), 'x' * 200)

    def test_ask_has_no_tool_status_line(self):
        from polyglav.engine import Engine
        self.chat._init_tooling()
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            Engine._show_tool_status(
                self.chat, 'ask', {'question': 'Which?', 'kind': 'direction'})
        self.assertEqual(out.getvalue(), '')

    def test_tool_status_shows_result_tokens(self):
        self.chat._init_tooling()
        self.chat.config.set('verbosity.tools', 'all')
        self.chat.config.set('verbosity.stats', 'all')
        from polyglav.engine import Engine
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            Engine._show_tool_status(
                self.chat, 'catalog', {'action': 'list'},
                tokens=1234, duration=1.2)
        self.assertIn('(1s, 1,234 tokens)', out.getvalue())

    def test_status_off_hides_live_numbers(self):
        from polyglav.ui import StatusMetrics
        self.chat._ui._status_metrics = StatusMetrics()
        self.chat._ui._spinner_label = 'Call writer'
        self.chat.config.set('verbosity.stats', 'off')
        self.assertEqual(self.chat._ui._spinner_text(), 'Call writer')
        self.chat.config.set('verbosity.stats', 'footer')
        self.assertRegex(self.chat._ui._spinner_text(),
                         r'Call writer \d+s')
        self.chat._ui._status_metrics = None

    def test_status_row_resets_color_and_clamps_width(self):
        ui = self.chat._ui
        out = io.StringIO()
        with patch('sys.stdout', new=out), \
             patch.object(ui, '_status_columns', return_value=8):
            with ui._spinner_lock:
                ui._draw_status_locked('hello world')
            frame = out.getvalue()
            self.assertTrue(frame.startswith('\r\033[0m\033[K'))
            self.assertTrue(frame.endswith('\033[0m'))
            self.assertIn('…', frame)
            self.assertNotIn('\n', frame)
            self.assertTrue(ui._status_visible)
            out.seek(0)
            out.truncate(0)
            ui._stop_spinner()
        self.assertIn('\033[K', out.getvalue())
        self.assertNotIn('\033[J', out.getvalue())
        self.assertFalse(ui._status_visible)

    def test_status_clear_handles_reflowed_rows_after_resize(self):
        ui = self.chat._ui
        out = io.StringIO()
        with patch('sys.stdout', new=out), \
             patch.object(ui, '_status_columns', return_value=30):
            with ui._spinner_lock:
                ui._draw_status_locked('hello world')
        out.seek(0)
        out.truncate(0)
        with patch('sys.stdout', new=out), \
             patch.object(ui, '_status_columns', return_value=5):
            ui._stop_spinner()
        value = out.getvalue()
        self.assertEqual(value.count('\033[2A'), 2)
        self.assertEqual(value.count('\033[B'), 2)
        self.assertEqual(value.count('\033[K'), 3)
        self.assertNotIn('\033[J', value)
        self.assertFalse(ui._status_visible)

    def test_status_draw_clears_reflowed_rows_when_width_changes(self):
        ui = self.chat._ui
        out = io.StringIO()
        with patch('sys.stdout', new=out), \
             patch.object(ui, '_status_columns', return_value=30):
            with ui._spinner_lock:
                ui._draw_status_locked('hello world')
        out.seek(0)
        out.truncate(0)
        with patch('sys.stdout', new=out), \
             patch.object(ui, '_status_columns', return_value=5):
            with ui._spinner_lock:
                ui._draw_status_locked('ok')
        value = out.getvalue()
        self.assertEqual(value.count('\033[2A'), 2)
        self.assertIn('ok', value)
        self.assertIn('\033[K', value)
        with patch('sys.stdout', new=io.StringIO()):
            ui._stop_spinner()

    def test_terminal_columns_ignores_environment(self):
        from polyglav.ui import terminal_columns
        size = os.terminal_size((80, 24))
        with patch.dict('os.environ', {'COLUMNS': '5'}):
            with patch('polyglav.ui.os.get_terminal_size', return_value=size):
                self.assertEqual(terminal_columns(), 80)

    def test_terminal_columns_zero_falls_back_to_80(self):
        from polyglav.ui import terminal_columns
        zero = os.terminal_size((0, 24))
        with patch('polyglav.ui.os.get_terminal_size', return_value=zero), \
             patch('polyglav.ui.shutil.get_terminal_size', return_value=zero):
            self.assertEqual(terminal_columns(), 80)

    def test_stopped_spinner_without_draw_writes_nothing(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui._stop_spinner()
        self.assertEqual(out.getvalue(), '')

    def test_confirm_restarts_spinner(self):
        ui = self.chat._ui
        ui.turn_begin()
        ui.tool_begin('run_command', 'exec')
        with patch('polyglav_core_repl_ui._key_input', return_value='y'), \
             patch('sys.stdout', new=io.StringIO()):
            self.assertTrue(ui.confirm('run_command', 'Shell x'))
        self.assertIsNotNone(ui._spinner_thread)
        ui._stop_spinner()

    def test_request_spinner_starts_and_stops(self):
        self.chat.config.set('verbosity.tools', 'all')
        ui = self.chat._ui
        ui.request_begin()
        self.assertIsNotNone(ui._spinner_thread)
        self.assertTrue(ui._spinner_thread.is_alive())
        self.assertEqual(ui._spinner_label, 'Waiting')
        ui.request_end()
        self.assertIsNone(ui._spinner_thread)

    def test_status_line_ignores_output_scope(self):
        self.chat.config.set('verbosity.subruns', 'off')
        self.chat._ui.status_begin('Delegating...')
        self.assertIsNotNone(self.chat._ui._spinner_thread)
        self.chat._ui._stop_spinner()

    def test_null_ui_status_is_noop(self):
        from polyglav.ui import NullUI
        NullUI().status_begin('x')
        NullUI().status_end()

    def test_run_subagent_wraps_status(self):
        from polyglav.role_model import Role
        self.chat.roles.put(
            Role(name='writer', system_prompt='You are the writer.'),
            scope='local')
        self.chat.provider.chat.side_effect = [
            [{'type': 'token', 'content': 'done'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        calls = []
        self.chat._ui.status_begin = lambda label, name='', metrics=None: calls.append(('begin', label))
        self.chat._ui.status_end = lambda note='', ok=True, paused=False: calls.append(('end', note, paused))
        with patch('sys.stdout', new=io.StringIO()):
            self.chat.run_subagent('writer', 'draft it')
        self.assertEqual(calls[0][0], 'begin')
        self.assertIn('writer', calls[0][1])
        self.assertEqual(calls[-1][0], 'end')

    def test_status_end_prints_frozen_line(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.status_begin('dev: planner...')
            self.chat._ui.status_end('(1.2s, 300 tokens)')
        value = out.getvalue()
        self.assertIn('✓ Worked: dev: planner (1.2s, 300 tokens)', value)

    def test_status_begin_prints_enter_marker(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.status_begin('dev: programmer...')
            self.chat._ui.status_end()
        self.assertIn('↳ dev: programmer', out.getvalue())

    def test_confirm_sets_prompting_during_input(self):
        seen = []

        def fake_input(prompt, timeout, choices, default='y', echo=True):
            seen.append(self.chat._ui._prompting.is_set())
            return 'y'

        with patch('polyglav_core_repl_ui._key_input', side_effect=fake_input):
            with patch('sys.stdout', new=io.StringIO()):
                self.assertTrue(self.chat._ui.confirm('x', 'probe'))
        self.assertEqual(seen, [True])
        self.assertFalse(self.chat._ui._prompting.is_set())

    def test_ask_sets_prompting_during_input(self):
        seen = []

        def fake_input(prompt, timeout):
            seen.append(self.chat._ui._prompting.is_set())
            return 'answer'

        with patch('polyglav_core_repl_ui._timed_input', side_effect=fake_input):
            with patch('sys.stdout', new=io.StringIO()):
                answer = self.chat._ui.ask('q')
        self.assertEqual(answer, 'answer')
        self.assertEqual(seen, [True])
        self.assertFalse(self.chat._ui._prompting.is_set())

    def test_spinner_skips_repaint_while_prompting(self):
        out = io.StringIO()
        self.chat._ui._prompting.set()
        try:
            with patch('sys.stdout', new=out):
                self.chat._ui._start_spinner('x...')
                time.sleep(0.25)
                self.chat._ui._stop_spinner()
        finally:
            self.chat._ui._prompting.clear()
        self.assertNotIn('⠋', out.getvalue())

    def test_thinking_end_prints_marker_when_reasoning_visible(self):
        self.chat.config.set('verbosity.thinking', 'all')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.thinking_end(2.5)
        self.assertIn('✓ Thought 2s', out.getvalue())

    def test_thinking_end_prints_marker_when_tools_on_and_reasoning_hidden(self):
        self.chat.config.set('verbosity.thinking', 'off')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.thinking_end(2.5)
        self.assertIn('✓ Thought 2s', out.getvalue())

    def test_thinking_end_omits_marker_when_compact_and_reasoning_hidden(self):
        self.chat.config.set('verbosity.tools', 'off')
        self.chat.config.set('verbosity.thinking', 'off')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat._ui.thinking_end(2.5)
        self.assertNotIn('Thought', out.getvalue())


class TestEphemeralUI(unittest.TestCase):

    def test_activity_lines_not_persisted_to_session(self):
        chat = make_chat()
        chat._init_tooling()
        chat._show_tool_status = Engine._show_tool_status.__get__(chat)
        chat._show_tool_status('write_file', {'path': 'a.md', 'content': 'x'})
        dump = chat.current_session.to_dict()
        blob = str(dump)
        self.assertNotIn('→ Write a.md', blob)
        self.assertNotIn('[write_file: a.md]', blob)
        chat._tmp.cleanup()


class TestWordStreaming(unittest.TestCase):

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

    def test_streaming_default_word(self):
        self.assertEqual(self.chat.config.get('streaming'), 'word')

    def test_partial_word_held_until_boundary(self):
        def run():
            self.ui.token('app')
            self.ui.token('rox ')
            self.ui.token('hard')
        value = self._capture(run)
        self.assertEqual(value, 'approx ')
        self.assertEqual(self.ui._word_buffer, 'hard')

    def test_no_assistant_prefix(self):
        value = self._capture(lambda: self.ui.token('hello '))
        self.assertNotIn('<<<', value)

    def test_flush_writes_remainder(self):
        def run():
            self.ui.token('app')
            self.ui.token('rox ')
            self.ui.token('hard')
            self.ui.flush()
        value = self._capture(run)
        self.assertEqual(value, 'approx hard')
        self.assertEqual(self.ui._word_buffer, '')

    def test_multi_word_token_flushes_through_last_space(self):
        def run():
            self.ui.token('word1 word2 par')
        value = self._capture(run)
        self.assertEqual(value, 'word1 word2 ')
        self.assertEqual(self.ui._word_buffer, 'par')

    def test_newline_flushes(self):
        def run():
            self.ui.token('line1\n')
            self.ui.token('par')
        value = self._capture(run)
        self.assertEqual(value, 'line1\n')
        self.assertEqual(self.ui._word_buffer, 'par')

    def test_footer_full_includes_speed(self):
        self.chat.config.set('verbosity.stats', 'all')
        value = self._capture(
            lambda: self.ui.footer(2.0, {'total': 100, 'out': 50}))
        self.assertIn('25.0 t/s', value)
        self.chat.config.set('verbosity.stats', 'footer')
        value = self._capture(
            lambda: self.ui.footer(2.0, {'total': 100, 'out': 50}))
        self.assertNotIn('t/s', value)

    def test_footer_paused_status(self):
        def run():
            self.ui.footer(3.0, {'total': 10}, status='paused')
        value = self._capture(run)
        self.assertIn('… Interrupted (3s, 10 tokens)', value)
        self.assertNotIn('Done', value)

    def test_footer_flushes_tail(self):
        def run():
            self.ui.token('hard')
            self.ui.footer(3.0, {'total': 10})
        value = self._capture(run)
        self.assertIn('hard', value)
        self.assertIn('✓ Done (3s, 10 tokens)', value)
        self.assertIn('hard\n', value)
        self.assertLess(value.index('hard'), value.index('Done (3s'))

    def test_footer_off_hides_stats(self):
        self.chat.config.set('verbosity.stats', 'off')
        def run():
            self.ui.footer(3.0, {'in': 12, 'out': 8})
        value = self._capture(run)
        self.assertIn('✓ Done', value)
        self.assertNotIn('(', value)

    def test_plain_streaming_writes_immediately(self):
        self.chat.config.set('streaming', 'plain')

        def run():
            self.ui.token('app')
            self.ui.token('rox ')
        self.assertEqual(self._capture(run), 'approx ')
        self.assertEqual(self.ui._word_buffer, '')

    def test_markdown_bold_across_flush_boundary(self):
        self.chat.config.set('streaming', 'markdown')

        def run():
            self.ui.token('**bo')
            self.ui.token('ld**: ok')
            self.ui.flush()
        value = self._capture(run)
        self.assertIn('bold', value)
        self.assertNotIn('*', value)

    def test_activity_flushes_pending_word(self):
        def run():
            self.ui.token('par')
            self.ui.activity('→', 'Write', 'a.md', ['+ hi'])
        value = self._capture(run)
        self.assertIn('par', value)
        self.assertIn('→ Write a.md', value)
        self.assertLess(value.index('par'), value.index('→ Write a.md'))

    def test_confirm_flushes_pending_word(self):
        def fake_input(prompt, *args, **kwargs):
            sys.stdout.write(prompt)
            return 'n'

        def run():
            self.ui.token('par')
            with patch('polyglav_core_repl_ui._key_input', side_effect=fake_input):
                self.ui.confirm('write_file', 'write_file a.md')
        value = self._capture(run)
        self.assertIn('par', value)
        self.assertIn('write_file a.md', value)
        self.assertLess(value.index('par'), value.index('write_file a.md'))

    def test_confirm_question_marks_start_of_line(self):
        def fake_input(prompt, *args, **kwargs):
            sys.stdout.write(prompt)
            return 'n'

        def run():
            with patch('polyglav_core_repl_ui._key_input', side_effect=fake_input):
                self.ui.confirm('write_file', 'write_file a.md')
        value = self._capture(run)
        self.assertIn('? write_file a.md - approve? [Y/n]', value)
        self.assertIn(ORANGE, value)
        self.assertNotIn('  ? ', value)

    def test_confirm_default_yes_on_empty(self):
        with patch('polyglav_core_repl_ui._key_input', return_value=''):
            self.assertTrue(self.ui.confirm('write_file', 'write_file a.md'))

    def test_confirm_no_on_n(self):
        with patch('polyglav_core_repl_ui._key_input', return_value='n'):
            self.assertFalse(self.ui.confirm('write_file', 'write_file a.md'))

    def test_confirm_hidden_input(self):
        self.chat.config.set('hide_confirm_input', True)
        with patch('polyglav_core_repl_ui._key_input', return_value='y') as keyed:
            self.assertTrue(self.ui.confirm('write_file', 'write_file a.md'))
        self.assertFalse(keyed.call_args.kwargs['echo'])

    def test_ask_uses_visible_input(self):
        self.chat.config.set('hide_confirm_input', True)
        with patch('polyglav.ui._hidden_input', side_effect=AssertionError(
                'hidden input used')):
            with patch('polyglav.ui.input', return_value='answer'):
                self.assertEqual(self.ui.ask('q'), 'answer')

    def test_confirm_raises_on_keyboard_interrupt(self):
        with patch('polyglav_core_repl_ui._key_input', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.ui.confirm('write_file', 'write_file a.md')

    def test_confirm_returns_false_on_eof(self):
        with patch('polyglav_core_repl_ui._key_input', side_effect=EOFError):
            self.assertFalse(self.ui.confirm('write_file', 'write_file a.md'))


class TestLinePrompts(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.ui = self.chat._ui

    def tearDown(self):
        self.ui._stop_spinner()
        self.chat._tmp.cleanup()

    def _capture(self, fn):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            fn()
        return out.getvalue()

    def _confirm(self, answers, label='write_file a.md'):
        with patch('polyglav_core_repl_ui._key_input', side_effect=list(answers)):
            return self.ui.confirm('write_file', label)

    def test_confirm_y_approves(self):
        self.assertTrue(self._confirm(['y']))

    def test_confirm_yes_approves(self):
        self.assertTrue(self._confirm(['yes']))

    def test_confirm_enter_approves(self):
        self.assertTrue(self._confirm(['']))

    def test_confirm_n_declines(self):
        self.assertFalse(self._confirm(['n']))

    def test_confirm_no_declines(self):
        self.assertFalse(self._confirm(['no']))

    def test_confirm_unknown_reprompts(self):
        self.assertFalse(self._confirm(['maybe', 'n']))

    def test_confirm_question_marks_start_of_line(self):
        def fake_input(prompt, *args, **kwargs):
            sys.stdout.write(prompt)
            return 'n'

        def run():
            with patch('polyglav_core_repl_ui._key_input', side_effect=fake_input):
                self.ui.confirm('write_file', 'write_file a.md')
        value = self._capture(run)
        self.assertIn('? write_file a.md - approve? [Y/n]', value)
        self.assertIn(ORANGE, value)
        self.assertNotIn('  ? ', value)

    def test_confirm_hidden_input(self):
        self.chat.config.set('hide_confirm_input', True)
        with patch('polyglav_core_repl_ui._key_input', return_value='y') as keyed:
            self.assertTrue(self.ui.confirm('write_file', 'write_file a.md'))
        self.assertFalse(keyed.call_args.kwargs['echo'])

    def test_confirm_timeout_denies(self):
        self.chat.config.set('hide_confirm_input', False)
        self.chat.config.set('confirm_timeout', 2)
        with patch('polyglav_core_repl_ui._key_input', return_value=None):
            value = self._capture(
                lambda: self.ui.confirm('write_file', 'write_file a.md'))
        self.assertIn('no answer in 2s, denied', value)

    def test_confirm_eof_denies(self):
        with patch('polyglav_core_repl_ui._key_input', side_effect=EOFError):
            self.assertFalse(self.ui.confirm('write_file', 'write_file a.md'))

    def test_confirm_keyboard_interrupt_reraises(self):
        with patch('polyglav_core_repl_ui._key_input', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.ui.confirm('write_file', 'write_file a.md')

    def test_confirm_decline_prints_nothing(self):
        with patch('polyglav_core_repl_ui._key_input', return_value='n'):
            value = self._capture(
                lambda: self.ui.confirm('write_file', 'write_file a.md'))
        self.assertNotIn('declined', value)

    def test_confirm_text_uses_single_key(self):
        with patch('polyglav_core_repl_ui._key_input', return_value='') as keyed:
            self.assertTrue(self.ui.confirm_text('Continue? [Y/n] ', 'y'))
        self.assertTrue(keyed.call_args.kwargs.get('echo'))

    def test_confirm_text_declines_on_n(self):
        with patch('polyglav_core_repl_ui._key_input', return_value='n'):
            self.assertFalse(self.ui.confirm_text('Continue? [Y/n] ', 'y'))

    def test_secret_masks_input(self):
        with patch('polyglav_core_repl_ui._hidden_input',
                   return_value='key-123') as hidden:
            self.assertEqual(self.ui.secret('API key: '), 'key-123')
        self.assertTrue(hidden.call_args.kwargs['mask'])

    def test_ask_digit_returns_option_text(self):
        with patch('polyglav.ui.input', return_value='2'):
            answer = self.ui.ask('which?', options=['a', 'b'])
        self.assertEqual(answer, 'b')

    def test_ask_out_of_range_digit_is_free_text(self):
        with patch('polyglav.ui.input', return_value='9'):
            answer = self.ui.ask('which?', options=['a', 'b'])
        self.assertEqual(answer, '9')

    def test_ask_non_digit_enters_free_text(self):
        with patch('polyglav.ui.input', return_value='my own answer'):
            answer = self.ui.ask('which?', options=['a', 'b'])
        self.assertEqual(answer, 'my own answer')

    def test_ask_enter_selects_first_option(self):
        with patch('polyglav.ui.input', return_value=''):
            self.assertEqual(self.ui.ask('which?', options=['a', 'b']), 'a')

    def test_ask_enter_without_options_returns_none(self):
        with patch('polyglav.ui.input', return_value=''):
            self.assertIsNone(self.ui.ask('which?'))

    def test_ask_ctrl_c_cancels_question(self):
        with patch('polyglav.ui.input', side_effect=KeyboardInterrupt):
            self.assertIsNone(self.ui.ask('which?', options=['a', 'b']))

    def test_ask_timeout_returns_none(self):
        self.chat.config.set('confirm_timeout', 2)
        with patch('polyglav.ui.select.select', return_value=([], [], [])):
            with patch('polyglav.ui.input', side_effect=AssertionError(
                    'input must not be called on timeout')):
                self.assertIsNone(self.ui.ask('which?', options=['a', 'b']))

    def test_ask_options_rendered_as_numbered_block(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('which?', options=['a', 'b']))
        self.assertIn('? which?', value)
        self.assertIn('  1) a  (default)', value)
        self.assertIn('  2) b', value)
        self.assertNotIn('  2) b  (default)', value)
        self.assertNotIn('(a) a', value)

    def test_ask_letter_returns_option_text(self):
        with patch('polyglav.ui.input', return_value='b'):
            answer = self.ui.ask('which?', options=['a', 'b'])
        self.assertEqual(answer, 'b')

    def test_ask_long_question_renders_numbered_list(self):
        question = 'x' * 70
        with patch('polyglav.ui.input', return_value='2'):
            value = self._capture(
                lambda: self.ui.ask(question, options=['a', 'b']))
        self.assertIn('1) a', value)
        self.assertIn('2) b', value)
        self.assertNotIn('(a) a', value)

    def test_ask_options_always_numbered(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('which?', options=['a', 'b']))
        self.assertIn('  1) a', value)

    def test_ask_answer_prompt_is_plain(self):
        with patch('polyglav.ui.input', return_value='1') as inp:
            self.ui.ask('which?', options=['a', 'b'])
        prompt = inp.call_args[0][0]
        self.assertEqual(prompt, '> ')
        self.assertNotIn('\033[', prompt)
        self.chat.config.set('mode', 'write')
        with patch('polyglav.ui.input', return_value='1') as inp:
            self.ui.ask('which?', options=['a', 'b'])
        self.assertEqual(inp.call_args[0][0], '> ')

    def test_ask_origin_prefix_present(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('which?', options=['a', 'b'],
                                    origin='other-session'))
        self.assertIn('[other-session] which?', value)

    def test_ask_question_on_own_line(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('which?', options=['a', 'b']))
        first = value.splitlines()[0]
        self.assertIn('? which?', first)
        self.assertNotIn('1) a', first)

    def test_ask_context_precedes_options(self):
        question = 'x' * 70
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask(question, context='CTX', options=['a', 'b']))
        self.assertLess(value.index('CTX'), value.index('1) a'))

    def test_ask_question_uses_orange(self):
        with patch('polyglav.ui.input', return_value='1'):
            value = self._capture(
                lambda: self.ui.ask('which?', options=['a', 'b']))
        first = value.splitlines()[0]
        self.assertIn(ORANGE, first)

    def test_ask_uses_visible_input_even_when_confirm_hidden(self):
        self.chat.config.set('hide_confirm_input', True)
        with patch('polyglav.ui._hidden_input', side_effect=AssertionError(
                'hidden input used')):
            with patch('polyglav.ui.input', return_value='answer'):
                self.assertEqual(self.ui.ask('q'), 'answer')

    def test_hidden_path_does_not_read_stdin(self):
        class _FakeTTY:
            def fileno(self):
                return 0

            def close(self):
                pass

        with patch('polyglav.ui._open_tty', return_value=_FakeTTY()):
            with patch('termios.tcgetattr',
                       return_value=[0, 0, 0, 0, 0, 0, []]):
                with patch('termios.tcsetattr'):
                    with patch('tty.setcbreak'):
                        with patch('polyglav.ui._read_key',
                                   side_effect=['y', '\r']):
                            with patch('polyglav.ui.sys.stdin') as stdin:
                                stdin.readline.side_effect = AssertionError(
                                    'stdin read')
                                stdin.fileno.side_effect = AssertionError(
                                    'stdin read')
                                self.assertEqual(
                                    _hidden_input('? ', 0.0), 'y')

    def test_hidden_input_masks_and_edits(self):
        class _FakeTTY:
            def fileno(self):
                return 0

            def close(self):
                pass

        out = io.StringIO()
        with patch('polyglav.ui._open_tty', return_value=_FakeTTY()):
            with patch('termios.tcgetattr',
                       return_value=[0, 0, 0, 0, 0, 0, []]):
                with patch('termios.tcsetattr'):
                    with patch('tty.setcbreak'):
                        with patch('polyglav.ui._read_key',
                                   side_effect=['a', 'b', '\x7f', 'c', '\r']):
                            with patch('sys.stdout', new=out):
                                value = _hidden_input('key: ', 0.0, mask=True)
        self.assertEqual(value, 'ac')
        self.assertIn('*', out.getvalue())


class TestReplColors(unittest.TestCase):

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

    def test_activity_dim(self):
        value = self._capture(
            lambda: self.ui.activity('→', 'Write', 'a.md', []))
        self.assertIn(DIM, value)

    def test_bash_activity_green(self):
        value = self._capture(
            lambda: self.ui.activity('$', 'Run', 'pytest', []))
        self.assertIn(GREEN, value)

    def test_tool_body_hidden_by_default(self):
        value = self._capture(lambda: (
            self.ui.activity('→', 'Write', 'a.md', ['+ secret']),
            self.ui.tool_result('+ secret')))
        self.assertNotIn('+ secret', value)
        self.assertIn('/print', value)
        self.assertIn(ITALIC_GRAY, value)

    def test_tool_result_hidden_by_default(self):
        value = self._capture(lambda: self.ui.tool_result('secret output'))
        self.assertNotIn('secret output', value)
        self.assertIn('/print', value)

    def test_tool_result_hidden_when_enabled(self):
        self.chat.config.set('verbosity.tools', 'all')
        value = self._capture(lambda: self.ui.tool_result('secret output'))
        self.assertNotIn('secret output', value)

    def test_tool_hint_once_per_session(self):
        self._capture(lambda: self.ui.tool_result('one'))
        value = self._capture(lambda: self.ui.tool_result('two'))
        self.assertNotIn('/print', value)

    def test_tool_error_red(self):
        value = self._capture(lambda: self.ui.tool_error('Error: boom'))
        self.assertIn(RED, value)

    def test_tool_error_result_prints_first_line_red(self):
        value = self._capture(
            lambda: self.ui.tool_error_result('$ cmd\nexit 1\nboom'))
        self.assertIn('$ cmd', value)
        self.assertNotIn('exit 1', value)
        self.assertIn(RED, value)

    def test_thinking_begin_is_quiet(self):
        self.chat.config.set('verbosity.thinking', 'all')
        value = self._capture(lambda: self.ui.thinking_begin())
        self.assertNotIn('- Thinking', value)
        self.ui._stop_spinner()

    def test_reasoning_body_dim(self):
        self.chat.config.set('verbosity.thinking', 'all')
        value = self._capture(lambda: self.ui.thinking('reason'))
        self.assertIn(DIM, value)

    def test_thought_counted_in_summary(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')

        def run():
            self.ui.turn_begin()
            self.ui.thinking_begin()
            self.ui.thinking_end(1.0)
            self.ui.footer(1.0, {'total': 42})
        value = self._capture(run)
        self.assertIn('1 thought', value)
        self.assertIn('✓ Done (1s, 42 tokens)', value)

    def test_status_line_starts_on_new_line_after_text(self):
        def run():
            self.ui.token('streamed text')
            self.ui.activity('→', 'Write', 'a.md', [])
        value = self._capture(run)
        self.assertIn('streamed text\n', value)


class TestCompactSteps(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()
        self.ui = self.chat._ui

    def tearDown(self):
        self.ui._stop_spinner()
        self.chat._tmp.cleanup()

    def _capture(self, fn):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            fn()
        return out.getvalue()

    def test_default_compact_mode(self):
        self.assertEqual(self.chat.config.get('verbosity'), 'normal')
        self.assertTrue(self.ui._compact_mode())

    def test_tool_counts_render_summary(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 42, True)
            self.ui.tool_begin('file_edit', 'write')
            self.ui.tool_end('file_edit', 'write', 84, True)
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 120, True)
            self.ui.footer(1.2, {'total': 246})
        value = self._capture(run)
        self.assertIn('~ 1 command, 1 edit, 1 read', value)
        self.assertNotIn('~ 1 command, 1 edit, 1 read (', value)
        self.assertIn('246 tokens', value)
        self.assertIn('✓ Done (1s, 246 tokens)', value)
        self.assertNotIn('$ Shell', value)

    def test_separators_do_not_count(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('call', 'call')
            self.ui.tool_end('call', 'call', 999, True)
            self.ui.tool_begin('ask', 'ask')
            self.ui.tool_end('ask', 'ask', 999, True)
            self.ui.footer(0.5, {})
        value = self._capture(run)
        self.assertNotIn('call', value)
        self.assertNotIn('question', value)
        self.assertIn('✓ Done (0s)', value)

    def test_call_prints_its_own_summary(self):
        self.chat.config.set('verbosity.stats', 'all')
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 10, True)
            self.ui.status_begin('Call writer', name='writer')
            self.ui.tool_begin('file_edit', 'write')
            self.ui.tool_end('file_edit', 'write', 20, True)
            self.ui.status_end('(2.0s, 20 tokens)')
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 30, True)
            self.ui.footer(3.0, {'total': 60})
        value = self._capture(run)
        self.assertIn('~ 1 command (', value)
        self.assertIn('↳ Call writer', value)
        self.assertIn('  ~ 1 edit (', value)
        self.assertIn('✓ Worked: writer', value)
        self.assertIn('~ 1 read (', value)
        self.assertIn('✓ Done (3s, 60 tokens)', value)

    def test_whitespace_token_keeps_summary_pending(self):
        self.ui.turn_begin()
        self.ui.tool_begin('run_command', 'exec')
        self.ui.tool_end('run_command', 'exec', 10, True)
        value = self._capture(lambda: self.ui.token('\n'))
        self.assertNotIn('~ 1 command', value)
        value = self._capture(lambda: self.ui.token('answer'))
        self.assertIn('~ 1 command', value)

    def test_hidden_thinking_keeps_summary_pending(self):
        self.chat.config.set('verbosity.thinking', 'off')

        def run():
            self.ui.turn_begin()
            self.ui.thinking_begin()
            self.ui.thinking('round one')
            self.ui.thinking_end(1.0)
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 10, True)
            self.ui.thinking_begin()
            self.ui.thinking('round two')
            self.ui.thinking_end(1.0)
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 10, True)
            self.ui.footer(2.0, {'total': 20})

        value = self._capture(run)
        self.assertEqual(value.count('~ '), 1)
        self.assertIn('~ 2 reads, 2 thoughts', value)

    def test_tool_note_flushes_summary_first(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 10, True)
            self.ui.tool_note('(empty file)')
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 10, True)
            self.ui.footer(1.0, {'total': 20})
        value = self._capture(run)
        self.assertEqual(value.count('~ 1 read'), 2)
        self.assertLess(value.index('~ 1 read'), value.index('(empty file)'))
        self.assertLess(value.index('(empty file)'),
                        value.index('~ 1 read', value.index('(empty file)')))
        self.assertNotIn('~ 2 reads', value)
        self.assertNotIn('\n\n', value)

    def test_tool_note_can_interrupt_thought_summary(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')

        def run():
            self.ui.turn_begin()
            self.ui.thinking_begin()
            self.ui.thinking('one')
            self.ui.thinking_end(1.0)
            self.ui.tool_begin('grep', 'read')
            self.ui.tool_end('grep', 'read', 10, True)
            self.ui.tool_note('(no matches for "x")')
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 10, True)
            self.ui.footer(1.0, {'total': 20})
        value = self._capture(run)
        self.assertLess(value.index('~ 1 read, 1 thought'),
                        value.index('(no matches for "x")'))
        self.assertIn('~ 1 read', value[value.index('(no matches for "x")'):])

    def test_tool_error_flushes_summary_first(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 10, False)
            self.ui.tool_error('Error: boom')
            self.ui.footer(1.0, {'total': 10})
        value = self._capture(run)
        self.assertIn('~ 1 command', value)
        self.assertLess(value.index('~ 1 command'),
                        value.index('Error: boom'))
        self.assertNotIn('\n\n', value)

    def test_tool_error_result_flushes_summary_first(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 10, False)
            self.ui.tool_error_result('boom output')
            self.ui.footer(1.0, {'total': 10})
        value = self._capture(run)
        self.assertIn('~ 1 command', value)
        self.assertLess(value.index('~ 1 command'),
                        value.index('boom output'))
        self.assertNotIn('\n\n', value)

    def test_emit_marks_line_ended(self):
        def run():
            self.ui._emit('line')
            self.ui._ensure_newline()
        self.assertEqual(self._capture(run), 'line\n')

    def test_compact_live_line_counts_active_thought(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        self.assertEqual(self.ui._spinner_text().strip(), '1 thought')
        self.ui.thinking_begin()
        self.assertEqual(self.ui._spinner_text().strip(), '1 thought')
        self.ui.thinking_end(1.0)
        self.assertEqual(self.ui._spinner_text().strip(), '1 thought')
        self.assertEqual(self.ui.step_counts(), {'thoughts': 1})
        self._capture(self.ui._flush_step)
        self.assertEqual(self.ui._spinner_text().strip(), '1 thought')

    def test_compact_live_line_prefers_explicit_frame_label(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        self.ui._step_frames[-1].label = 'Fetching models for opencode-go'
        self.assertEqual(self.ui._spinner_text().strip(),
                         'Fetching models for opencode-go')

    def test_compact_live_line_shows_tool_and_active_thought(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        self.ui.tool_begin('file_read', 'read')
        self.assertEqual(self.ui._spinner_text().strip(), '1 read')
        self.ui.thinking_begin()
        self.assertEqual(self.ui._spinner_text().strip(), '1 read, 1 thought')
        self.ui.thinking_end(1.0)
        self.assertEqual(self.ui._spinner_text().strip(), '1 read, 1 thought')
        self.assertEqual(self.ui.step_counts(), {'reads': 1, 'thoughts': 1})

    def test_compact_ask_calls_stay_uncounted(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        self.ui.thinking_begin()
        self.ui.thinking_end(1.0)
        self.ui.tool_begin('ask', 'ask')
        self.ui.tool_end('ask', 'ask', 10, True)
        self.ui.tool_begin('ask', 'ask')
        self.ui.tool_end('ask', 'ask', 10, True)
        self.assertEqual(self.ui._spinner_text().strip(), '1 thought')
        self.assertEqual(self.ui.step_counts(), {'thoughts': 1})

    def test_confirm_flushes_pending_summary_before_prompt(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        self.ui.thinking_begin()
        self.ui.thinking('reason')
        self.ui.thinking_end(1.0)
        out = io.StringIO()
        before = {}

        def fake_input(prompt, timeout, choices, default='y', echo=True):
            before['value'] = out.getvalue()
            return 'y'

        with patch('polyglav_core_repl_ui._key_input', side_effect=fake_input), \
             patch('sys.stdout', new=out):
            self.assertTrue(self.ui.confirm('run_command', 'Shell x'))
        self.assertIn('~ 1 thought', before['value'])
        self.assertNotIn('1 command', before['value'])
        self.assertIn('✓ approved', out.getvalue())
        self.assertLess(out.getvalue().index('~ 1 thought'),
                        out.getvalue().index('✓ approved'))
        self.ui._stop_spinner()

    def test_confirm_splits_summary_segments_in_sequence(self):
        self.chat.config.set('verbosity.thinking', 'off')
        self.chat.config.set('verbosity.tools', 'off')
        self.ui.turn_begin()
        out = io.StringIO()
        prompts = []
        answers = iter(['y', 'y'])

        def fake_input(prompt, timeout, choices, default='y', echo=True):
            prompts.append(out.getvalue())
            return next(answers)

        def run():
            self.ui.thinking_begin()
            self.ui.thinking('one')
            self.ui.thinking_end(1.0)
            self.ui.confirm('run_command', 'Shell x')
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 10, True)
            self.ui.thinking_begin()
            self.ui.thinking('two')
            self.ui.thinking_end(1.0)
            self.ui.confirm('file_edit', 'Edit a.md')
            self.ui.tool_begin('file_edit', 'write')
            self.ui.tool_end('file_edit', 'write', 5, True)
            self.ui.footer(2.0, {'total': 15})

        with patch.object(self.ui, '_start_spinner'), \
             patch('polyglav_core_repl_ui._key_input', side_effect=fake_input), \
             patch('sys.stdout', new=out):
            run()
        self.assertIn('~ 1 thought', prompts[0])
        self.assertNotIn('command', prompts[0])
        self.assertIn('~ 1 command, 1 thought', prompts[1])
        value = out.getvalue()
        self.assertIn('~ 1 edit', value)
        self.assertLess(value.index('~ 1 thought'),
                        value.index('✓ approved'))
        self.assertLess(value.index('✓ approved'),
                        value.index('~ 1 command, 1 thought'))

    def test_full_mode_keeps_thinking_label(self):
        self.chat.config.set('verbosity.tools', 'all')
        self.ui.turn_begin()
        self.ui._spinner_label = 'Thinking'
        self.assertEqual(self.ui._spinner_text(), 'Thinking')

    def test_live_counts_in_full_mode(self):
        self.chat.config.set('verbosity.tools', 'all')
        self.chat.config.set('verbosity.stats', 'off')
        self.ui.turn_begin()
        self.ui.status_begin('Delegate scan', name='scan')
        self.ui.tool_begin('file_read', 'read')
        self.assertEqual(self.ui._spinner_text().strip(), '1 read')
        self.ui.tool_begin('file_edit', 'write')
        self.assertEqual(self.ui._spinner_text().strip(),
                         '1 edit, 1 read')
        self.ui.status_end()

    def test_stage_summary_prints_in_full_mode(self):
        self.chat.config.set('verbosity.tools', 'all')

        def run():
            self.ui.turn_begin()
            self.ui.status_begin('Delegate scan', name='scan')
            self.ui.tool_begin('file_read', 'read')
            self.ui.tool_end('file_read', 'read', 40, True)
            self.ui.status_end('(1.0s, 40 tokens)')
        value = self._capture(run)
        self.assertIn('~ 1 read', value)
        self.assertIn('✓ Worked: scan (1.0s, 40 tokens)', value)

    def test_answer_flushes_summary_before_text(self):
        def run():
            self.ui.turn_begin()
            self.ui.tool_begin('run_command', 'exec')
            self.ui.tool_end('run_command', 'exec', 10, True)
            self.ui.token('answer text ')
        value = self._capture(run)
        self.assertLess(value.index('~ 1 command'), value.index('answer text'))

    def test_summary_glyph_is_tilde(self):
        self.assertEqual(self.ui._summary_glyph(), '~')

    def test_delegated_spinner_aligns_with_summary(self):
        self.chat.config.set('verbosity.thinking', 'off')
        with patch.object(self.ui, '_start_spinner'):
            self.ui.turn_begin()
            self.ui.status_begin('Call writer', name='writer')
            for _ in range(3):
                self.ui.tool_begin('file_read', 'read')
                self.ui.tool_end('file_read', 'read', 10, True)
        self.assertEqual(self.ui._spinner_line('⠹'),
                         '  ⠹ 3 reads')

        def end():
            self.ui.status_end()

        value = self._capture(end)
        self.assertIn('  ~ 3 reads', value)

    def test_pending_input_clears_echoed_status_row(self):
        out = io.StringIO()
        with patch.object(self.ui, '_status_columns', return_value=40), \
             patch('sys.stdout', new=out):
            with self.ui._spinner_lock:
                self.ui._draw_status_locked('  ⠹ 1 read')
            out.seek(0)
            out.truncate(0)
            self.ui._stdin_seen = False
            with patch.object(self.ui, '_stdin_pending', return_value=True):
                self.ui._clear_echoed_status_locked()
                value = out.getvalue()
                self.assertIn('\033[A\r', value)
                self.assertIn('\033[K', value)
                self.assertFalse(self.ui._status_visible)
                out.seek(0)
                out.truncate(0)
                self.ui._clear_echoed_status_locked()
                self.assertEqual(out.getvalue(), '')

    def test_prequeued_input_keeps_status_row(self):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            with self.ui._spinner_lock:
                self.ui._draw_status_locked('  ⠹ 1 read')
            out.seek(0)
            out.truncate(0)
            self.ui._stdin_seen = True
            with patch.object(self.ui, '_stdin_pending', return_value=True):
                self.ui._clear_echoed_status_locked()
                self.assertEqual(out.getvalue(), '')
                self.assertTrue(self.ui._status_visible)


if __name__ == '__main__':
    unittest.main()
