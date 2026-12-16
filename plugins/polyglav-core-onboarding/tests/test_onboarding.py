import contextlib
import importlib.util
import io
import json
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

    def _run(self, chat, ask=None, force=False):
        if ask is None:
            ask = lambda prompt: ''
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=force, ask=ask)
        return ok, out.getvalue()

    def _local(self):
        return getattr(self.config, '_local_raw', None) or {}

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

    def test_run_first_run_prompts_and_writes_local_defaults(self):
        chat = self._chat()
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            return ''

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(prompts, [
            'System prompt (Enter keeps current): ',
            'Verbosity (quiet/normal/verbose) [normal]: ',
            'Output log (off/plain/ansi) [ansi]: ',
        ])
        local = self._local()
        self.assertIn(plugin.DEFAULT_PERSONA, local['system_prompt'])
        self.assertIn(plugin.OPERATING, local['system_prompt'])
        self.assertEqual(local['output_log'], 'ansi')
        self.assertNotIn('verbosity', local)
        self.assertNotIn('base_url', local)
        self.assertNotIn('model', local)
        self.assertNotIn('mode', local)
        self.assertIn('Welcome to Polyglav', text)
        self.assertIn('Connection:', text)
        self.assertIn('System prompt:', text)
        self.assertIn('Verbosity (normal):', text)
        self.assertIn('Output log (ansi):', text)
        self.assertIn('Tool output (hidden)', text)
        self.assertIn('Use /print to read a tool part and /diff for changed files.',
                      text)
        self.assertNotIn('Tools:', text)
        self.assertNotIn('Tool output is hidden.', text)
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
        self.assertIn('/config to show every setting', text)
        self.assertIn('Saved output log to', text)
        self.assertNotIn('Polyglav setup', text)
        self.assertTrue(chat.banner_printed)
        self.assertNotIn('Provider (ollama)', text)

    def test_run_global_system_prompt_is_default_not_saved_local(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        chat = self._chat()
        ok, text = self._run(chat, ask=lambda prompt: '')
        self.assertTrue(ok)
        self.assertIn('"Custom prompt."', text)
        self.assertEqual(self.config.get('system_prompt'), 'Custom prompt.')
        self.assertNotIn('system_prompt', self._local())
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(self._local().get('output_log'), 'ansi')

    def test_run_global_output_log_kept_not_saved_local(self):
        self.config.set('output_log', 'plain', scope='global')
        chat = self._chat()
        ok, text = self._run(chat, ask=lambda prompt: '')
        self.assertTrue(ok)
        self.assertIn('Output log (plain):', text)
        self.assertNotIn('output_log', self._local())
        self.assertIn('system_prompt', self._local())

    def test_run_creates_empty_local_config_when_all_defaults_match_global(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        self.config.set('verbosity', 'normal', scope='global')
        self.config.set('output_log', 'plain', scope='global')
        ok, text = self._run(self._chat(), ask=lambda prompt: '')
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(self._local(), {})
        self.assertIn('Saved project setup to', text)

    def test_run_invalid_values_warn_and_keep_current(self):
        chat = self._chat()

        def ask(prompt):
            if prompt.startswith('Verbosity'):
                return 'bogus'
            if prompt.startswith('Output log'):
                return 'bogus'
            return ''

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertIn('Unknown verbosity "bogus", keeping normal.', text)
        self.assertIn('Unknown output log "bogus", keeping ansi.', text)
        self.assertNotIn('verbosity', self._local())
        self.assertEqual(self._local()['output_log'], 'ansi')

    def test_active_onboard_overwrites_local_values(self):
        chat = self._chat()

        def ask(prompt):
            if prompt.startswith('System prompt'):
                return 'New prompt.'
            if prompt.startswith('Verbosity'):
                return 'quiet'
            if prompt.startswith('Output log'):
                return 'plain'
            return ''

        ok, text = self._run(chat, ask=ask, force=True)
        self.assertTrue(ok)
        local = self._local()
        self.assertTrue(local['system_prompt'].startswith('New prompt.'))
        self.assertIn(plugin.OPERATING, local['system_prompt'])
        self.assertEqual(local['verbosity'], 'quiet')
        self.assertEqual(local['output_log'], 'plain')
        self.assertIn('Verbosity (normal):', text)

    def test_active_onboard_resets_overrides_to_global_or_default(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        self.config.set('verbosity', 'normal', scope='global')
        self.config.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.local_path.write_text(json.dumps({
            'system_prompt': 'Local prompt.',
            'verbosity': 'quiet',
            'output_log': 'plain',
        }))
        self.config.reload()
        chat = self._chat()

        def ask(prompt):
            if prompt.startswith('System prompt'):
                return 'Custom prompt.'
            if prompt.startswith('Verbosity'):
                return 'normal'
            if prompt.startswith('Output log'):
                return 'off'
            return ''

        ok, text = self._run(chat, ask=ask, force=True)
        self.assertTrue(ok)
        local = self._local()
        self.assertNotIn('system_prompt', local)
        self.assertNotIn('verbosity', local)
        self.assertNotIn('output_log', local)
        self.assertIn('"Local prompt."', text)

    def test_run_shows_connected_provider_and_model(self):
        self.config.set('model', 'ollama/llama3.2', scope='local')
        chat = self._chat()
        ok, text = self._run(chat, ask=lambda prompt: '', force=True)
        self.assertTrue(ok)
        self.assertIn('● Provider (ollama)', text)
        self.assertIn('● Model (ollama/llama3.2)', text)
        self.assertIn('/connect to change', text)
        self.assertEqual(self._local().get('model'), 'ollama/llama3.2')

    def test_run_shows_provider_entry_without_model(self):
        chat = self._chat()
        chat.providers.entries['ollama'] = FakeEntry(
            'ollama', '2026-01-01T00:00:00+00:00')
        ok, text = self._run(chat, ask=lambda prompt: '')
        self.assertTrue(ok)
        self.assertIn('● Provider (ollama)', text)
        self.assertIn('○ Model (none)', text)

    def test_run_hides_operating_block_from_prompt_line(self):
        self.config.set('system_prompt',
                        plugin.compose_prompt('a widget factory',
                                              'You are Widget.'),
                        scope='local')
        chat = self._chat()
        ok, text = self._run(chat, ask=lambda prompt: '', force=True)
        self.assertTrue(ok)
        self.assertIn('You are Widget.', text)
        self.assertIn('Project purpose: a widget factory', text)
        self.assertNotIn('Delegate work bigger than one step', text)

    def test_run_prefills_system_prompt_when_ask_not_injected(self):
        chat = self._chat()
        out = io.StringIO()
        with patch.object(plugin, '_prefilled_input',
                          return_value=plugin.DEFAULT_PERSONA) as prefilled, \
             patch('builtins.input', side_effect=['', '']), \
             contextlib.redirect_stdout(out):
            ok = plugin.run(chat)
        self.assertTrue(ok)
        prefilled.assert_called_once_with(
            'System prompt: ', plugin.DEFAULT_PERSONA)

    def test_prefilled_input_works_without_get_pre_input_hook(self):
        class FakeReadline:
            def __init__(self):
                self.hook = None
                self.text = ''
                self.cleared = False

            def set_pre_input_hook(self, hook):
                self.hook = hook
                if hook is None:
                    self.cleared = True

            def insert_text(self, text):
                self.text += text

            def redisplay(self):
                pass

        fake = FakeReadline()

        def fake_input(prompt):
            if fake.hook is not None:
                fake.hook()
            return fake.text

        with patch.dict(sys.modules, {'readline': fake}), \
             patch('builtins.input', side_effect=fake_input):
            value = plugin._prefilled_input('System prompt: ', 'Default text')
        self.assertEqual(value, 'Default text')
        self.assertTrue(fake.cleared)
        self.assertEqual(fake.text, 'Default text')

    def test_prefilled_input_falls_back_without_readline_hooks(self):
        class FakeReadline:
            def insert_text(self, text):
                pass

        with patch.dict(sys.modules, {'readline': FakeReadline()}), \
             patch('builtins.input', return_value='typed') as inp:
            value = plugin._prefilled_input('Prompt: ', 'default')
        self.assertEqual(value, 'typed')
        inp.assert_called_once_with('Prompt: ')

    def test_ask_value_falls_back_when_prefill_fails(self):
        with patch.object(plugin, '_prefilled_input',
                          side_effect=RuntimeError('boom')), \
             patch('builtins.input', return_value='typed'):
            value = plugin._ask_value(
                None, 'Prompt: ', 'default', prefill=True)
        self.assertEqual(value, 'typed')

    def test_first_run_without_injected_ask_writes_local_config(self):
        chat = self._chat()
        out = io.StringIO()
        prompts = []

        def fake_input(prompt):
            prompts.append(prompt)
            return ''

        with patch('builtins.input', side_effect=fake_input), \
             contextlib.redirect_stdout(out):
            ok = plugin.run(chat)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(prompts, [
            'System prompt: ',
            'Verbosity (quiet/normal/verbose) [normal]: ',
            'Output log (off/plain/ansi) [ansi]: ',
        ])
        local = self._local()
        self.assertIn(plugin.DEFAULT_PERSONA, local['system_prompt'])
        self.assertEqual(local['output_log'], 'ansi')

    def test_run_hints_are_dimmed(self):
        with patch.object(plugin, 'colors_enabled', return_value=True):
            ok, text = self._run(self._chat(), ask=lambda prompt: '')
        self.assertTrue(ok)
        self.assertIn(DIM, text)
        self.assertIn(f'{DIM}/config system_prompt', text)

    def test_run_plain_when_colors_disabled(self):
        with patch.object(plugin, 'colors_enabled', return_value=False):
            ok, text = self._run(self._chat(), ask=lambda prompt: '')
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
        ok, text = self._run(chat, ask=lambda prompt: '', force=True)
        self.assertTrue(ok)
        self.assertIn('Saved project setup to', text)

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
