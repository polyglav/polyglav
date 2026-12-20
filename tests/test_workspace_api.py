import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from polyglav.config import Config
from polyglav.embed import Runtime
from polyglav.role_model import Role
from polyglav.ui import NullUI
from polyglav.workspace import Workspace


class TestWorkspaceProfile(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'project'
        self.global_home = Path(self._tmp.name) / 'global'
        self.extra_root = Path(self._tmp.name) / 'extra-plugins'
        self.root.mkdir(parents=True)
        self.global_home.mkdir(parents=True)
        self.extra_root.mkdir(parents=True)
        self.provider = MagicMock()
        self.provider.chat.return_value = [
            {'type': 'token', 'content': 'ok'},
            {'type': 'done', 'reason': 'stop'},
        ]

    def tearDown(self):
        self._tmp.cleanup()

    def _runtime(self, **kwargs):
        workspace = Workspace(
            id=kwargs.pop('id', 'w1'), root=self.root,
            global_dir=self.global_home,
            plugin_roots=[self.extra_root])
        return Runtime.open(workspace=workspace, ui=NullUI(),
                            provider=self.provider, approve_models=True,
                            **kwargs)

    def _make_extra_plugin(self):
        plugin_dir = self.extra_root / 'demo-plugin'
        plugin_dir.mkdir()
        (plugin_dir / 'manifest.json').write_text(json.dumps({
            'name': 'demo-plugin',
            'version': '1.0.0',
            'description': 'demo',
            'polyglav_version': '>=0.49.0,<1.0',
            'python': '>=3.11',
            'entry': 'plugin.py',
            'provides': {'tools': [], 'providers': [], 'commands': []},
        }))
        (plugin_dir / 'plugin.py').write_text('')

    def test_workspace_config_and_plugin_roots(self):
        self._make_extra_plugin()
        config_dir = self.root / '.polyglav'
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / 'config.json').write_text(
            json.dumps({'plugins': ['demo-plugin']}))
        runtime = self._runtime()
        try:
            cfg = runtime.config
            self.assertEqual(cfg.global_dir, self.global_home.resolve())
            self.assertEqual(cfg.get('plugin_roots'),
                             [str(self.extra_root.resolve())])
            manager = runtime.plugin_manager
            self.assertEqual(
                manager.global_dir,
                self.global_home.resolve() / '.config' / 'polyglav' / 'plugins')
            entries = {item['name']: item for item in runtime.plugin_entries()}
            self.assertIn('demo-plugin', entries)
            self.assertEqual(entries['demo-plugin']['origin'], 'extra')
            self.assertEqual(entries['demo-plugin']['status'], 'loaded')
            described = runtime.describe_workspace()
            self.assertEqual(described['id'], 'w1')
            self.assertEqual(described['global_dir'],
                             str(self.global_home.resolve()))
            self.assertIn(str(self.extra_root.resolve()),
                          described['plugin_roots'])
        finally:
            runtime.close()

    def test_global_roles_are_workspace_scoped(self):
        first = self._runtime()
        second_home = Path(self._tmp.name) / 'global-two'
        second_home.mkdir()
        second_workspace = Workspace(
            id='w2', root=self.root, global_dir=second_home)
        second = Runtime.open(workspace=second_workspace, ui=NullUI(),
                              provider=self.provider, approve_models=True)
        try:
            first.default_engine().roles.put(
                Role(name='shared', system_prompt='global role'),
                scope='global')
            self.assertIn('shared',
                          [role['name'] for role in first.list_roles()])
            self.assertNotIn('shared',
                             [role['name'] for role in second.list_roles()])
        finally:
            first.close()
            second.close()

    def test_workspace_update_and_config_listing(self):
        runtime = self._runtime()
        try:
            updated = runtime.update_workspace({
                'mode': 'write', 'catalog_write': True,
                'config_write': True, 'model': 'ollama/m2'})
            self.assertEqual(updated['mode'], 'write')
            self.assertTrue(updated['catalog_write'])
            self.assertTrue(updated['config_write'])
            self.assertEqual(updated['model'], 'ollama/m2')
            self.assertIsNotNone(runtime.models.find('ollama', 'm2'))
            saved = json.loads(
                (self.root / '.polyglav' / 'config.json').read_text())
            self.assertEqual(saved['mode'], 'write')
            self.assertEqual(saved['serve.catalog_write'], True)
            with self.assertRaises(ValueError):
                runtime.update_workspace({'nope': 1})
            with self.assertRaises(ValueError):
                runtime.update_workspace({'mode': 'invalid'})

            items = {item['key']: item for item in runtime.config_listing()}
            self.assertIn('mode', items)
            self.assertEqual(items['mode']['origin'], 'local')
            self.assertTrue(items['mode']['description'])
            runtime.set_config('serve.token', 'super-secret-token')
            items = {item['key']: item for item in runtime.config_listing()}
            self.assertNotIn('super-secret-token', items['serve.token']['value'])
            result = runtime.set_config('temperature', 0.2)
            self.assertEqual(result['value'], 0.2)
            self.assertEqual(runtime.config.get('temperature'), 0.2)
            with self.assertRaises(ValueError):
                runtime.set_config('not.a.key', 1)
        finally:
            runtime.close()

    def test_plugin_toggle(self):
        runtime = self._runtime()
        try:
            names = {item['name'] for item in runtime.plugin_entries()}
            self.assertIn('polyglav-core-teams', names)
            result = runtime.set_plugin_enabled('polyglav-core-teams', False)
            self.assertFalse(result['enabled'])
            self.assertEqual(result['status'], 'disabled')
            entries = {item['name']: item for item in runtime.plugin_entries()}
            self.assertEqual(entries['polyglav-core-teams']['status'],
                             'disabled')
            result = runtime.set_plugin_enabled('polyglav-core-teams', True)
            self.assertTrue(result['enabled'])
            self.assertEqual(result['status'], 'loaded')
            with self.assertRaises(LookupError):
                runtime.set_plugin_enabled('does-not-exist', True)
        finally:
            runtime.close()

    def test_role_and_team_catalog_methods(self):
        runtime = self._runtime()
        try:
            saved = runtime.save_role('reviewer', {
                'system_prompt': 'Review code.',
                'description': 'reviewer',
                'tool_permission': {'read': 'allow'},
                'skills': ['git'],
                'tags': ['review'],
            })
            self.assertEqual(saved['name'], 'reviewer')
            self.assertEqual(saved['origin'], 'local')
            self.assertEqual(saved['tool_permission'], {'read': 'allow'})
            fetched = runtime.get_role('reviewer')
            self.assertEqual(fetched['system_prompt'], 'Review code.')
            self.assertIsNone(runtime.get_role('missing'))
            invalid = runtime.validate_role('bad', {
                'tool_permission': {'nope': 'allow'}})
            self.assertFalse(invalid['valid'])
            self.assertTrue(invalid['errors'])
            with self.assertRaises(ValueError):
                runtime.save_role('bad', {'tool_permission': {'nope': 'allow'}})
            runtime.save_role('writer', {'system_prompt': 'Write.'})
            bad_team = runtime.validate_team('pipe', {
                'type': 'sequential',
                'stages': [{'role': 'missing-role'}],
            })
            self.assertFalse(bad_team['valid'])
            team = runtime.save_team('pipe', {
                'type': 'sequential',
                'stages': [{'role': 'reviewer'}, {'role': 'writer'}],
            })
            self.assertEqual(team['name'], 'pipe')
            self.assertEqual(len(team['stages']), 2)
            self.assertEqual(runtime.get_team('pipe')['stages'][0]['role'],
                             'reviewer')
            self.assertEqual(
                [item['name'] for item in runtime.list_teams()], ['pipe'])
            self.assertTrue(runtime.delete_team('pipe'))
            self.assertFalse(runtime.delete_team('pipe'))
            self.assertTrue(runtime.delete_role('reviewer'))
            self.assertFalse(runtime.delete_role('reviewer'))

            runtime.default_engine().roles.put(
                Role(name='globalrole', system_prompt='g'), scope='global')
            with self.assertRaises(ValueError):
                runtime.delete_role('globalrole')
            self.assertIsInstance(runtime.list_skills(), list)
            self.assertIsNone(runtime.get_skill('missing-skill'))
        finally:
            runtime.close()

    def test_run_role_and_team_turn_events(self):
        runtime = self._runtime()
        try:
            runtime.save_role('reviewer', {'system_prompt': 'Review.'})
            runtime.save_role('writer', {'system_prompt': 'Write.'})
            runtime.save_team('pipe', {
                'type': 'sequential',
                'stages': [{'role': 'reviewer'}, {'role': 'writer'}],
            })
            role_handle = runtime.run_role('reviewer', 'check it',
                                           session='role-run')
            role_result = role_handle.wait(timeout=5)
            self.assertEqual(role_result.status, 'ok')
            role_events = list(role_handle.events())
            types = [event['type'] for event in role_events]
            self.assertEqual(types[0], 'turn.start')
            self.assertEqual(types[-1], 'turn.end')
            self.assertIn('sub.start', types)
            self.assertIn('sub.end', types)
            self.assertTrue(all(e['turn_id'] == role_handle.turn_id
                                for e in role_events))
            with self.assertRaises(LookupError):
                runtime.run_role('missing-role', 'task')

            team_handle = runtime.run_team('pipe', 'build it',
                                           session='team-run')
            team_result = team_handle.wait(timeout=5)
            self.assertEqual(team_result.status, 'ok')
            team_types = [event['type']
                          for event in team_handle.events()]
            self.assertIn('stage.start', team_types)
            self.assertIn('stage.end', team_types)
            self.assertIn('sub.start', team_types)
            with self.assertRaises(LookupError):
                runtime.run_team('missing-team', 'task')
        finally:
            runtime.close()


if __name__ == '__main__':
    unittest.main()
