import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polyglav.config import Config
from polyglav.ui import DIM

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load():
    path = SRC / 'plugin.py'
    spec = importlib.util.spec_from_file_location(
        '_onboarding_plugin_under_test', str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plugin = _load()


class FakeEntry:
    def __init__(self, provider, last_used=''):
        self.provider = provider
        self.last_used = last_used


class FakeProviders:
    def __init__(self):
        self.entries = {}

    def all(self):
        return list(self.entries.values())


class FakeChat:
    def __init__(self, config):
        self.config = config
        self.providers = FakeProviders()
        self.current_session = SimpleNamespace(
            session_name='ses_test', mode='')
        self.banner_printed = False

    def print_banner(self):
        self.banner_printed = True
        print('Polyglav v0.59.0 /tmp')
        print('/help to list commands')

    def model_target(self):
        raw = str(self.config.get('model') or '')
        if '/' in raw:
            provider, _, model = raw.partition('/')
            return provider, '', model
        return 'ollama', '', raw


class TestOnboarding(unittest.TestCase):

    def setUp(self):
        self._old_global = Config.GLOBAL_DIR
        self.tmp = tempfile.TemporaryDirectory()
        Config.GLOBAL_DIR = Path(self.tmp.name) / 'global'
        self.config = Config(path=self.tmp.name)
        self._stdin = patch('sys.stdin')
        stdin = self._stdin.start()
        stdin.isatty.return_value = True
        self._colors = patch.object(plugin, 'colors_enabled', return_value=False)
        self._colors.start()

    def tearDown(self):
        self._colors.stop()
        self._stdin.stop()
        Config.GLOBAL_DIR = self._old_global
        self.tmp.cleanup()

    def _chat(self):
        return FakeChat(self.config)

    def _run(self, chat):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat)
        return ok, out.getvalue()

    def test_compose_prompt_includes_purpose_and_persona(self):
        prompt = plugin.compose_prompt('a CLI for widgets', 'You are Widget.')
        self.assertIn('You are Widget.', prompt)
        self.assertIn('Project purpose: a CLI for widgets', prompt)

    def test_compose_prompt_default_persona(self):
        prompt = plugin.compose_prompt('', '')
        self.assertIn(plugin.DEFAULT_PERSONA, prompt)

    def test_compose_prompt_guides_team_confirmation(self):
        prompt = plugin.compose_prompt('a CLI', 'You are Assistant.')
        self.assertIn('confirm the design', prompt)
        self.assertIn('hierarchical', prompt.lower())

    def test_should_run_without_config(self):
        self.assertTrue(plugin.should_run(self._chat()))

    def test_should_run_false_with_config(self):
        self.config.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.local_path.write_text('{}')
        self.assertFalse(plugin.should_run(self._chat()))

    def test_run_writes_default_prompt_and_config(self):
        chat = self._chat()
        ok, text = self._run(chat)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertIn(plugin.DEFAULT_PERSONA, self.config.get('system_prompt'))
        self.assertIn('Welcome to Polyglav', text)
        self.assertIn('Connection:', text)
        self.assertIn('System prompt:', text)
        self.assertIn('Verbosity (normal):', text)
        self.assertIn('Output log (off):', text)
        self.assertIn('Tools:', text)
        self.assertIn('○ Provider (none)', text)
        self.assertIn('○ Model (none)', text)
        self.assertIn('● Mode (read)', text)
        self.assertIn('/connect to add new', text)
        self.assertIn('/model to show or select', text)
        self.assertIn('/mode to show or switch', text)
        self.assertIn('/config system_prompt to show or change later', text)
        self.assertIn('/verbosity [normal/quiet/verbose] to show or change later',
                      text)
        self.assertIn('/verbosity subruns [off/summary/full]', text)
        self.assertIn('/config output_log [off/plain/ansi]', text)
        self.assertIn('/print', text)
        self.assertIn('/diff', text)
        self.assertIn('/config to show every setting', text)
        self.assertNotIn('Polyglav setup', text)
        self.assertTrue(chat.banner_printed)
        self.assertNotIn('Provider (ollama)', text)

    def test_run_shows_connected_provider_and_model(self):
        self.config.set('model', 'ollama/llama3.2', scope='local')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertIn('● Provider (ollama)', text)
        self.assertIn('● Model (ollama/llama3.2)', text)
        self.assertIn('/connect to change', text)

    def test_run_shows_provider_entry_without_model(self):
        chat = self._chat()
        chat.providers.entries['ollama'] = FakeEntry(
            'ollama', '2026-01-01T00:00:00+00:00')
        ok, text = self._run(chat)
        self.assertTrue(ok)
        self.assertIn('● Provider (ollama)', text)
        self.assertIn('○ Model (none)', text)

    def test_run_shows_current_prompt_and_does_not_overwrite(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertEqual(self.config.get('system_prompt'), 'Custom prompt.')
        self.assertIn('"Custom prompt."', text)
        self.assertTrue(self.config.local_path.exists())

    def test_run_hides_operating_block_from_prompt_line(self):
        self.config.set('system_prompt',
                        plugin.compose_prompt('a widget factory',
                                              'You are Widget.'),
                        scope='local')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertIn('You are Widget.', text)
        self.assertIn('Project purpose: a widget factory', text)
        self.assertNotIn('Delegate work bigger than one step', text)

    def test_run_shows_output_log_mode_and_saved_line(self):
        self.config.set('output_log', 'plain', scope='local')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertIn('Output log (plain):', text)
        self.assertIn('Saved output log to', text)
        self.assertIn('ses_test.txt', text)

    def test_run_ansi_output_log(self):
        self.config.set('output_log', 'ansi', scope='local')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertIn('Output log (ansi):', text)
        self.assertIn('Saved output log to', text)

    def test_run_quiet_and_verbose_verbosity_labels(self):
        self.config.set('verbosity', 'quiet', scope='local')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=True)
        text = out.getvalue()
        self.assertTrue(ok)
        self.assertIn('Verbosity (quiet):', text)

    def test_run_hints_are_dimmed(self):
        with patch.object(plugin, 'colors_enabled', return_value=True):
            ok, text = self._run(self._chat())
        self.assertTrue(ok)
        self.assertIn(DIM, text)
        self.assertIn(f'{DIM}/config system_prompt', text)

    def test_run_plain_when_colors_disabled(self):
        with patch.object(plugin, 'colors_enabled', return_value=False):
            ok, text = self._run(self._chat())
        self.assertTrue(ok)
        self.assertNotIn('\033[', text)

    def test_run_skips_when_configured(self):
        self.config.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.local_path.write_text('{}')
        self.assertFalse(plugin.run(self._chat()))
        self.assertFalse(self._run(self._chat())[0])

    def test_run_force_overrides_guard(self):
        self.config.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.local_path.write_text('{}')
        chat = self._chat()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(plugin.run(chat, force=True))

    def test_register_startup_appends_run(self):
        hooks = []
        plugin.register_startup(hooks)
        self.assertEqual(hooks, [plugin.run])

    def test_register_commands(self):
        class FakeRegistry:
            def __init__(self):
                self.commands = {}

            def register(self, name, handler=None, description=''):
                self.commands[name] = handler

        registry = FakeRegistry()
        plugin.register_commands(registry)
        self.assertIn('onboard', registry.commands)
        self.assertIn('init', registry.commands)


