import contextlib
import importlib.util
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from polyglav.tools.registry import ToolRegistry


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


providers = _load('polyglav_web_providers_test', SRC / 'providers.py')
ws_plugin = _load('polyglav_web_plugin_test', SRC / 'plugin.py')


class FakeConfig:
    def __init__(self, values: dict | None = None):
        self.values = dict(values or {})

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


class FakeSearch(providers.SearchProvider):
    label = 'fake'
    caps = frozenset({'domains'})

    def __init__(self, results=None, error: Exception | None = None):
        self.results = results if results is not None else [
            {'title': 'T', 'url': 'https://x.test/1', 'snippet': 'S'}]
        self.error = error
        self.calls: list[dict] = []

    def search(self, query, *, key='', count=10, domains=None, recency=None):
        self.calls.append({'query': query, 'key': key, 'count': count,
                           'domains': domains, 'recency': recency})
        if self.error:
            raise self.error
        return self.results


class FakeKeyedSearch(FakeSearch):
    label = 'keyed'
    env_key = 'FAKE_WEB_KEY'
    needs_key = True


class FakeFetch(providers.FetchProvider):
    label = 'fetch'

    def __init__(self, text: str = 'page text'):
        self.text = text
        self.urls: list[str] = []

    def fetch(self, url, *, key=''):
        self.urls.append(url)
        return self.text


