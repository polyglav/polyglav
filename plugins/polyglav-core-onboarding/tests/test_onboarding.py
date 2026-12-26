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
    def __init__(self, provider, last_used='', api_key=''):
        self.provider = provider
        self.last_used = last_used
        self.api_key = api_key


class FakeProviders:
    def __init__(self):
        self.entries = {}

    def all(self):
        return list(self.entries.values())

    def api_key_for(self, name):
        entry = self.entries.get(name)
        return str(getattr(entry, 'api_key', '') or '') if entry else ''


class FakeModels:
    def __init__(self):
        self.entries = []

    def all(self):
        return list(self.entries)


class FakeRegistry:
    def __init__(self, chat):
        self.chat = chat
        self.dispatched = []
        self.on_dispatch = None

    def dispatch(self, line):
        self.dispatched.append(line)
        if self.on_dispatch is not None:
            self.on_dispatch(line)
        self._apply(line)

    def _apply(self, line):
        config = self.chat.config
        text = str(line or '').strip()
        if text.startswith('/config system_prompt'):
            rest = text[len('/config system_prompt'):].strip()
            if rest:
                try:
                    value = json.loads(rest)
                except Exception:
                    value = rest
                config.set('system_prompt', value, scope='local')
        elif text.startswith('/verbosity'):
            rest = text[len('/verbosity'):].strip().split()
            if rest and rest[0] in plugin.VERBOSITY_VALUES:
                config.set('verbosity', rest[0], scope='local')
        elif text.startswith('/config output_log'):
            rest = text[len('/config output_log'):].strip().split()
            if rest:
                config.set('output_log', rest[0].lower(), scope='local')
        elif text.startswith('/model'):
            rest = text[len('/model'):].strip()
            if rest:
                config.set('model', rest, scope='local')


class FakeUI:
    def __init__(self, events):
        self.events = events
        self._step_frames = [SimpleNamespace(label='')]

    def _start_spinner(self, label=None):
        self.events.append(('start', label))

    def _stop_spinner(self):
        self.events.append(('stop', None))