if __name__ == '__main__':
    unittest.main()


class TestInit(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(path=self.tmp.name)
        self.root = Path(self.tmp.name)
        (self.root / 'pyproject.toml').write_text('[project]\nname="x"\n')
        (self.root / 'src').mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_writes_agents_skeleton(self):
        ok, message = plugin.write_agents_md(self.config)
        self.assertTrue(ok)
        text = (self.root / 'AGENTS.md').read_text()
        self.assertIn('# AGENTS.md', text)
        self.assertIn('Python', text)
        self.assertIn('python -m unittest discover', text)
        self.assertIn('`src/`', text)
        self.assertIn('polyglav:init:start', message + text)

    def test_does_not_overwrite_without_force(self):
        (self.root / 'AGENTS.md').write_text('manual\n')
        ok, _ = plugin.write_agents_md(self.config)
        self.assertFalse(ok)
        self.assertEqual((self.root / 'AGENTS.md').read_text(), 'manual\n')

    def test_force_rewrites(self):
        (self.root / 'AGENTS.md').write_text('manual\n')
        ok, _ = plugin.write_agents_md(self.config, force=True)
        self.assertTrue(ok)
        self.assertIn('# AGENTS.md', (self.root / 'AGENTS.md').read_text())

    def test_update_refreshes_generated_block(self):
        (self.root / 'AGENTS.md').write_text('intro\n')
        plugin.write_agents_md(self.config, force=True)
        (self.root / 'AGENTS.md').write_text(
            (self.root / 'AGENTS.md').read_text() + '\nmanual footer\n')
        ok, _ = plugin.write_agents_md(self.config, update=True)
        self.assertTrue(ok)
        text = (self.root / 'AGENTS.md').read_text()
        self.assertIn('manual footer', text)
        self.assertIn('# AGENTS.md', text)
