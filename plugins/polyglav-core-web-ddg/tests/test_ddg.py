import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


plugin = _load('polyglav_web_ddg_plugin', SRC / 'plugin.py')
ddg = _load('polyglav_web_ddg_search', SRC / 'search.py')


class _Resp:
    def __init__(self, content: str):
        self._content = content

    def read(self):
        return self._content.encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


LITE_HTML = (
    '<table><tr><td>'
    '<a rel="nofollow" href="http://e.com/1">Example title</a>'
    '<br>Example snippet<br>'
    '</td></tr>'
    '<tr><td>'
    '<a rel="nofollow" href="http://e.com/2">Second</a>'
    '<br>Another snippet<br>'
    '</td></tr></table>'
)


class TestDdgParser(unittest.TestCase):

    def test_parses_lite_results(self):
        parser = ddg.DDGResultParser()
        parser.feed(LITE_HTML)
        self.assertEqual(parser.results, [
            {'url': 'http://e.com/1', 'title': 'Example title', 'snippet': 'Example snippet'},
            {'url': 'http://e.com/2', 'title': 'Second', 'snippet': 'Another snippet'},
        ])

    def test_search_slices_to_num_results(self):
        with patch('urllib.request.urlopen', return_value=_Resp(LITE_HTML)):
            results = ddg.search('example', num_results=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['title'], 'Example title')

    def test_search_network_error_raises(self):
        def _raise(*a, **kw):
            raise OSError('boom')
        with patch('urllib.request.urlopen', _raise):
            with self.assertRaises(RuntimeError):
                ddg.search('example')


class TestProvider(unittest.TestCase):

    def test_provider_metadata(self):
        provider = plugin.DuckDuckGoProvider()
        self.assertEqual(provider.name, 'duckduckgo')
        self.assertEqual(provider.label, 'web scraping')
        self.assertFalse(provider.needs_key)
        self.assertEqual(provider.caps, frozenset())

    def test_provider_delegates_to_search(self):
        provider = plugin.DuckDuckGoProvider()
        with patch('search.search', return_value=[
                {'title': 'T', 'url': 'http://x', 'snippet': 'S'}]) as fn:
            results = provider.search('query', count=3)
        fn.assert_called_once_with('query', 3)
        self.assertEqual(results[0]['url'], 'http://x')

    def test_register_services_registers_default(self):
        class FakeWeb:
            def __init__(self):
                self.calls = []

            def register_search(self, name, provider, default=False):
                self.calls.append((name, provider, default))

        web = FakeWeb()
        plugin.register_services({'web': web})
        self.assertEqual(len(web.calls), 1)
        name, provider, default = web.calls[0]
        self.assertEqual(name, 'duckduckgo')
        self.assertIs(provider, plugin.PROVIDER)
        self.assertTrue(default)

    def test_register_services_without_web_service(self):
        plugin.register_services({})


if __name__ == '__main__':
    unittest.main()
