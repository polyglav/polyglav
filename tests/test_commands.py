import unittest
import io
import json
from unittest.mock import MagicMock, patch

from polyglav.engine import TurnResult
from tests.helpers import make_chat


class TestToolCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def _global_raw(self):
        p = self.chat.config.global_path
        return json.loads(p.read_text()) if p.exists() else {}

    def _local_raw(self):
        p = self.chat.config.local_path
        return json.loads(p.read_text()) if p.exists() else {}

    def _search_service(self):
        return self.chat._plugin_manager.service('search')

    def test_help_lists_tools(self):
        output = self._dispatch('/help')
        self.assertIn('Available tools:', output)
        self.assertIn('web_search', output)
        self.assertIn('Use /help <tool> for details', output)

    def test_help_lists_aliases_inline(self):
        output = self._dispatch('/help')
        self.assertIn('/exit, /quit', output)
        self.assertNotIn('/exit, /quit, /q', output)
        self.assertNotIn('/help, /h', output)
        self.assertNotIn('aliases:', output)

    def test_help_shows_subcommands(self):
        output = self._dispatch('/help')
        self.assertIn('new', output)
        self.assertIn('Start a new session', output)
        self.assertIn('load', output)
        self.assertIn('List saved sessions', output)

    def test_help_subcommand_indent(self):
        output = self._dispatch('/help')
        self.assertIn('\n    new', output)

    def test_help_subcommands_sorted(self):
        output = self._dispatch('/help sessions')
        rows = [line.strip().split()[0] for line in output.splitlines()
                if line.startswith('    ') and line.strip()]
        self.assertEqual(rows, sorted(rows))
        self.assertEqual(rows, ['delete', 'export', 'import', 'list', 'preview', 'prune'])

    def test_help_lists_tools(self):
        self.chat.config.set('mode', 'write')
        output = self._dispatch('/help')
        self.assertIn('Available tools:', output)
        self.assertIn('\n  run_command', output)
        self.assertIn('Run a shell command', output)
        self.assertIn('Find files matching a glob pattern', output)
        self.assertNotIn('[exec · bash: ask]', output)

    def test_help_tool_detail(self):
        output = self._dispatch('/help read_file')
        self.assertIn('category: read', output)
        self.assertIn('path (required)', output)
        self.assertIn('offset (optional)', output)

    def test_help_tool_detail_has_permission(self):
        self.chat.config.set('mode', 'write')
        output = self._dispatch('/help run_command')
        self.assertIn('category: exec', output)
        self.assertIn('permission: bash: ask', output)
        self.assertIn('command (required)', output)

    def test_help_command_by_name(self):
        output = self._dispatch('/help session')
        self.assertIn('Start a new session', output)

    def test_help_alias_resolution(self):
        output = self._dispatch('/help quit')
        self.assertIn('Exit the REPL', output)

    def test_help_unknown(self):
        output = self._dispatch('/help nosuch')
        self.assertIn('No help available for "nosuch"', output)

    def test_session_no_args_shows_current(self):
        output = self._dispatch('/session')
        self.assertIn('Current session:', output)
        self.assertIn('ctx ', output)

    def test_sessions_no_args_lists(self):
        s = self.chat.sessions.create('saved1')
        s.add_user('x')
        self.chat.sessions.save(s)
        output = self._dispatch('/sessions')
        self.assertIn('saved1', output)

    def test_session_new_switches_current_session(self):
        old = self.chat.current_session
        self._dispatch('/session new')
        self.assertIsNot(self.chat.current_session, old)
        self.assertEqual(self.chat.current_session.turns, [])

    def test_session_load_switches_current_session(self):
        old = self.chat.current_session
        s = self.chat.sessions.create('saved1')
        s.add_user('hello from saved session')
        self.chat.sessions.save(s)
        with patch('builtins.input', return_value='n'):
            self._dispatch('/session load saved1')
        self.assertIsNot(self.chat.current_session, old)
        texts = [p['text'] for t in self.chat.current_session.turns
                 for p in t.get('parts') or []]
        self.assertEqual(texts, ['hello from saved session', '/session load saved1'])

    def test_session_load_shows_context_size(self):
        s = self.chat.sessions.create('saved2')
        s.add_user('hello world')
        self.chat.sessions.save(s)
        with patch('builtins.input', return_value='n'):
            output = self._dispatch('/session load saved2')
        self.assertIn('messages', output)
        self.assertIn('ctx ', output)

    def test_session_load_not_found(self):
        output = self._dispatch('/session load nosuch')
        self.assertIn('Session not found: nosuch', output)

    def test_session_load_offers_compact(self):
        s = self.chat.sessions.create('big1')
        s.add_user('x')
        self.chat.sessions.save(s)
        self.chat.compact_session = unittest.mock.MagicMock()
        with patch('builtins.input', return_value='y'):
            self._dispatch('/session load big1')
        self.chat.compact_session.assert_called_once()

    def test_session_load_declines_compact(self):
        s = self.chat.sessions.create('big2')
        s.add_user('x')
        self.chat.sessions.save(s)
        self.chat.compact_session = unittest.mock.MagicMock()
        with patch('builtins.input', return_value='n'):
            self._dispatch('/session load big2')
        self.chat.compact_session.assert_not_called()

    def test_session_preview_does_not_switch_current(self):
        old = self.chat.current_session
        s = self.chat.sessions.create('pv1')
        s.add_user('hello')
        s.add_tool('web_search', {})
        self.chat.sessions.save(s)
        output = self._dispatch('/sessions preview pv1')
        self.assertIs(self.chat.current_session, old)
        self.assertIn('1 turns', output)
        self.assertIn('web_search', output)

    def test_session_preview_not_found(self):
        output = self._dispatch('/sessions preview nosuch')
        self.assertIn('Session not found: nosuch', output)

    def test_compact_dispatch_calls_compaction(self):
        self.chat.compact_session = unittest.mock.MagicMock()
        self._dispatch('/compact')
        self.chat.compact_session.assert_called_once()

    def test_version_prints_version(self):
        from polyglav import get_version
        output = self._dispatch('/version')
        self.assertIn(get_version(), output)

    def test_config_listing_sorted(self):
        output = self._dispatch('/config')
        groups = {}
        current = ''
        for line in output.splitlines():
            if line and not line.startswith(' ') and line.endswith(':'):
                current = line[:-1]
                groups.setdefault(current, [])
            elif line.startswith('  ') and not line.startswith('    '):
                groups.setdefault(current, []).append(
                    line.strip().split()[0].rstrip(':'))
        for keys in groups.values():
            self.assertEqual(keys, sorted(keys))

    def test_config_listing_hides_descriptions(self):
        output = self._dispatch('/config')
        self.assertNotIn('Sampling temperature', output)
        self.assertNotIn('default:', output)

    def test_config_key_shows_description(self):
        output = self._dispatch('/config temperature')
        self.assertIn('temperature: 0.7', output)
        self.assertIn('Sampling temperature', output)

    def test_config_key_shows_default(self):
        self.chat.config.set('temperature', 0.3)
        output = self._dispatch('/config temperature')
        self.assertIn('temperature: 0.3', output)
        self.assertIn('default: 0.7', output)

    def test_config_verbose_shows_descriptions(self):
        output = self._dispatch('/config --verbose')
        self.assertIn('Sampling temperature', output)

    def test_config_verbose_shows_defaults(self):
        output = self._dispatch('/config --verbose')
        self.assertIn('default: 0.7', output)

    def test_config_listing_groups_by_owner(self):
        output = self._dispatch('/config')
        self.assertIn('core:', output)
        self.assertIn('polyglav-core-web:', output)

    def test_config_json_output(self):
        output = self._dispatch('/config --json')
        data = json.loads(output)
        self.assertIn('core', data)
        self.assertIn('model', data['core'])

    def test_config_listing_blocks_long_values(self):
        output = self._dispatch('/config')
        self.assertIn('\n    value: ', output)
        self.assertIn('\n    source: default', output)
        self.assertNotIn('\n    description: ', output)

    def test_config_listing_sorts_extra_key(self):
        output = self._dispatch('/config')
        self.assertLess(output.index('base_url'), output.index('provider'))

    def test_config_parses_json_list(self):
        self._dispatch('/config tools.deny ["run_command", "web_search"]')
        self.assertEqual(self.chat.config.get('tools.deny'),
                         ['run_command', 'web_search'])

    def test_config_parses_numbers(self):
        self._dispatch('/config temperature 0.3')
        self._dispatch('/config max_tokens 4096')
        self.assertEqual(self.chat.config.get('temperature'), 0.3)
        self.assertEqual(self.chat.config.get('max_tokens'), 4096)

    def test_config_add_item(self):
        self.chat.config.set('tools.deny', ['run_command'])
        self._dispatch('/config tools.deny -a write_file')
        self.assertIn('write_file', self.chat.config.get('tools.deny'))

    def test_config_add_creates_list(self):
        self._dispatch('/config tools.deny -a run_command')
        self.assertEqual(self.chat.config.get('tools.deny'), ['run_command'])

    def test_config_remove_item(self):
        self.chat.config.set('tools.deny', ['run_command', 'write_file'])
        self._dispatch('/config tools.deny -r run_command')
        self.assertNotIn('run_command', self.chat.config.get('tools.deny'))

    def test_config_unknown_key_is_an_error(self):
        output = self._dispatch('/config frobnicate 1')
        self.assertIn('unknown config key', output)
        self.assertIsNone(self.chat.config.get('frobnicate'))

    def test_config_instances_do_not_share_lists(self):
        self._dispatch('/config tools.deny -a run_command')
        other = make_chat()
        try:
            self.assertEqual(other.config.get('tools.deny'), [])
        finally:
            other._tmp.cleanup()

    def test_config_default_scope_is_local(self):
        self._dispatch('/config temperature 0.3')
        self.assertEqual(self._local_raw().get('temperature'), 0.3)
        self.assertEqual(self._global_raw().get('temperature'), None)

    def test_config_global_flag_writes_global(self):
        output = self._dispatch('/config --global temperature 0.3')
        self.assertNotIn('Config temperature =', output)
        self.assertEqual(self._global_raw().get('temperature'), 0.3)
        self.assertEqual(self._local_raw().get('temperature'), 0.7)

    def test_config_set_has_no_confirmation_line(self):
        output = self._dispatch('/config temperature 0.3')
        self.assertEqual(output, '')

    def test_config_local_flag_explicit(self):
        self._dispatch('/config --local temperature 0.4')
        self.assertEqual(self._local_raw().get('temperature'), 0.4)
        self.assertNotIn('temperature', self._global_raw())

    def test_config_global_unset(self):
        self._dispatch('/config --global temperature 0.3')
        output = self._dispatch('/config --global unset temperature')
        self.assertIn('(global config)', output)
        self.assertNotIn('temperature', self._global_raw())
        self.assertEqual(self.chat.config.get('temperature'), 0.7)

    def test_config_global_list_op(self):
        self._dispatch('/config --global tools.deny -a run_command')
        self.assertEqual(self._global_raw().get('tools.deny'), ['run_command'])
        self.assertEqual(self._local_raw().get('tools.deny', []), [])

    def test_schema_filters_denied_tools(self):
        self.chat.config.set('tools.deny', ['web_search', 'run_command'])
        schema = self.chat._init_tooling()
        names = [s['function']['name'] for s in schema]
        self.assertNotIn('web_search', names)
        self.assertNotIn('run_command', names)
        self.assertIn('file_read', names)


