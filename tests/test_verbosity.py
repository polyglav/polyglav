import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polyglav.config import Config, output_log_mode, streaming_mode, verbosity_level


class TestVerbosityResolution(unittest.TestCase):

    def test_presets(self):
        quiet = {'verbosity': 'quiet'}
        self.assertEqual(verbosity_level(quiet, 'thinking'), 'off')
        self.assertEqual(verbosity_level(quiet, 'subruns'), 'off')
        self.assertEqual(verbosity_level(quiet, 'tools'), 'off')
        self.assertEqual(verbosity_level(quiet, 'stats'), 'off')
        normal = {'verbosity': 'normal'}
        self.assertEqual(verbosity_level(normal, 'thinking'), 'off')
        self.assertEqual(verbosity_level(normal, 'subruns'), 'summary')
        self.assertEqual(verbosity_level(normal, 'tools'), 'off')
        self.assertEqual(verbosity_level(normal, 'stats'), 'footer')
        verbose = {'verbosity': 'verbose'}
        self.assertEqual(verbosity_level(verbose, 'thinking'), 'all')
        self.assertEqual(verbosity_level(verbose, 'subruns'), 'full')
        self.assertEqual(verbosity_level(verbose, 'tools'), 'all')
        self.assertEqual(verbosity_level(verbose, 'stats'), 'all')

    def test_scoped_override_wins(self):
        config = {'verbosity': 'quiet', 'verbosity.tools': 'all'}
        self.assertEqual(verbosity_level(config, 'tools'), 'all')
        self.assertEqual(verbosity_level(config, 'thinking'), 'off')

    def test_inherit_uses_preset(self):
        config = {'verbosity': 'verbose', 'verbosity.tools': 'inherit'}
        self.assertEqual(verbosity_level(config, 'tools'), 'all')

    def test_invalid_values_fall_back(self):
        config = {'verbosity': 'nonsense', 'verbosity.tools': 'nonsense'}
        self.assertEqual(verbosity_level(config, 'tools'), 'off')
        self.assertEqual(verbosity_level(config, 'unknown'), 'off')
        self.assertEqual(verbosity_level(None, 'thinking'), 'off')
        self.assertEqual(verbosity_level(None, 'tools'), 'off')

    def test_old_values_are_not_migrated(self):
        for old in ('assistant', 'agent', 'summary', 'full'):
            self.assertEqual(
                verbosity_level({'verbosity.thinking': old}, 'thinking'),
                'off')
        for old in ('summary', 'full', 'on', 'off'):
            self.assertEqual(
                verbosity_level({'verbosity.tools': old}, 'tools'), 'off')
        for value in ('off', 'on', 'assistant', 'agent', 'all', 'full'):
            self.assertEqual(
                verbosity_level({'verbosity.output': value}, 'subruns'),
                'summary')

    def test_output_log_mode(self):
        self.assertEqual(output_log_mode({}), 'off')
        self.assertEqual(output_log_mode({'output_log': 'plain'}), 'plain')
        self.assertEqual(output_log_mode({'output_log': 'ansi'}), 'ansi')
        self.assertEqual(output_log_mode({'output_log': True}), 'off')
        self.assertEqual(output_log_mode({'output_log': 'bogus'}), 'off')

    def test_streaming_mode(self):
        self.assertEqual(streaming_mode({}), 'word')
        self.assertEqual(streaming_mode({'streaming': 'plain'}), 'plain')
        self.assertEqual(streaming_mode({'streaming': 'markdown'}), 'markdown')
        self.assertEqual(streaming_mode({'streaming': 'bogus'}), 'word')