class FakeChat:
    def __init__(self, config):
        self.config = config
        self.providers = FakeProviders()
        self.models = FakeModels()
        self.registry = FakeRegistry(self)
        self._model_cache = {}
        self.list_models_calls = []
        self.available_models = []
        self.list_models_error = None
        self.events = []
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

    def list_models(self, provider=None, base_url=None, api_key=None,
                    model=None):
        self.list_models_calls.append(provider)
        self.events.append(('fetch', provider))
        if self.list_models_error:
            return [], self.list_models_error
        return list(self.available_models), None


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
            ask = lambda prompt: None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = plugin.run(chat, force=force, ask=ask)
        return ok, out.getvalue()

    def _local(self):
        return getattr(self.config, '_local_raw', None) or {}

    def accept(self, prompt):
        return None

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
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(prompts, [
            '/connect ',
            '/model ',
            "/config system_prompt You are the assistant for this project "
            "and the user's single point of contact.",
            '/verbosity normal',
            '/config output_log ansi',
        ])
        local = self._local()
        self.assertIn(plugin.DEFAULT_PERSONA, local['system_prompt'])
        self.assertIn(plugin.OPERATING, local['system_prompt'])
        self.assertEqual(local['output_log'], 'ansi')
        self.assertNotIn('verbosity', local)
        self.assertNotIn('model', local)
        self.assertNotIn('base_url', local)
        self.assertNotIn('mode', local)
        self.assertIn('Welcome to Polyglav', text)
        self.assertIn('Connection:', text)
        self.assertIn('○ Provider (none)', text)
        self.assertIn('○ Model (none)', text)
        self.assertIn('● Mode (read)', text)
        self.assertIn('System prompt:', text)
        self.assertIn(plugin.SYSTEM_PROMPT_TEXT, text)
        self.assertIn('/config system_prompt to show or change later', text)
        self.assertLess(text.index(plugin.SYSTEM_PROMPT_TEXT),
                        text.index('/config system_prompt to show or change later'))
        self.assertIn('Verbosity:', text)
        self.assertIn('/verbosity [quiet/normal/verbose] to show or change later',
                      text)
        self.assertIn('Output log:', text)
        self.assertIn('/config output_log [off/plain/ansi] to show or change later',
                      text)
        self.assertIn('Tool output (hidden)', text)
        self.assertIn('Use /print to read a tool part and /diff for changed files.',
                      text)
        self.assertNotIn('Tools:', text)
        self.assertNotIn('Tool output is hidden.', text)
        self.assertIn('Saved output log to', text)
        self.assertNotIn('Polyglav setup', text)
        self.assertTrue(chat.banner_printed)
        self.assertIn('/connect', text)
        self.assertIn('/config system_prompt', text)

    def test_first_run_echoes_commands_in_magenta(self):
        from polyglav.ui import MAGENTA
        with patch.object(plugin, 'colors_enabled', return_value=True):
            ok, text = self._run(self._chat(), ask=lambda prompt: None)
        self.assertTrue(ok)
        self.assertIn(f'{MAGENTA}/connect', text)

    def test_run_global_system_prompt_is_default_not_saved_local(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            return None

        ok, text = self._run(self._chat(), ask=ask)
        self.assertTrue(ok)
        self.assertIn('/config system_prompt Custom prompt.', prompts)
        self.assertEqual(self.config.get('system_prompt'), 'Custom prompt.')
        self.assertNotIn('system_prompt', self._local())
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(self._local().get('output_log'), 'ansi')

    def test_run_global_output_log_kept_not_saved_local(self):
        self.config.set('output_log', 'plain', scope='global')
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            return None

        ok, text = self._run(self._chat(), ask=ask)
        self.assertTrue(ok)
        self.assertIn('/config output_log plain', prompts)
        self.assertNotIn('output_log', self._local())
        self.assertIn('system_prompt', self._local())

    def test_run_creates_empty_local_config_when_all_defaults_match_global(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        self.config.set('verbosity', 'normal', scope='global')
        self.config.set('output_log', 'plain', scope='global')
        ok, text = self._run(self._chat(), ask=lambda prompt: None)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        self.assertEqual(self._local(), {})
        self.assertIn('Saved project setup to', text)

    def test_run_invalid_raw_values_warn_and_keep_current(self):
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/verbosity'):
                return 'bogus'
            if prompt.startswith('/config output_log'):
                return 'bogus'
            return ''

        ok, text = self._run(self._chat(), ask=ask)
        self.assertTrue(ok)
        self.assertIn('Unknown verbosity "bogus", keeping normal.', text)
        self.assertIn('Unknown output log "bogus", keeping ansi.', text)
        self.assertNotIn('verbosity', self._local())
        self.assertEqual(self._local()['output_log'], 'ansi')

    def test_provider_with_key_used_selects_model_and_caches_models(self):
        chat = self._chat()
        chat.providers.entries['ollama'] = FakeEntry(
            'ollama', last_used='2026-02-01T00:00:00+00:00', api_key='')
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.available_models = ['deepseek-v4.1-flash', 'model-a']
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/model '):
                return '/model opencode-go/model-a'
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertIn('● Provider (opencode-go)', text)
        self.assertIn('○ Model (none)', text)
        self.assertNotIn('/connect ', prompts)
        self.assertIn('/model opencode-go/', prompts)
        self.assertEqual(chat.list_models_calls, ['opencode-go'])
        self.assertEqual(chat._model_cache['opencode-go'],
                         ['deepseek-v4.1-flash', 'model-a'])
        self.assertEqual(self._local().get('model'), 'opencode-go/model-a')
        self.assertIn('Fetching models for opencode-go ...', text)

    def test_model_fetch_uses_spinner_and_stops_on_error(self):
        chat = self._chat()
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.list_models_error = 'offline'
        ui = FakeUI(chat.events)
        chat._ui = ui

        def ask(prompt):
            if prompt.startswith('/model '):
                return ''
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        kinds = [kind for kind, _ in chat.events
                 if kind in ('start', 'fetch', 'stop')]
        self.assertEqual(kinds, ['start', 'fetch', 'stop'])
        start_label = next(label for kind, label in chat.events
                           if kind == 'start')
        self.assertEqual(start_label, 'Fetching models for opencode-go')
        self.assertEqual(ui._step_frames[0].label, '')
        self.assertNotIn('Fetching models for opencode-go ...', text)

    def test_model_prompt_re_prompts_on_incomplete_and_shows_available(self):
        chat = self._chat()
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.available_models = ['deepseek-v4.1-flash', 'model-a']
        prompts = []
        model_prompt_count = {'n': 0}

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/model '):
                model_prompt_count['n'] += 1
                if model_prompt_count['n'] == 1:
                    return None
                return '/model opencode-go/deepseek-v4.1-flash'
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertEqual(prompts.count('/model opencode-go/'), 2)
        self.assertIn(
            'Available models for opencode-go: deepseek-v4.1-flash, model-a.',
            text)
        self.assertEqual(self._local().get('model'),
                         'opencode-go/deepseek-v4.1-flash')

    def test_model_prompt_normalizes_doubled_slashes(self):
        chat = self._chat()
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.available_models = ['model-a']
        answers = iter(['//model opencode-go//',
                        '/model opencode-go/model-a'])

        def ask(prompt):
            if prompt.startswith('/model '):
                return next(answers)
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertIn('Available models for opencode-go: model-a.', text)
        self.assertNotIn('//model', text)
        self.assertEqual(self._local().get('model'),
                         'opencode-go/model-a')
        sent = [line for line in chat.registry.dispatched
                if line.startswith('/model')]
        self.assertEqual(sent, ['/model opencode-go/model-a'])

    def test_model_prompt_single_slash_re_prompts_and_can_skip(self):
        chat = self._chat()
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.available_models = ['model-a']
        answers = iter(['/', ''])

        def ask(prompt):
            if prompt.startswith('/model '):
                return next(answers)
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertIn('Available models for opencode-go: model-a.', text)
        self.assertNotIn('model', self._local())
        self.assertEqual(
            [line for line in chat.registry.dispatched
             if line.startswith('/model')],
            [])

    def test_model_prompt_clear_line_skips(self):
        chat = self._chat()
        chat.providers.entries['opencode-go'] = FakeEntry(
            'opencode-go', last_used='2026-01-01T00:00:00+00:00',
            api_key='secret')
        chat.available_models = ['model-a']

        def ask(prompt):
            if prompt.startswith('/model '):
                return ''
            return None

        ok, _text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertNotIn('model', self._local())

    def test_missing_provider_connect_does_not_reprint_filled_provider(self):
        chat = self._chat()

        def on_dispatch(line):
            if line.startswith('/connect'):
                chat.providers.entries['opencode-go'] = FakeEntry(
                    'opencode-go', last_used='2026-01-01T00:00:00+00:00',
                    api_key='secret')

        chat.registry.on_dispatch = on_dispatch

        def ask(prompt):
            if prompt == '/connect ':
                return '/connect opencode-go'
            if prompt.startswith('/model '):
                return '/model opencode-go/model-a'
            return None

        ok, text = self._run(chat, ask=ask)
        self.assertTrue(ok)
        self.assertEqual(text.count('Provider (none)'), 1)
        self.assertNotIn('● Provider (opencode-go)', text)
        self.assertNotIn('Provider (opencode-go)', text)
        self.assertIn('○ Model (none)', text)
        self.assertIn('/connect opencode-go\n\n○ Model (none)', text)
        self.assertIn('/model opencode-go/model-a\n\n● Mode (read)', text)
        self.assertEqual(self._local().get('model'), 'opencode-go/model-a')

    def test_active_onboard_overwrites_raw_values(self):
        def ask(prompt):
            if prompt.startswith('/connect'):
                return ''
            if prompt.startswith('/model'):
                return ''
            if prompt.startswith('/config system_prompt'):
                return 'New prompt.'
            if prompt.startswith('/verbosity'):
                return 'quiet'
            if prompt.startswith('/config output_log'):
                return 'plain'
            return None

        ok, text = self._run(self._chat(), ask=ask, force=True)
        self.assertTrue(ok)
        local = self._local()
        self.assertTrue(local['system_prompt'].startswith('New prompt.'))
        self.assertIn(plugin.OPERATING, local['system_prompt'])
        self.assertEqual(local['verbosity'], 'quiet')
        self.assertEqual(local['output_log'], 'plain')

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

        def ask(prompt):
            if prompt.startswith('/connect'):
                return ''
            if prompt.startswith('/model'):
                return ''
            if prompt.startswith('/config system_prompt'):
                return '/config system_prompt Custom prompt.'
            if prompt.startswith('/verbosity'):
                return '/verbosity normal'
            if prompt.startswith('/config output_log'):
                return '/config output_log off'
            return None

        ok, text = self._run(self._chat(), ask=ask, force=True)
        self.assertTrue(ok)
        local = self._local()
        self.assertNotIn('system_prompt', local)
        self.assertNotIn('verbosity', local)
        self.assertNotIn('output_log', local)

    def test_active_onboard_resets_overrides_with_global_prompt(self):
        self.config.set('system_prompt', 'Custom prompt.', scope='global')
        self.config.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.local_path.write_text(json.dumps({
            'system_prompt': 'Local prompt.',
        }))
        self.config.reload()
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/connect'):
                return ''
            if prompt.startswith('/model'):
                return ''
            if prompt.startswith('/config system_prompt'):
                return '/config system_prompt Custom prompt.'
            if prompt.startswith('/verbosity'):
                return '/verbosity normal'
            if prompt.startswith('/config output_log'):
                return '/config output_log ansi'
            return None

        ok, _text = self._run(self._chat(), ask=ask, force=True)
        self.assertTrue(ok)
        self.assertIn('/config system_prompt Local prompt.', prompts)
        self.assertNotIn('system_prompt', self._local())

    def test_system_prompt_command_preserves_operating_guidance(self):
        self.config.set('system_prompt',
                        plugin.compose_prompt('a widget factory',
                                              'You are Widget.'),
                        scope='local')
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/connect'):
                return ''
            if prompt.startswith('/model'):
                return ''
            return None

        ok, text = self._run(self._chat(), ask=ask, force=True)
        self.assertTrue(ok)
        self.assertIn('You are Widget.', prompts[2])
        self.assertIn('Project purpose: a widget factory', prompts[2])
        self.assertNotIn(plugin.OPERATING, prompts[2])
        stored = self._local()['system_prompt']
        self.assertIn('You are Widget.', stored)
        self.assertIn('Project purpose: a widget factory', stored)
        self.assertIn(plugin.OPERATING, stored)
        self.assertNotIn(plugin.OPERATING, text)

    def test_multiline_system_prompt_command_is_json_quoted(self):
        self.config.set('system_prompt',
                        plugin.compose_prompt('a widget factory', 'You are Widget.'),
                        scope='local')
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            if prompt.startswith('/connect'):
                return ''
            if prompt.startswith('/model'):
                return ''
            return None

        ok, _text = self._run(self._chat(), ask=ask, force=True)
        self.assertTrue(ok)
        self.assertTrue(prompts[2].startswith('/config system_prompt "'))
        self.assertIn('\\n\\nProject purpose: a widget factory', prompts[2])

    def test_run_prefills_commands_when_ask_not_injected(self):
        chat = self._chat()
        calls = []

        def prefilled(prompt, default):
            calls.append((prompt, default))
            return ''

        out = io.StringIO()
        with patch.object(plugin, '_prefilled_input', side_effect=prefilled), \
             contextlib.redirect_stdout(out):
            ok = plugin.run(chat)
        self.assertTrue(ok)
        self.assertEqual(calls, [
            ('', '/connect '),
            ('', '/model '),
            ('', "/config system_prompt You are the assistant for this project "
                 "and the user's single point of contact."),
            ('', '/verbosity normal'),
            ('', '/config output_log ansi'),
        ])
        self.assertTrue(self.config.local_path.exists())
        self.assertIn(plugin.DEFAULT_PERSONA,
                      self._local()['system_prompt'])
        self.assertEqual(self._local()['output_log'], 'ansi')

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

    def test_prefilled_input_uses_startup_hook(self):
        class FakeReadline:
            def __init__(self):
                self.startup = None
                self.pre_input = None
                self.text = ''
                self.cleared = False
                self.redisplayed = False

            def set_startup_hook(self, hook):
                self.startup = hook
                if hook is None:
                    self.cleared = True

            def set_pre_input_hook(self, hook):
                self.pre_input = hook

            def insert_text(self, text):
                self.text += text

            def redisplay(self):
                self.redisplayed = True

        fake = FakeReadline()

        def fake_input(prompt):
            if fake.startup is not None:
                fake.startup()
            return fake.text

        with patch.dict(sys.modules, {'readline': fake}), \
             patch('builtins.input', side_effect=fake_input):
            value = plugin._prefilled_input('', '/model opencode-go/')
        self.assertEqual(value, '/model opencode-go/')
        self.assertTrue(fake.cleared)
        self.assertIsNone(fake.pre_input)
        self.assertFalse(fake.redisplayed)

    def test_prefilled_input_uses_pre_input_hook_when_startup_skipped(self):
        class FakeReadline:
            __doc__ = 'Importing this module enables command line editing using libedit readline.'

            def __init__(self):
                self.startup = None
                self.pre_input = None
                self.text = ''
                self.cleared = []
                self.redisplayed = False

            def set_startup_hook(self, hook):
                self.startup = hook
                if hook is None:
                    self.cleared.append('startup')

            def set_pre_input_hook(self, hook):
                self.pre_input = hook
                if hook is None:
                    self.cleared.append('pre_input')

            def insert_text(self, text):
                self.text += text

            def redisplay(self):
                self.redisplayed = True

        fake = FakeReadline()

        def fake_input(prompt):
            if fake.pre_input is not None:
                fake.pre_input()
            return fake.text

        with patch.dict(sys.modules, {'readline': fake}), \
             patch('builtins.input', side_effect=fake_input):
            value = plugin._prefilled_input('', '/model opencode-go/')
        self.assertEqual(value, '/model opencode-go/')
        self.assertTrue(fake.redisplayed)
        self.assertEqual(sorted(fake.cleared), ['pre_input', 'startup'])
        self.assertIsNone(fake.startup)
        self.assertIsNone(fake.pre_input)

    def test_prefilled_input_inserts_once_when_both_hooks_fire(self):
        class FakeReadline:
            def __init__(self):
                self.startup = None
                self.pre_input = None
                self.text = ''
                self.redisplayed = False

            def set_startup_hook(self, hook):
                self.startup = hook

            def set_pre_input_hook(self, hook):
                self.pre_input = hook

            def insert_text(self, text):
                self.text += text

            def redisplay(self):
                self.redisplayed = True

        fake = FakeReadline()

        def fake_input(prompt):
            if fake.startup is not None:
                fake.startup()
            if fake.pre_input is not None:
                fake.pre_input()
            return fake.text

        with patch.dict(sys.modules, {'readline': fake}), \
             patch('builtins.input', side_effect=fake_input):
            value = plugin._prefilled_input('', '/verbosity normal')
        self.assertEqual(value, '/verbosity normal')
        self.assertEqual(fake.text, '/verbosity normal')
        self.assertTrue(fake.redisplayed)

    def test_prefilled_input_falls_back_without_readline_hooks(self):
        class FakeReadline:
            def insert_text(self, text):
                pass

        with patch.dict(sys.modules, {'readline': FakeReadline()}), \
             patch('builtins.input', return_value='typed') as inp:
            value = plugin._prefilled_input('Prompt: ', 'default')
        self.assertEqual(value, 'typed')
        inp.assert_called_once_with('Prompt: ')

    def test_prompt_command_falls_back_when_prefill_fails(self):
        with patch.object(plugin, '_prefilled_input',
                          side_effect=RuntimeError('boom')), \
             patch('builtins.input', return_value='typed'):
            value = plugin._prompt_command(None, '/command')
        self.assertEqual(value, 'typed')

    def test_first_run_without_injected_ask_writes_local_config(self):
        chat = self._chat()
        out = io.StringIO()
        with patch('builtins.input', side_effect=['', '', '', '', '']), \
             contextlib.redirect_stdout(out):
            ok = plugin.run(chat)
        self.assertTrue(ok)
        self.assertTrue(self.config.local_path.exists())
        local = self._local()
        self.assertIn(plugin.DEFAULT_PERSONA, local['system_prompt'])
        self.assertEqual(local['output_log'], 'ansi')

    def test_run_hints_are_dimmed(self):
        with patch.object(plugin, 'colors_enabled', return_value=True):
            ok, text = self._run(self._chat(), ask=lambda prompt: None)
        self.assertTrue(ok)
        self.assertIn(DIM, text)
        self.assertIn(f'{DIM}/config system_prompt', text)

    def test_run_plain_when_colors_disabled(self):
        with patch.object(plugin, 'colors_enabled', return_value=False):
            ok, text = self._run(self._chat(), ask=lambda prompt: None)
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
        ok, text = self._run(chat, ask=lambda prompt: None, force=True)
        self.assertTrue(ok)
        self.assertIn('Saved project setup to', text)

    def test_web_section_shows_default_and_available_providers(self):
        chat = self._chat()
        web = SimpleNamespace(
            status=lambda config: {
                'label': 'web scraping', 'default_label': 'web scraping',
                'configured': '', 'provider': 'duckduckgo'},
            search_provider_names=lambda: ['duckduckgo'])
        infos = [
            SimpleNamespace(status='loaded', name='polyglav-core-web-ddg',
                            provides={'search': [{
                                'name': 'duckduckgo',
                                'label': 'web scraping',
                                'default': True}]}),
            SimpleNamespace(status='disabled',
                            name='polyglav-core-web-tavily',
                            provides={'search': [{
                                'name': 'tavily', 'label': 'Tavily'}]}),
        ]
        chat._plugin_manager = SimpleNamespace(
            service=lambda name: web if name == 'web' else None,
            status=lambda: infos)
        ok, text = self._run(chat, ask=lambda prompt: None)
        self.assertTrue(ok)
        self.assertIn('Web search:', text)
        self.assertIn('Web search (web scraping, default)', text)
        self.assertIn('Tavily', text)
        self.assertIn('/plugins enable polyglav-core-web-tavily', text)
        self.assertNotIn('duckduckgo', text.lower())

    def test_web_section_configured_provider(self):
        chat = self._chat()
        web = SimpleNamespace(
            status=lambda config: {
                'label': 'Tavily', 'default_label': 'web scraping',
                'configured': 'tavily', 'provider': 'tavily'},
            search_provider_names=lambda: ['duckduckgo', 'tavily'])
        chat._plugin_manager = SimpleNamespace(
            service=lambda name: web if name == 'web' else None,
            status=lambda: [])
        ok, text = self._run(chat, ask=lambda prompt: None)
        self.assertIn('Web search (Tavily)', text)
        self.assertNotIn('Tavily (default)', text)

    def test_web_section_skipped_without_service(self):
        ok, text = self._run(self._chat(), ask=lambda prompt: None)
        self.assertNotIn('Web search:', text)

    def test_web_section_provider_agnostic_when_default_disabled(self):
        chat = self._chat()
        web = SimpleNamespace(
            status=lambda config: {
                'label': '', 'default_label': '', 'configured': '',
                'provider': ''},
            search_provider_names=lambda: [])
        infos = [SimpleNamespace(
            status='disabled', name='polyglav-core-web-ddg',
            provides={'search': [{
                'name': 'duckduckgo', 'label': 'web scraping',
                'default': True}]})]
        chat._plugin_manager = SimpleNamespace(
            service=lambda name: web if name == 'web' else None,
            status=lambda: infos)
        ok, text = self._run(chat, ask=lambda prompt: None)
        self.assertIn('web scraping unavailable', text)
        self.assertNotIn('duckduckgo', text.lower())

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