class TestCommandSurface(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def test_clear_redraws_header(self):
        with patch.object(self.chat, 'redraw') as redraw:
            self.chat.registry.dispatch('/clear')
        redraw.assert_called_once_with()

    def test_status_shows_session_and_model(self):
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/status')
        text = out.getvalue()
        self.assertIn('Status', text)
        self.assertIn('ollama/test-model', text)
        self.assertIn('session:', text)
        self.assertIn('runs:', text)
        self.assertIn('ctx ', text)

    def test_status_labels_sibling_runs(self):
        self.chat.runs.start('', 'sub_x',
                             parent=self.chat.current_run.id)
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/status')
        self.assertIn('#2 sibling', out.getvalue())

    def test_status_shows_speed(self):
        self.chat.current_session.start_turn()
        self.chat.current_session.end_turn(
            'ok', usage={'completion_tokens': 100, 'total_tokens': 100})
        turn = self.chat.current_session.turns[-1]
        turn['started_at'] = '2026-01-01T00:00:00+00:00'
        turn['ended_at'] = '2026-01-01T00:00:02+00:00'
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/status')
        text = out.getvalue()
        self.assertIn('speed:', text)
        self.assertIn('50.0 t/s', text)

    def test_context_reports_tokens(self):
        self.chat.current_session.start_turn()
        self.chat.current_session.end_turn(
            'ok',
            usage={'prompt_tokens': 1000, 'completion_tokens': 200,
                   'reasoning_tokens': 50, 'total_tokens': 1200,
                   'requests': 2},
            context_tokens=1000)
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/context')
        text = out.getvalue()
        self.assertIn('@ Context', text)
        self.assertIn('messages:', text)
        self.assertIn('used:     1,000 tokens', text)
        self.assertIn('turn:     in 1,000', text)
        self.assertIn('session:  in 1,000', text)

    def test_context_window_sets_budget(self):
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/context window 1000000')
        self.assertIn('context window 1,000,000 tokens', out.getvalue())
        entry = self.chat.models.find('ollama', 'test-model')
        self.assertEqual(entry.context_window, 1000000)

    def test_context_window_shows_budget(self):
        self.chat.models.put('ollama', 'test-model')
        self.chat.models.set_context_window('ollama', 'test-model', 8192)
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/context window')
        self.assertIn('@ Context window: 8,192 tokens (ollama/test-model)',
                      out.getvalue())

    def test_context_window_clears_budget(self):
        self.chat.models.put('ollama', 'test-model')
        self.chat.models.set_context_window('ollama', 'test-model', 8192)
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/context window 0')
        self.assertIn('context window cleared', out.getvalue())
        entry = self.chat.models.find('ollama', 'test-model')
        self.assertEqual(entry.context_window, 0)

    def test_context_unknown_hint_uses_context_window(self):
        with patch('sys.stdout', new=io.StringIO()) as out:
            self.chat.registry.dispatch('/context')
        self.assertIn('set with /context window <tokens>', out.getvalue())

    def _pause_turn(self):
        self.chat.current_session.add_user('paused prompt')
        turn = self.chat.current_session.open_turn()
        turn['status'] = 'paused'
        return turn

    def test_continue_resumes_paused_turn(self):
        turn = self._pause_turn()
        self.chat._agent_loop = MagicMock(return_value=TurnResult(
            status='ok', content='done', session=self.chat.current_session.session_name))
        with patch('sys.stdout', new=io.StringIO()):
            self.chat.registry.dispatch('/continue')
        self.chat._agent_loop.assert_called_once_with(resume=True)
        self.assertEqual(turn['status'], 'running')

    def test_cancel_closes_paused_turn(self):
        self._pause_turn()
        self.chat.registry.dispatch('/cancel')
        self.assertIsNone(self.chat.current_session.open_turn())

    def test_new_starts_a_session(self):
        before = self.chat.current_session.session_name
        self.chat.registry.dispatch('/new')
        self.assertNotEqual(self.chat.current_session.session_name, before)

    def test_summary_stores_without_compaction(self):
        self.chat.current_session.add_user('hello')
        self.chat._summarize = MagicMock(return_value='short summary')
        with patch('sys.stdout', new=io.StringIO()):
            self.chat.summary_session()
        part = self.chat.current_session.last_command_part()
        self.assertEqual(part['summary'], 'short summary')
        self.assertNotIn('compact_from', part)
        self.assertEqual(self.chat.current_session.turns[-1]['parts'][-1]['summary'],
                         'short summary')


class TestConnectCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line, inputs=None):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            if inputs is None:
                self.chat.registry.dispatch(line)
            else:
                values = iter(inputs)

                def answer(*_args, **_kwargs):
                    return next(values)

                with patch('builtins.input', side_effect=answer):
                    with patch('polyglav_core_repl_ui._hidden_input', side_effect=answer):
                        with patch('polyglav_core_repl_ui._key_input', side_effect=answer):
                            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_connect_pick_lists_providers(self):
        self.chat.providers.put('openai', 'https://api.openai.com/v1', 'oak')
        with patch('builtins.input', side_effect=EOFError):
            output = self._dispatch('/connect')
        self.assertIn('1. ollama', output)
        self.assertIn('openai (key)', output)

    def test_providers_connect_subcommand(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])):
            output = self._dispatch('/providers connect ollama', ['sk-123'])
        self.assertIn('Connected to ollama (https://api.ollama.com)', output)
        self.assertEqual(self.chat.providers.api_key_for('ollama'), 'sk-123')

    def test_providers_lists_connections(self):
        self.chat.providers.put('ollama', 'https://api.ollama.com', 'k')
        self.chat.providers.put('acme-example', 'https://llm.acme.example/v1', 'k')
        output = self._dispatch('/providers')
        self.assertIn('providers:', output)
        self.assertIn('> ollama (key)', output)
        self.assertIn('acme-example (custom) (key)', output)

    def test_connect_named_presets_defaults(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, '3 models available', [])) as probe:
            output = self._dispatch('/connect ollama', ['sk-123'])
        probe.assert_called_once_with(
            base_url='https://api.ollama.com', api_key='sk-123', provider='ollama')
        self.assertIn('Connected to ollama (https://api.ollama.com)', output)
        self.assertIn('Added provider "ollama"', output)
        entry = self.chat.providers.find('ollama')
        self.assertEqual(entry.api_key, 'sk-123')
        self.assertEqual(entry.base_url, 'https://api.ollama.com')
        self.assertEqual(self.chat.config.get('base_url'), 'https://api.ollama.com')
        self.assertEqual(self.chat.config.get('model'), 'ollama/test-model')

    def test_connect_named_reenters_stored_key(self):
        self.chat.providers.put('ollama', 'https://api.ollama.com', 'old-key')
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])):
            with patch('polyglav_core_repl_ui._hidden_input',
                       return_value='new-key') as hidden:
                output = self._dispatch('/connect ollama')
        self.assertEqual(hidden.call_args.args[0], '  API key [<stored>]: ')
        self.assertEqual(self.chat.providers.api_key_for('ollama'), 'new-key')
        self.assertIn('Updated provider "ollama"', output)

    def test_connect_named_keeps_stored_key(self):
        self.chat.providers.put('ollama', 'https://api.ollama.com', 'old-key')
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])):
            self._dispatch('/connect ollama', [''])
        self.assertEqual(self.chat.providers.api_key_for('ollama'), 'old-key')

    def test_connect_named_unknown_provider(self):
        with patch.object(self.chat, 'check_connection') as probe:
            output = self._dispatch('/connect nope')
        probe.assert_not_called()
        self.assertIn('Unknown provider "nope"', output)
        self.assertIn('1. ollama', output)

    def test_connect_url_known_host(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            output = self._dispatch('/connect https://api.openai.com/v1', ['sk-openai'])
        probe.assert_called_once_with(
            base_url='https://api.openai.com/v1', api_key='sk-openai', provider='openai')
        self.assertIn('Detected provider "openai"', output)
        self.assertEqual(self.chat.config.get('base_url'), 'https://api.openai.com/v1')

    def test_connect_url_known_host_keeps_url(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect https://api.openai.com', [''])
        probe.assert_called_once_with(
            base_url='https://api.openai.com', api_key='', provider='openai')
        self.assertEqual(self.chat.config.get('base_url'), 'https://api.openai.com')

    def test_connect_url_plugin_default_match(self):
        from polyglav.providers.base import OpenAICompatibleProvider

        class _PluginProvider(OpenAICompatibleProvider):
            DEFAULT_BASE_URL = 'https://llm.acme.example/v1'
            DEFAULT_MODEL = 'acme-model'

        self.chat._plugin_manager._provider_classes = {'acme': _PluginProvider}
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect https://llm.acme.example/v1', ['sk'])
        probe.assert_called_once_with(
            base_url='https://llm.acme.example/v1', api_key='sk', provider='acme')

    def test_connect_url_custom_derives_name(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            output = self._dispatch('/connect https://llm.acme.example/v1', ['sk'])
        self.assertIn('New provider name: acme-example', output)
        probe.assert_called_once_with(
            base_url='https://llm.acme.example/v1', api_key='sk', provider='acme-example')
        self.assertEqual(self.chat.config.get('base_url'), 'https://llm.acme.example/v1')
        self.assertEqual(self.chat.providers.api_key_for('acme-example'), 'sk')

    def test_connect_url_custom_name_override(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect https://llm.acme.example/v1 mymodels', ['sk'])
        probe.assert_called_once_with(
            base_url='https://llm.acme.example/v1', api_key='sk', provider='mymodels')

    def test_connect_url_bare_hostname(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect models.example.com', ['sk'])
        probe.assert_called_once_with(
            base_url='https://models.example.com', api_key='sk', provider='example-com')

    def test_connect_failure_declined_leaves_config(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(False, 'HTTP 401: bad key', [])):
            output = self._dispatch('/connect ollama', ['sk-bad', 'n'])
        self.assertIn('✗ Connection test failed: HTTP 401: bad key', output)
        self.assertIn('Connection not saved', output)
        self.assertIsNone(self.chat.providers.find('ollama'))
        self.assertEqual(self.chat.config.get('base_url'), 'https://test.api.com')

    def test_connect_failure_accepted_saves(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(False, 'HTTP 500: boom', [])):
            output = self._dispatch('/connect ollama', ['sk-risk', 'y'])
        self.assertIn('Connected to ollama (https://api.ollama.com)', output)
        self.assertEqual(self.chat.providers.api_key_for('ollama'), 'sk-risk')

    def test_connect_always_probes(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            output = self._dispatch('/connect ollama', ['sk-123'])
        probe.assert_called_once()
        self.assertIn('Connected to ollama (https://api.ollama.com)', output)
        self.assertEqual(self.chat.providers.api_key_for('ollama'), 'sk-123')

    def test_connect_pick_number(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect', ['1', 'sk'])
        probe.assert_called_once_with(
            base_url='https://api.ollama.com', api_key='sk', provider='ollama')

    def test_connect_pick_url(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect', ['https://llm.acme.example/v1', 'sk'])
        probe.assert_called_once_with(
            base_url='https://llm.acme.example/v1', api_key='sk', provider='acme-example')

    def test_connect_pick_bad_number(self):
        with patch.object(self.chat, 'check_connection') as probe:
            output = self._dispatch('/connect', ['9'])
        probe.assert_not_called()
        self.assertIn('Unknown provider number "9"', output)

    def test_connect_pick_stored_custom_provider(self):
        self.chat.providers.put('acme-example', 'https://llm.acme.example/v1', 'sk')
        self.chat.config.set('model', 'acme-example/test-model')
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            self._dispatch('/connect', ['', 'new-sk'])
        probe.assert_called_once_with(
            base_url='https://llm.acme.example/v1', api_key='new-sk',
            provider='acme-example')
        self.assertEqual(self.chat.providers.api_key_for('acme-example'), 'new-sk')


class TestModelCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_model_switch_touches_registry(self):
        self.chat.models.put('ollama', 'test-model')
        output = self._dispatch('/model test-model')
        self.assertIn('@ Model: ollama/test-model', output)
        entry = self.chat.models.find('ollama', 'test-model')
        self.assertIsNotNone(entry)

    def test_model_ref_unfolds(self):
        self.chat.config.set('base_url', '')
        self.chat.models.put('opencode-go', 'deepseek-v4-flash')
        self.chat.providers.put('opencode-go',
                                'https://opencode.ai/zen/go/v1', 'k')
        output = self._dispatch('/model opencode-go/deepseek-v4-flash')
        self.assertIn('@ Model: opencode-go/deepseek-v4-flash', output)
        self.assertEqual(self.chat.config.get('model'),
                         'opencode-go/deepseek-v4-flash')
        self.assertEqual(self.chat.model_target()[0], 'opencode-go')
        self.assertEqual(self.chat.config.get('base_url'),
                         'https://opencode.ai/zen/go/v1')

    def test_model_ref_persists_only_model(self):
        self.chat.models.put('opencode-go', 'deepseek-v4-flash')
        self.chat.providers.put('opencode-go',
                                'https://opencode.ai/zen/go/v1', 'k')
        before = json.loads(self.chat.config.local_path.read_text())
        self._dispatch('/model opencode-go/deepseek-v4-flash')
        after = json.loads(self.chat.config.local_path.read_text())
        self.assertEqual(after['model'], 'opencode-go/deepseek-v4-flash')
        self.assertEqual(after.get('provider'), before.get('provider'))
        self.assertEqual(after.get('base_url'), before.get('base_url'))

    def test_model_ref_approves_explicitly(self):
        self.chat.approve_models = False
        self.chat.providers.put('opencode-go',
                                'https://opencode.ai/zen/go/v1', 'k')
        with patch('builtins.input', side_effect=AssertionError(
                'explicit model must not prompt')):
            output = self._dispatch('/model opencode-go/deepseek-v4-flash')
        self.assertIn('@ Model: opencode-go/deepseek-v4-flash', output)
        self.assertIsNotNone(
            self.chat.models.find('opencode-go', 'deepseek-v4-flash'))

    def test_model_bare_shows_current(self):
        output = self._dispatch('/model')
        self.assertIn('@ Model: ollama/test-model', output)


class TestModelsCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_models_shows_configured(self):
        self.chat.models.put('openai', 'gpt-4o')
        self.chat.providers.put('openai', 'https://api.openai.com/v1', 'k')
        output = self._dispatch('/models')
        self.assertIn('openai:', output)
        self.assertIn('gpt-4o', output)
        self.assertIn('(key)', output)

    def test_models_marks_active(self):
        self.chat.models.put('ollama', 'test-model')
        self.chat.models.put('ollama', 'other')
        output = self._dispatch('/models')
        self.assertIn('> test-model', output)

    def test_models_marks_unused(self):
        self.chat.models.put('ollama', 'ghost')
        output = self._dispatch('/models')
        self.assertIn('ghost  (unused)', output)

    def test_models_marks_failed(self):
        self.chat.models.put('ollama', 'ghost')
        self.chat.models.record_failure('ollama', 'ghost', 'HTTP 404')
        output = self._dispatch('/models')
        self.assertIn('ghost  (failed)', output)

    def test_models_used_not_marked(self):
        self.chat.models.put('ollama', 'good')
        self.chat.models.touch('ollama', 'good')
        output = self._dispatch('/models')
        self.assertNotIn('(unused)', output)
        self.assertNotIn('(failed)', output)

    def test_models_context_sets_budget(self):
        self.chat.models.put('opencode-go', 'deepseek-v4.1-flash')
        output = self._dispatch(
            '/models context opencode-go/deepseek-v4.1-flash 1000000')
        self.assertIn('context budget 1,000,000 tokens', output)
        entry = self.chat.models.find(
            'opencode-go', 'deepseek-v4.1-flash')
        self.assertEqual(entry.context_window, 1000000)

    def test_models_shows_context_budget(self):
        self.chat.models.put('ollama', 'test-model')
        self.chat.models.set_context_window('ollama', 'test-model', 1000000)
        output = self._dispatch('/models')
        self.assertIn('(ctx=1M)', output)

    def test_models_remove(self):
        self.chat.models.put('opencode-go', 'deepseek-v4-flash')
        output = self._dispatch('/models remove opencode-go/deepseek-v4-flash')
        self.assertIn('Removed model: opencode-go/deepseek-v4-flash', output)
        self.assertIsNone(
            self.chat.models.find('opencode-go', 'deepseek-v4-flash'))

    def test_models_remove_requires_whole_path(self):
        output = self._dispatch('/models remove deepseek-v4-flash')
        self.assertIn('Usage: /models remove <provider>/<model>', output)

    def test_models_remove_unknown(self):
        output = self._dispatch('/models remove ollama/nope')
        self.assertIn('Model not in the registry: ollama/nope', output)

    def test_models_remove_active_prompts(self):
        self.chat.models.put('ollama', 'test-model')
        with patch('builtins.input', return_value='n'):
            output = self._dispatch('/models remove ollama/test-model')
        self.assertIn('Kept', output)
        self.assertIsNotNone(self.chat.models.find('ollama', 'test-model'))

    def test_models_empty(self):
        output = self._dispatch('/models')
        self.assertIn('No models configured yet', output)

    def test_models_usage(self):
        output = self._dispatch('/models bogus')
        self.assertIn('Usage: /models', output)

    def test_models_list_probes_provider(self):
        self.chat.models.put('openai', 'gpt-4o')
        self.chat.providers.put('openai', 'https://api.openai.com/v1', 'oak')
        with patch.object(self.chat, 'list_models',
                          return_value=(['gpt-4o', 'gpt-5'], None)) as lm:
            output = self._dispatch('/models list openai')
        lm.assert_called_once_with(
            provider='openai', base_url='https://api.openai.com/v1',
            api_key='oak', model='gpt-4o')
        self.assertIn('gpt-4o', output)
        self.assertIn('gpt-5', output)

    def test_models_list_defaults_to_current_provider(self):
        with patch.object(self.chat, 'list_models',
                          return_value=(['m1', 'm2'], None)) as lm:
            output = self._dispatch('/models list')
        lm.assert_called_once_with(
            provider='ollama', base_url='https://test.api.com',
            api_key='', model='test-model')
        self.assertIn('2 models available from ollama (https://test.api.com)', output)

    def test_models_list_error(self):
        with patch.object(self.chat, 'list_models',
                          return_value=([], 'HTTP 401: bad key')):
            output = self._dispatch('/models list')
        self.assertIn('✗ Failed to list models: HTTP 401: bad key', output)
        self.assertIn('run /connect to fix', output)

    def test_models_list_empty(self):
        with patch.object(self.chat, 'list_models', return_value=([], None)):
            output = self._dispatch('/models list')
        self.assertIn('No models listed from ollama (https://test.api.com)', output)

    def test_models_list_notes_missing_configured_model(self):
        with patch.object(self.chat, 'list_models',
                          return_value=(['a', 'b'], None)):
            output = self._dispatch('/models list')
        self.assertIn('(configured model "test-model" not in the model list)', output)


class TestProviderWarn(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_provider_failed_probe_warns(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(False, 'HTTP 500: boom', [])):
            output = self._dispatch('/provider openai')
        self.assertIn('Provider set to: openai', output)
        self.assertIn('Warning: connection test failed - HTTP 500: boom', output)
        self.assertIn('Run /connect', output)

    def test_provider_success_no_warning(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])):
            output = self._dispatch('/provider openai')
        self.assertIn('Provider set to: openai', output)
        self.assertNotIn('Warning', output)

    def test_provider_always_probes(self):
        with patch.object(self.chat, 'check_connection',
                          return_value=(True, 'ok', [])) as probe:
            output = self._dispatch('/provider openai')
        probe.assert_called_once()
        self.assertNotIn('Warning', output)


class TestReadlineCompleter(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _buffer(self, line):
        return patch('polyglav_core_repl_chat.readline.get_line_buffer', return_value=line)

    def _make_sessions(self, *names):
        for n in names:
            s = self.chat.sessions.create(n)
            s.add_user('x')
            self.chat.sessions.save(s)

    def test_session_load_completes_names(self):
        self._make_sessions('alpha_01', 'alpha_02', 'beta_01')
        with self._buffer('/session load alpha_'):
            self.assertEqual(self.chat._completer('alpha_', 0), 'alpha_01 ')
            self.assertEqual(self.chat._completer('alpha_', 1), 'alpha_02 ')
            self.assertIsNone(self.chat._completer('alpha_', 2))

    def test_session_delete_completes_names(self):
        self._make_sessions('alpha_01')
        with self._buffer('/sessions delete alpha_'):
            self.assertEqual(self.chat._completer('alpha_', 0), 'alpha_01 ')
            self.assertIsNone(self.chat._completer('alpha_', 1))

    def test_session_load_empty_prefix_lists_all(self):
        self._make_sessions('alpha_01', 'beta_01')
        with self._buffer('/session load '):
            matches = []
            i = 0
            while True:
                m = self.chat._completer('', i)
                if m is None:
                    break
                matches.append(m)
                i += 1
        self.assertEqual(matches, ['alpha_01 ', 'beta_01 '])

    def test_command_completion_still_works(self):
        with self._buffer('/se'):
            self.assertEqual(self.chat._completer('/se', 0), '/session ')

    def test_command_completion_without_slash_prefix(self):
        with self._buffer('se'):
            self.assertIsNone(self.chat._completer('se', 0))

    def test_command_completion_outside_session_context(self):
        with self._buffer('/session'):
            self.assertEqual(self.chat._completer('/session', 0), '/session ')


class TestThinkingCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_thinking_reports_current_state(self):
        output = self._dispatch('/thinking')
        self.assertIn('@ Thinking: off', output)

    def test_thinking_off(self):
        output = self._dispatch('/thinking off')
        self.assertIn('@ Thinking: off', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'off')

    def test_thinking_old_scope_is_rejected(self):
        output = self._dispatch('/thinking summary')
        self.assertIn('Usage: /thinking [off|main|all]', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'),
                         'inherit')

    def test_thinking_main(self):
        output = self._dispatch('/thinking main')
        self.assertIn('@ Thinking: main', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'main')

    def test_thinking_on(self):
        output = self._dispatch('/thinking on')
        self.assertIn('@ Thinking: all', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'all')

    def test_thinking_status_no_change(self):
        self._dispatch('/thinking on')
        output = self._dispatch('/thinking status')
        self.assertIn('@ Thinking: all', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'all')

    def test_thinking_invalid_arg(self):
        self._dispatch('/thinking on')
        output = self._dispatch('/thinking bogus')
        self.assertIn('Usage: /thinking', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'all')


    def test_verbosity_table(self):
        output = self._dispatch('/verbosity')
        self.assertIn('thinking', output)
        self.assertIn('subruns', output)
        self.assertIn('tools', output)
        self.assertIn('off|summary|full', output)
        self.assertIn('shows task and result', output)

    def test_verbosity_sets_scope(self):
        output = self._dispatch('/verbosity thinking main')
        self.assertIn('@ Verbosity thinking: main', output)
        self.assertEqual(self.chat.config.get('verbosity.thinking'), 'main')
        output = self._dispatch('/verbosity subruns full')
        self.assertIn('@ Verbosity subruns: full', output)
        self.assertEqual(self.chat.config.get('verbosity.subruns'), 'full')
        output = self._dispatch('/verbosity tools off')
        self.assertIn('hides call lines', output)

    def test_verbosity_invalid_value(self):
        output = self._dispatch('/verbosity thinking sometimes')
        self.assertIn('Usage: /verbosity thinking', output)

    def test_verbosity_preset(self):
        output = self._dispatch('/verbosity preset verbose')
        self.assertIn('@ Verbosity: verbose', output)
        from polyglav.config import verbosity_level
        self.assertEqual(verbosity_level(self.chat.config, 'thinking'), 'all')
        self.assertEqual(verbosity_level(self.chat.config, 'subruns'), 'full')

    def test_verbosity_direct_preset(self):
        output = self._dispatch('/verbosity quiet')
        self.assertIn('@ Verbosity: quiet', output)
        self.assertEqual(self.chat.config.get('verbosity'), 'quiet')


class TestModeCommand(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _dispatch(self, line):
        out = io.StringIO()
        with patch('sys.stdout', new=out):
            self.chat.registry.dispatch(line)
        return out.getvalue()

    def test_mode_shows_current_only(self):
        output = self._dispatch('/mode')
        self.assertIn('@ Read mode', output)
        self.assertNotIn('write', output)
        self.assertNotIn('<-- current', output)

    def test_modes_lists_available(self):
        output = self._dispatch('/modes')
        self.assertNotIn('@ Modes', output)
        self.assertIn('  read', output)
        self.assertIn('<-- current', output)
        self.assertIn('  write', output)
        self.assertNotIn('\033[90m', output)

    def test_modes_verbose_lists_descriptions(self):
        output = self._dispatch('/modes --verbose')
        self.assertIn('Assistance, chat, and planning tasks', output)
        self.assertIn('Working tasks, tools, edits, commands, roles, and teams',
                      output)
        self.assertIn('<-- current', output)

    def test_modes_shows_instruction(self):
        output = self._dispatch('/modes read')
        self.assertIn('  You are in read mode, which is for assistant, chat, '
                      'and planning tasks.', output)
        self.assertNotIn('<-- current', output)

    def test_modes_verbose_shows_description(self):
        output = self._dispatch('/modes --verbose read')
        self.assertIn('  Assistance, chat, and planning tasks', output)
        self.assertIn('  You are in read mode, which is for assistant, chat, '
                      'and planning tasks.', output)

    def test_modes_write_instruction(self):
        output = self._dispatch('/modes write')
        self.assertIn('  You are in write mode, which is for working tasks, '
                      'accessing tools, and creating and calling roles and '
                      'teams.', output)

    def test_modes_unknown(self):
        output = self._dispatch('/modes nosuch')
        self.assertIn('Unknown mode "nosuch"', output)
        self.assertIn('read', output)

    def test_mode_switch_is_session_scoped(self):
        output = self._dispatch('/mode write')
        self.assertIn('@ Write mode', output)
        self.assertNotIn('this session', output)
        self.assertNotIn('Persist', output)
        self.assertEqual(self.chat.current_session.mode, 'write')
        self.assertEqual(self.chat.config.get('mode'), 'read')

    def test_mode_unknown(self):
        output = self._dispatch('/mode nosuch')
        self.assertIn('Unknown mode "nosuch"', output)
        self.assertIn('read', output)
        self.assertEqual(self.chat.current_session.mode, '')

    def test_read_mode_denies_write_tool(self):
        self._dispatch('/mode read')
        self.chat._init_tooling()
        output = self.chat._run_tool('write_file', {'path': 'x.txt', 'content': 'x'})
        self.assertIn('disabled by tool policy', output)

    def test_read_mode_filters_schema(self):
        self._dispatch('/mode read')
        schema = self.chat._init_tooling()
        names = [s['function']['name'] for s in schema]
        self.assertNotIn('file_write', names)
        self.assertNotIn('run_command', names)
        self.assertIn('file_read', names)

    def test_read_mode_tool_listing_hides_write_tools(self):
        self._dispatch('/mode read')
        output = self._dispatch('/help')
        self.assertNotIn('\n  write_file', output)
        self.assertNotIn('\n  run_command', output)
        self.assertIn('\n  read_file', output)

    def test_read_mode_help_hides_write_tools(self):
        self._dispatch('/mode read')
        output = self._dispatch('/help')
        self.assertNotIn('\n  write_file', output)
        self.assertNotIn('\n  run_command', output)
        self.assertIn('\n  read_file', output)
        self.assertIn('\n  list_dir', output)

    def test_switch_back_to_write_restores_tools(self):
        self._dispatch('/mode read')
        self._dispatch('/mode write')
        schema = self.chat._init_tooling()
        names = [s['function']['name'] for s in schema]
        self.assertIn('file_write', names)
        self.assertIn('run_command', names)


class TestModeCompleter(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def test_mode_completes_names(self):
        with patch('polyglav_core_repl_chat.readline.get_line_buffer', return_value='/mode w'):
            self.assertEqual(self.chat._completer('w', 0), 'write ')
            self.assertIsNone(self.chat._completer('w', 1))
        with patch('polyglav_core_repl_chat.readline.get_line_buffer', return_value='/mode '):
            matches = []
            i = 0
            while True:
                m = self.chat._completer('', i)
                if m is None:
                    break
                matches.append(m)
                i += 1
        self.assertEqual(matches, ['read ', 'write '])


if __name__ == '__main__':
    unittest.main()