class TestVerbosityRendering(unittest.TestCase):

    def setUp(self):
        from tests.helpers import make_chat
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

    def _thinking(self, scope):
        self.chat.config.set('verbosity.thinking', scope)
        return self._capture(lambda: (
            self.ui.thinking_begin(), self.ui.thinking('secret'),
            self.ui.thinking_end(1.0)))

    def test_thinking_off_hides_text(self):
        value = self._thinking('off')
        self.assertNotIn('secret', value)
        self.assertNotIn('Thought', value)

    def test_thinking_main_shows_root(self):
        value = self._thinking('main')
        self.assertIn('secret', value)
        self.assertIn('✓ Thought 1s', value)

    def test_thinking_main_includes_root_with_role(self):
        self.ui._loop.role = 'writer'
        try:
            self.assertIn('secret', self._thinking('main'))
        finally:
            self.ui._loop.role = ''

    def test_thinking_scope_for_role_subrun(self):
        self.ui._loop.role = 'writer'
        self.ui._loop._sub_run = True
        try:
            hidden = self._thinking('main')
            self.assertNotIn('secret', hidden)
            self.assertNotIn('Thought', hidden)
            shown = self._thinking('all')
            self.assertIn('secret', shown)
            self.assertIn('✓ Thought 1s', shown)
        finally:
            self.ui._loop.role = ''
            self.ui._loop._sub_run = False

    def test_thought_marker_shown_when_reasoning_hidden_and_tools_on(self):
        self.chat.config.set('verbosity.tools', 'all')
        value = self._thinking('off')
        self.assertNotIn('secret', value)
        self.assertIn('✓ Thought 1s', value)

    def test_subrun_thought_marker_respects_scope_and_tools(self):
        sub = self.ui.sub_ui(self.chat, role='writer')
        self.chat.config.set('verbosity.subruns', 'full')
        self.chat.config.set('verbosity.thinking', 'main')
        self.chat.config.set('verbosity.tools', 'off')
        value = self._capture(lambda: (
            sub.thinking_begin(), sub.thinking('secret'),
            sub.thinking_end(1.0)))
        self.assertNotIn('secret', value)
        self.assertNotIn('Thought', value)
        self.chat.config.set('verbosity.thinking', 'all')
        value = self._capture(lambda: (
            sub.thinking_begin(), sub.thinking('secret'),
            sub.thinking_end(1.0)))
        self.assertIn('secret', value)
        self.assertIn('✓ Thought 1s', value)
        self.chat.config.set('verbosity.thinking', 'main')
        self.chat.config.set('verbosity.tools', 'all')
        value = self._capture(lambda: sub.thinking_end(1.0))
        self.assertIn('  ✓ Thought 1s', value)

    def test_subruns_scope(self):
        self.chat.config.set('verbosity.subruns', 'off')
        self.assertNotIn('Draft', self._capture(
            lambda: self.ui.sub_result('[call writer] Draft', role='writer')))
        self.assertFalse(self.ui.output_visible())
        self.chat.config.set('verbosity.subruns', 'summary')
        self.assertIn('Draft', self._capture(
            lambda: self.ui.sub_result('[call writer] Draft', role='writer')))
        self.assertFalse(self.ui.output_visible())
        self.chat.config.set('verbosity.subruns', 'full')
        self.assertIn('Draft', self._capture(
            lambda: self.ui.sub_result('[delegate] Draft', role='')))
        self.assertTrue(self.ui.output_visible())

    def test_status_lines_show_regardless_of_subruns(self):
        self.chat.config.set('verbosity.subruns', 'off')
        value = self._capture(lambda: (
            self.ui.status_begin('Call writer', name='writer'),
            self.ui.status_end('(1s)')))
        self.assertIn('Call writer', value)
        self.assertIn('✓ Worked: writer (1s)', value)

    def test_tool_levels_never_print_contents(self):
        self.chat.config.set('verbosity.tools', 'off')
        value = self._capture(lambda: (
            self.ui.activity('→', 'Write', 'a.md', ['+ body']),
            self.ui.tool_status('file_write', 'a.md', ['+ body'])))
        self.assertEqual(value, '')
        self.chat.config.set('verbosity.tools', 'all')
        value = self._capture(lambda: (
            self.ui.activity('→', 'Write', 'a.md', ['+ body']),
            self.ui.tool_status('file_write', 'a.md', ['+ body'])))
        self.assertIn('→ Write a.md', value)
        self.assertIn('* file_write a.md', value)
        self.assertNotIn('+ body', value)
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.ui.tool_result('RESULT_BODY')
        self.assertNotIn('RESULT_BODY', out.getvalue())

    def test_tool_error_shows_first_line_only(self):
        self.chat.config.set('verbosity.tools', 'all')
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.ui.tool_error_result('Error: first\nsecond line')
        value = out.getvalue()
        self.assertIn('Error: first', value)
        self.assertNotIn('second line', value)

    def test_footer_levels(self):
        self.chat.config.set('verbosity.stats', 'off')
        value = self._capture(lambda: self.ui.footer(1.0, {'total': 42}))
        self.assertIn('✓ Done', value)
        self.assertNotIn('1s', value)
        self.chat.config.set('verbosity.stats', 'footer')
        value = self._capture(lambda: self.ui.footer(1.0, {'total': 42}))
        self.assertIn('✓ Done (1s, 42 tokens)', value)
        self.chat.config.set('verbosity.stats', 'all')
        value = self._capture(
            lambda: self.ui.footer(1.0, {'total': 42, 'out': 42}))
        self.assertIn('✓ Done (1s, 42 tokens,', value)
        self.assertIn('t/s', value)


class TestVerbosityMigration(unittest.TestCase):
    def setUp(self):
        self._old_global = Config.GLOBAL_DIR
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        Config.GLOBAL_DIR = self.root / 'global'

    def tearDown(self):
        Config.GLOBAL_DIR = self._old_global
        self._tmp.cleanup()

    def _config(self, data):
        local = self.root / '.polyglav'
        local.mkdir(parents=True, exist_ok=True)
        (local / 'config.json').write_text(json.dumps(data))
        return Config(path=str(self.root))

    def test_old_keys_are_ignored(self):
        config = self._config({'show_thinking': True,
                               'show_tool_output': True})
        self.assertIsNone(config.get('verbosity.thinking'))
        self.assertIsNone(config.get('verbosity.tools'))


if __name__ == '__main__':
    unittest.main()