class TestWebRegistry(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.keys = providers.SearchKeyStore(base=Path(self.tmp.name))
        self.registry = providers.WebRegistry(keys=self.keys)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_provider_when_unset(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        response = self.registry.search('q', config=FakeConfig())
        self.assertEqual(response.provider, 'duckduckgo')
        self.assertEqual(response.results[0]['url'], 'https://x.test/1')

    def test_explicit_provider_selection(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        other = FakeSearch()
        self.registry.register_search('other', other)
        cfg = FakeConfig({'search_provider': 'other'})
        response = self.registry.search('q', count=3, config=cfg)
        self.assertEqual(response.provider, 'other')
        self.assertEqual(other.calls[0]['count'], 3)

    def test_unknown_provider_lists_available(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        cfg = FakeConfig({'search_provider': 'missing'})
        with self.assertRaises(providers.SearchError) as ctx:
            self.registry.search('q', config=cfg)
        self.assertIn('not loaded', ctx.exception.message)
        self.assertIn('duckduckgo', ctx.exception.message)

    def test_no_provider_loaded(self):
        with self.assertRaises(providers.SearchError) as ctx:
            self.registry.search('q', config=FakeConfig())
        self.assertIn('No web search provider loaded', ctx.exception.message)

    def test_fallback_on_failure(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        self.registry.register_search(
            'broken', FakeSearch(error=RuntimeError('boom')))
        cfg = FakeConfig({'search_provider': 'broken'})
        response = self.registry.search('q', config=cfg)
        self.assertEqual(response.provider, 'duckduckgo')
        self.assertEqual(response.fallback_from, 'broken')
        self.assertEqual(response.fallback_label, 'fake')
        self.assertIn('boom', response.fallback_error)

    def test_fallback_disabled(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        self.registry.register_search(
            'broken', FakeSearch(error=RuntimeError('boom')))
        cfg = FakeConfig({'search_provider': 'broken',
                          'search_fallback': 'off'})
        with self.assertRaises(providers.SearchError):
            self.registry.search('q', config=cfg)

    def test_fallback_failure_reports_both(self):
        self.registry.register_search(
            'duckduckgo', FakeSearch(error=RuntimeError('down')), default=True)
        self.registry.register_search(
            'broken', FakeSearch(error=RuntimeError('boom')))
        cfg = FakeConfig({'search_provider': 'broken'})
        with self.assertRaises(providers.SearchError) as ctx:
            self.registry.search('q', config=cfg)
        self.assertIn('boom', ctx.exception.message)
        self.assertIn('down', ctx.exception.message)

    def test_missing_key_is_error_without_fallback(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        self.registry.register_search('keyed', FakeKeyedSearch())
        cfg = FakeConfig({'search_provider': 'keyed'})
        with patch.dict(os.environ, {'FAKE_WEB_KEY': ''}):
            with self.assertRaises(providers.SearchError) as ctx:
                self.registry.search('q', config=cfg)
        self.assertIn('needs an API key', ctx.exception.message)
        self.assertIn('FAKE_WEB_KEY', ctx.exception.message)

    def test_key_store_then_env_fallback(self):
        self.registry.register_search('keyed', FakeKeyedSearch())
        cfg = FakeConfig({'search_provider': 'keyed'})
        with patch.dict(os.environ, {'FAKE_WEB_KEY': 'env-key'}):
            self.registry.search('q', config=cfg)
            self.assertEqual(self.registry.key_for('keyed', cfg), 'env-key')
        self.keys.set('keyed', 'stored-key')
        self.assertEqual(self.registry.key_for('keyed', cfg), 'stored-key')
        mode = stat.S_IMODE(self.keys.path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_unsupported_filters_are_ignored_and_reported(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        response = self.registry.search(
            'q', domains=['x.test'], recency='week', config=FakeConfig())
        self.assertEqual(response.ignored, ['recency'])
        self.assertEqual(response.results[0]['url'], 'https://x.test/1')

    def test_fetch_provider_selection(self):
        fetcher = FakeFetch()
        self.registry.register_fetch('fetchy', fetcher)
        cfg = FakeConfig({'fetch_provider': 'fetchy'})
        self.assertEqual(self.registry.fetch('https://x.test/p', cfg),
                         'page text')
        self.assertEqual(fetcher.urls, ['https://x.test/p'])

    def test_fetch_builtin_when_unset(self):
        self.assertIsNone(self.registry.fetch('https://x.test/p', FakeConfig()))

    def test_status_reports_active_and_providers(self):
        self.registry.register_search('duckduckgo', FakeSearch(), default=True)
        status = self.registry.status(FakeConfig())
        self.assertEqual(status['provider'], 'duckduckgo')
        self.assertEqual(status['default_label'], 'fake')
        self.assertEqual(status['providers'][0]['name'], 'duckduckgo')


class TestToolIntegration(unittest.TestCase):

    def setUp(self):
        self._search = dict(ws_plugin.REGISTRY._search)
        self._fetch = dict(ws_plugin.REGISTRY._fetch)
        self._default = ws_plugin.REGISTRY._default_search
        self._keys = ws_plugin.REGISTRY.keys
        self._last = list(ws_plugin.SERVICE.last_results)
        self.tmp = tempfile.TemporaryDirectory()
        ws_plugin.REGISTRY.keys = providers.SearchKeyStore(
            base=Path(self.tmp.name))
        self.tool_registry = ToolRegistry()
        ws_plugin.register_tools(self.tool_registry)

    def tearDown(self):
        ws_plugin.REGISTRY._search = self._search
        ws_plugin.REGISTRY._fetch = self._fetch
        ws_plugin.REGISTRY._default_search = self._default
        ws_plugin.REGISTRY.keys = self._keys
        ws_plugin.SERVICE.last_results = self._last
        self.tmp.cleanup()

    def test_search_error_surfaces_message(self):
        ws_plugin.REGISTRY.register_search(
            'broken', FakeSearch(error=RuntimeError('boom')))
        cfg = FakeConfig({'search_provider': 'broken',
                          'search_fallback': 'off'})
        out = self.tool_registry.execute(
            'web_search', {'query': 'hi'}, config=cfg)
        self.assertTrue(out.startswith('Error:'))
        self.assertIn('boom', out)

    def test_fallback_prefix_in_result(self):
        ws_plugin.REGISTRY.register_search('duckduckgo', FakeSearch(), default=True)
        ws_plugin.REGISTRY.register_search(
            'broken', FakeSearch(error=RuntimeError('boom')))
        cfg = FakeConfig({'search_provider': 'broken',
                          'search_fallback': 'duckduckgo'})
        out = self.tool_registry.execute(
            'web_search', {'query': 'hi'}, config=cfg)
        self.assertIn('failed: boom', out)
        self.assertIn('used fake', out)
        self.assertIn('https://x.test/1', out)

    def test_ignored_filter_prefix(self):
        ws_plugin.REGISTRY.register_search('ddg', FakeSearch(), default=True)
        cfg = FakeConfig({'search_provider': 'ddg'})
        out = self.tool_registry.execute(
            'web_search', {'query': 'hi', 'recency': 'week'}, config=cfg)
        self.assertIn('ignores: recency', out)

    def test_fetch_provider_backs_web_fetch(self):
        ws_plugin.REGISTRY.register_fetch('fetchy', FakeFetch('provider page'))
        cfg = FakeConfig({'fetch_provider': 'fetchy'})
        out = self.tool_registry.execute(
            'web_fetch', {'url': 'https://x.test/p'}, config=cfg)
        self.assertEqual(out, 'provider page')

    def test_fetch_refs_include_title(self):
        ws_plugin.SERVICE.last_results = [
            {'url': 'https://x.test/1', 'title': 'Result One'}]
        refs = self.tool_registry.refs_for('web_fetch', {'id': 1}, '')
        self.assertEqual(refs, [{'title': 'Result One',
                                 'url': 'https://x.test/1'}])


class TestWebCommand(unittest.TestCase):

    def setUp(self):
        self._search = dict(ws_plugin.REGISTRY._search)
        self._default = ws_plugin.REGISTRY._default_search
        self._keys = ws_plugin.REGISTRY.keys
        self.tmp = tempfile.TemporaryDirectory()
        ws_plugin.REGISTRY.keys = providers.SearchKeyStore(
            base=Path(self.tmp.name))

    def tearDown(self):
        ws_plugin.REGISTRY._search = self._search
        ws_plugin.REGISTRY._default_search = self._default
        ws_plugin.REGISTRY.keys = self._keys
        self.tmp.cleanup()

    def _chat(self, values):
        cfg = FakeConfig(values)
        return type('Chat', (), {'config': cfg})()

    def test_status_lists_providers(self):
        ws_plugin.REGISTRY.register_search('duckduckgo', FakeSearch(),
                                           default=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ws_plugin._web_command(self._chat({}), 'status')
        self.assertIn('Provider: fake', out.getvalue())
        self.assertIn('duckduckgo', out.getvalue())

    def test_provider_set_and_reset(self):
        ws_plugin.REGISTRY.register_search('duckduckgo', FakeSearch(),
                                           default=True)
        ws_plugin.REGISTRY.register_search('other', FakeSearch())
        chat = self._chat({})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ws_plugin._web_command(chat, 'provider other')
        self.assertEqual(chat.config.get('search_provider'), 'other')
        with contextlib.redirect_stdout(out):
            ws_plugin._web_command(chat, 'provider default')
        self.assertEqual(chat.config.get('search_provider'), '')

    def test_key_set_and_remove(self):
        ws_plugin.REGISTRY.register_search('duckduckgo', FakeSearch(),
                                           default=True)
        chat = self._chat({})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ws_plugin._web_command(chat, 'key duckduckgo secret')
        self.assertEqual(ws_plugin.REGISTRY.key_for('duckduckgo', chat.config),
                         'secret')
        with contextlib.redirect_stdout(out):
            ws_plugin._web_command(chat, 'key duckduckgo remove')
        self.assertEqual(ws_plugin.REGISTRY.key_for('duckduckgo', chat.config),
                         '')


if __name__ == '__main__':
    unittest.main()
