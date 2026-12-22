import importlib.util
import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polyglav.ui import flush_markdown, render_markdown
from tests.helpers import make_chat


_render_path = (Path(__file__).resolve().parents[1] / 'plugins'
                / 'polyglav-core-sessions' / 'src' / 'render.py')
_spec = importlib.util.spec_from_file_location(
    'polyglav_core_sessions_render_citations_test', _render_path)
_render = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_render)


class TestCitations(unittest.TestCase):

    def setUp(self):
        self.chat = make_chat()

    def tearDown(self):
        self.chat._tmp.cleanup()

    def _run(self):
        with patch('sys.stdout', new=io.StringIO()):
            self.chat._agent_loop()

    def test_citations_for_matches_links_and_bare_urls(self):
        refs = [
            {'title': 'One', 'url': 'https://x.test/1', 'snippet': 'S1'},
            {'title': 'Two', 'url': 'https://x.test/2'},
            {'title': 'Three', 'url': 'https://x.test/3'},
        ]
        content = ('See [One](https://x.test/1) and https://x.test/2 '
                   'and [One again](https://x.test/1).')
        citations = self.chat._citations_for(content, refs)
        self.assertEqual(citations, [
            {'title': 'One', 'url': 'https://x.test/1', 'snippet': 'S1'},
            {'title': 'Two', 'url': 'https://x.test/2'},
        ])

    def test_citations_for_matches_trailing_slash(self):
        refs = [{'title': 'One', 'url': 'https://x.test/1/'}]
        citations = self.chat._citations_for('See https://x.test/1', refs)
        self.assertEqual(citations[0]['url'], 'https://x.test/1/')

    def test_citations_for_no_content_or_refs(self):
        self.assertEqual(self.chat._citations_for('', [{'url': 'u'}]), [])
        self.assertEqual(self.chat._citations_for('text', []), [])

    def test_engine_records_used_citations_on_answer_part(self):
        web = self.chat._plugin_manager.service('web')
        response = SimpleNamespace(
            provider='stub', label='stub',
            results=[
                {'title': 'One', 'url': 'https://x.test/1', 'snippet': 'S1'},
                {'title': 'Two', 'url': 'https://x.test/2', 'snippet': 'S2'},
            ],
            fallback_from='', fallback_label='', fallback_error='',
            ignored=[])
        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [{
                'id': 'call_1', 'type': 'function',
                'function': {'name': 'web_search',
                             'arguments': json.dumps({'query': 'q'})},
            }]}],
            [{'type': 'token',
              'content': 'Answer from [One](https://x.test/1).'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        with patch.object(web, 'search', return_value=response):
            self._run()
        turn = self.chat.current_session.turns[-1]
        text = next(p for p in turn['parts'] if p['type'] == 'text')
        self.assertEqual(text.get('citations'), [
            {'title': 'One', 'url': 'https://x.test/1', 'snippet': 'S1'}])
        tool = next(p for p in turn['parts'] if p['type'] == 'tool')
        self.assertEqual(len(tool.get('refs') or []), 2)

    def test_engine_omits_citations_when_no_link(self):
        web = self.chat._plugin_manager.service('web')
        response = SimpleNamespace(
            provider='stub', label='stub',
            results=[{'title': 'One', 'url': 'https://x.test/1',
                      'snippet': 'S1'}],
            fallback_from='', fallback_label='', fallback_error='',
            ignored=[])
        self.chat.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [{
                'id': 'call_1', 'type': 'function',
                'function': {'name': 'web_search',
                             'arguments': json.dumps({'query': 'q'})},
            }]}],
            [{'type': 'token', 'content': 'Plain answer.'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        with patch.object(web, 'search', return_value=response):
            self._run()
        turn = self.chat.current_session.turns[-1]
        text = next(p for p in turn['parts'] if p['type'] == 'text')
        self.assertNotIn('citations', text)

    def test_render_markdown_link_is_osc8(self):
        state = {'code_block': False, 'inline_code': False, 'bold': False}
        segments = render_markdown('[Title](https://x.test/1)', state)
        self.assertEqual(segments, [
            ('\033]8;;https://x.test/1\033\\Title\033]8;;\033\\',
             '\033[4m')])

    def test_render_markdown_handles_split_link(self):
        state = {'code_block': False, 'inline_code': False, 'bold': False}
        segments = []
        segments.extend(render_markdown('See [Ti', state))
        segments.extend(render_markdown('tle](https://x.test/1)', state))
        text = ''.join(s for s, _ in segments)
        self.assertIn('See ', text)
        self.assertIn('\033]8;;https://x.test/1\033\\Title', text)
        self.assertEqual(flush_markdown(state), '')

    def test_render_markdown_non_link_bracket_is_plain(self):
        state = {'code_block': False, 'inline_code': False, 'bold': False}
        segments = render_markdown('[1] source', state)
        self.assertEqual(''.join(s for s, _ in segments), '[1] source')

    def test_render_markdown_pending_flushes_plain(self):
        state = {'code_block': False, 'inline_code': False, 'bold': False}
        render_markdown('see [unfinished', state)
        self.assertEqual(flush_markdown(state), '[unfinished')

    def test_session_render_lists_citations(self):
        session = self.chat.current_session
        session.add_user('q')
        session.add_text('Answer [One](https://x.test/1).', citations=[
            {'title': 'One', 'url': 'https://x.test/1'}])
        session.end_turn('ok')
        rendered = _render.render_session(session)
        self.assertIn('- [One](https://x.test/1)', rendered)

    def test_session_part_persists_citations(self):
        session = self.chat.current_session
        part = session.add_text('A', citations=[{'title': 'T', 'url': 'u'}])
        self.assertEqual(part.get('citations'),
                         [{'title': 'T', 'url': 'u'}])
        self.assertNotIn('citations',
                         session.add_text('B'))


if __name__ == '__main__':
    unittest.main()
