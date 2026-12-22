from __future__ import annotations

import getpass
import re
import sys
from html.parser import HTMLParser

import display
import search
from providers import (FetchProvider, SearchError, SearchProvider,
                       WebRegistry)

MAX_FETCH_CHARS = 8000


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._parts = []
        self._skip_depth = 0
        self._skip_tags = frozenset({'script', 'style', 'svg', 'noscript'})
        self._block_tags = frozenset({
            'p', 'br', 'li', 'div', 'tr', 'td', 'th',
            'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
            'blockquote', 'pre', 'hr',
        })

    def handle_starttag(self, tag, attrs):
        if tag in self._skip_tags:
            self._skip_depth += 1
        if self._skip_depth == 0 and tag in self._block_tags:
            self._parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self._skip_tags:
            self._skip_depth = max(0, self._skip_depth - 1)
        if self._skip_depth == 0 and tag in self._block_tags:
            self._parts.append('\n')

    def handle_data(self, data):
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self):
        text = ''.join(self._parts)
        text = re.sub(r' +', ' ', text)
        text = re.sub(r'\n ', '\n', text)
        text = re.sub(r' \n', '\n', text)
        text = re.sub(r'\n{3,}', '\n\n', text)
        return text.strip()


class _DuckDuckGoProvider(SearchProvider):
    name = 'duckduckgo'
    label = 'web scraping'

    def search(self, query: str, *, key: str = '', count: int = 10,
               domains: list[str] | None = None,
               recency: str | None = None) -> list[dict]:
        return search.search(query, count)


class _SearchService:
    def __init__(self):
        self.last_results: list[dict] = []

    def search(self, query: str, num: int = 5,
               _config=None) -> list[dict]:
        response = REGISTRY.search(query, count=num, config=_config)
        self.last_results = response.results
        return response.results

    def display(self, query: str, results: list[dict]) -> str:
        return display.format_results(query, results)

    def context(self, query: str, results: list[dict]) -> str:
        return display.format_context(query, results)


SERVICE = _SearchService()
REGISTRY = WebRegistry()
REGISTRY.register_search('duckduckgo', _DuckDuckGoProvider(), default=True)


def _paginate(text: str, offset: int = 0) -> str:
    total = len(text)
    start = max(0, int(offset or 0))
    if start >= total:
        return '(end of content)' if total else '(empty content)'
    remaining = text[start:]
    if len(remaining) > MAX_FETCH_CHARS:
        next_offset = start + MAX_FETCH_CHARS
        return (remaining[:MAX_FETCH_CHARS]
                + f'\n[offset {next_offset} of {total} chars - continue with cursor={next_offset}]')
    return remaining


def _http_text(url: str) -> str:
    import urllib.request
    req = urllib.request.Request(
        url,
        headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)'},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        content = resp.read().decode('utf-8', errors='replace')
    extractor = _TextExtractor()
    extractor.feed(content)
    return extractor.text()


def _fetch_text(url: str, offset: int = 0) -> str:
    try:
        text = _http_text(url)
    except Exception as e:
        return f'Error fetching page: {e}'
    return _paginate(text, offset)


def _open_target(url: str | None = None, id=None) -> tuple[str | None, str | None]:
    if url:
        return url, None
    if id is None:
        return None, 'Error: open requires "url" or "id" (from the most recent web_search)'
    if isinstance(id, str) and id.lower().startswith(('http://', 'https://')):
        return id, None
    if not SERVICE.last_results:
        return None, 'Error: no previous web_search results to open'
    try:
        index = int(id)
    except (TypeError, ValueError):
        return None, f'Error: open id must be an integer, got {id}'
    if not (1 <= index <= len(SERVICE.last_results)):
        return None, (f'Error: open id {index} out of range, '
                      f'web_search returned {len(SERVICE.last_results)} results')
    return SERVICE.last_results[index - 1].get('url', ''), None


def _open_status(args: dict) -> str:
    url = args.get('url')
    if url:
        return url
    target, err = _open_target(id=args.get('id'))
    return target if not err else ''


def _search_refs(args: dict, out: str) -> list[dict]:
    return [
        {'title': r.get('title', ''), 'url': r.get('url', ''),
         'snippet': r.get('snippet', '')}
        for r in SERVICE.last_results
    ]


def _fetch_refs(args: dict, out: str) -> list[dict]:
    target, err = _open_target(url=args.get('url'), id=args.get('id'))
    if err or not target:
        return []
    title = target
    for result in SERVICE.last_results:
        if result.get('url') == target and result.get('title'):
            title = result['title']
            break
    return [{'title': title, 'url': target}]


def _format_search(query: str, response) -> str:
    prefix = []
    if response.fallback_from:
        label = response.fallback_label or response.fallback_from
        prefix.append(f'[{label} failed: '
                      f'{response.fallback_error}; used {response.label}]')
    if response.ignored:
        prefix.append(f'[{response.label} ignores: '
                      f'{", ".join(response.ignored)}]')
    body = (display.format_context(query, response.results)
            if response.results else 'No search results found.')
    if prefix:
        return '\n'.join(prefix + [body])
    return body


def _status_lines(web: WebRegistry, config) -> list[str]:
    status = web.status(config)
    lines = []
    if status['provider']:
        label = status['label']
        mark = ' (default)' if status['provider'] == status['default'] else ''
        lines.append(f'Provider: {label}{mark}')
    else:
        lines.append(f'Provider: none ({status["error"] or "no provider loaded"})')
    lines.append(f'Fallback: {status["fallback_label"] or "off"}')
    lines.append(f'Fetch: {status["fetch"] or "built-in"}')
    lines.append('Available search providers:')
    if not status['providers']:
        lines.append('  (none)')
    for entry in status['providers']:
        key = ' (key)' if entry['key'] else ''
        default = ' (default)' if entry['default'] else ''
        lines.append(f'  {entry["name"]} - {entry["label"]}{default}{key}')
    return lines


def _web_command(chat, arg: str) -> None:
    config = chat.config
    parts = arg.strip().split(maxsplit=1)
    action = parts[0].lower() if parts else 'status'
    rest = parts[1].strip() if len(parts) > 1 else ''
    if action in ('status', 'show', ''):
        for line in _status_lines(REGISTRY, config):
            print(line)
        return
    if action == 'provider':
        if not rest:
            status = REGISTRY.status(config)
            print(f'Provider: {status["label"] or "none"}')
            print('Available: ' + (', '.join(REGISTRY.search_provider_names())
                                   or 'none'))
            return
        name = rest.split()[0]
        if name in ('default', 'reset', 'clear'):
            config.set('search_provider', '')
            print('Search provider reset to the default backend')
            return
        if name not in REGISTRY.search_provider_names():
            print(f'Unknown search provider "{name}". Available: '
                  + (', '.join(REGISTRY.search_provider_names()) or 'none'))
            return
        config.set('search_provider', name)
        print(f'Search provider set to {name}')
        return
    if action == 'fallback':
        if not rest:
            status = REGISTRY.status(config)
            print(f'Fallback: {status["fallback"] or status["default"] or "off"}')
            return
        value = rest.split()[0]
        config.set('search_fallback', value)
        print(f'Search fallback set to {value}')
        return
    if action == 'fetch':
        if not rest:
            status = REGISTRY.status(config)
            print(f'Fetch provider: {status["fetch"] or "built-in"}')
            return
        name = rest.split()[0]
        if name in ('default', 'reset', 'clear', 'builtin', 'built-in'):
            config.set('fetch_provider', '')
            print('Fetch provider reset to built-in HTTP extraction')
            return
        if name not in REGISTRY.fetch_provider_names():
            print(f'Unknown fetch provider "{name}". Available: '
                  + (', '.join(REGISTRY.fetch_provider_names()) or 'none'))
            return
        config.set('fetch_provider', name)
        print(f'Fetch provider set to {name}')
        return
    if action == 'key':
        if not rest:
            print('Usage: /web key <provider> [key]')
            return
        bits = rest.split(maxsplit=1)
        name = bits[0]
        key = bits[1].strip() if len(bits) > 1 else ''
        if name not in REGISTRY.search_provider_names() and name not in REGISTRY.fetch_provider_names():
            print(f'Unknown provider "{name}". Available: '
                  + (', '.join(REGISTRY.search_provider_names()) or 'none'))
            return
        if key in ('remove', 'unset', 'clear'):
            removed = REGISTRY.key_store(config).remove(name)
            print(f'Removed key for {name}' if removed else f'No stored key for {name}')
            return
        if not key:
            try:
                key = getpass.getpass(f'API key for {name}: ').strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
        if not key:
            print('No key entered')
            return
        REGISTRY.key_store(config).set(name, key)
        print(f'Stored key for {name} in {REGISTRY.key_store(config).path}')
        return
    if action == 'test':
        if not rest:
            print('Usage: /web test <query>')
            return
        try:
            response = REGISTRY.search(rest, count=5, config=config)
        except SearchError as e:
            print(f'Error: {e.message}')
            return
        print(f'Provider: {response.label}')
        for line in _format_search(rest, response).splitlines():
            print(line)
        return
    print('Usage: /web [status|provider <name>|fallback <name>|fetch <name>|key <provider> [key]|test <query>]')


def _run_web(args) -> int:
    from polyglav.config import Config
    from polyglav.engine import Engine
    from polyglav.ui import NullUI
    config = Config(path=getattr(args, 'path', None))
    engine = Engine(config, ui=NullUI())
    web = engine._plugin_manager.service('web')
    if web is None:
        print('Web plugin is not loaded', file=sys.stderr)
        return 1
    action = getattr(args, 'action', None) or 'status'
    if action == 'status':
        for line in _status_lines(web, config):
            print(line)
        return 0
    if action == 'provider':
        name = (getattr(args, 'name', '') or '').strip()
        if not name:
            status = web.status(config)
            print(status['label'] or 'none')
            return 0
        if name in ('default', 'reset', 'clear'):
            config.set('search_provider', '')
            print('Search provider reset to the default backend')
            return 0
        if name not in web.search_provider_names():
            print(f'Unknown search provider "{name}". Available: '
                  + (', '.join(web.search_provider_names()) or 'none'),
                  file=sys.stderr)
            return 1
        config.set('search_provider', name)
        print(f'Search provider set to {name}')
        return 0
    if action == 'key':
        name = getattr(args, 'provider', '')
        key = getattr(args, 'key', '') or ''
        if not key:
            if sys.stdin.isatty():
                try:
                    key = getpass.getpass(f'API key for {name}: ').strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 1
            else:
                key = sys.stdin.readline().strip()
        if not key:
            print('No key provided', file=sys.stderr)
            return 1
        web.key_store(config).set(name, key)
        print(f'Stored key for {name} in {web.key_store(config).path}')
        return 0
    if action == 'test':
        query = ' '.join(getattr(args, 'query', []) or [])
        if not query:
            print('Usage: polyglav web test <query>', file=sys.stderr)
            return 1
        try:
            response = web.search(query, count=5, config=config)
        except SearchError as e:
            print(f'Error: {e.message}', file=sys.stderr)
            return 1
        print(f'Provider: {response.label}')
        print(_format_search(query, response))
        return 0
    print('Usage: polyglav web [status|provider <name>|key <provider> [key]|test <query>]',
          file=sys.stderr)
    return 1


def register_services(services):
    services['search'] = SERVICE
    services['web'] = REGISTRY


def register_cli(cli):
    import argparse
    p = cli.add_parser('web', help='Inspect or configure web search providers')
    p.add_argument('--path', default=argparse.SUPPRESS,
                   help='Project path (default: current directory)')
    g = p.add_subparsers(dest='action')
    g.add_parser('status', help='Show the active search provider and available providers')
    gp = g.add_parser('provider', help='Show or set the web search provider')
    gp.add_argument('name', nargs='?', default='',
                    help='Provider name, or default to reset')
    gk = g.add_parser('key', help='Store an API key for a provider')
    gk.add_argument('provider', help='Provider name')
    gk.add_argument('key', nargs='?', default='',
                    help='API key (omit to read stdin or prompt)')
    gt = g.add_parser('test', help='Run a test search with the active provider')
    gt.add_argument('query', nargs='+')
    p.set_defaults(func=_run_web)


def register_commands(registry):
    def web_cmd(arg: str = ''):
        _web_command(registry.chat_loop, arg)

    registry.register(
        'web', handler=web_cmd,
        description='Show or configure web search providers',
        subcommands=[
            ('status', 'Show the active search provider and available providers'),
            ('provider <name>', 'Set the search provider (default resets)'),
            ('fallback <name>', 'Set the fallback provider (off disables)'),
            ('fetch <name>', 'Set the page fetch provider (built-in resets)'),
            ('key <provider> [key]', 'Store or remove an API key'),
            ('test <query>', 'Run a test search'),
        ])


def register_tools(registry):
    @registry.register(
        name='web_search',
        description='Search the web for current information. Use this to find recent news, facts, documentation, and any information that may be time-sensitive or outside the model\'s training data. Cite sources inline as markdown links using the result URLs.',
        parameters={
            'type': 'object',
            'properties': {
                'query': {
                    'type': 'string',
                    'description': 'The search query - be specific and concise',
                },
                'domains': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'Optional domain allowlist (hosts or host/path prefixes), when the provider supports it',
                },
                'recency': {
                    'type': 'string',
                    'enum': ['day', 'week', 'month', 'year'],
                    'description': 'Optional recency window, when the provider supports it',
                },
                'count': {
                    'type': 'integer',
                    'description': 'Optional number of results to return',
                },
            },
            'required': ['query'],
        },
        refine=True,
        category='search',
        permission='web',
        key_arg='query',
        short='Search the web',
        aliases=['search', 'web'],
        param_aliases={'q': 'query'},
        note=lambda r: r == 'No search results found.',
        refs=_search_refs,
    )
    def web_search(query: str, domains: list[str] | None = None,
                   recency: str | None = None, count: int | None = None,
                   _config=None) -> str:
        if isinstance(count, int) and count > 0:
            limit = count
        elif _config is not None:
            try:
                limit = int(_config.get('search_results', 10) or 10)
            except (TypeError, ValueError):
                limit = 10
        else:
            limit = 10
        try:
            response = REGISTRY.search(
                query, count=limit, domains=domains, recency=recency,
                config=_config)
        except SearchError as e:
            return f'Error: {e.message}'
        SERVICE.last_results = response.results
        return _format_search(query, response)

    @registry.register(
        name='web_fetch',
        description='Fetch and read the full content of a web page. Use this when search result snippets are insufficient and you need detailed information from a specific URL. Pass url directly, or id (the 1-based result number from the most recent web_search) to fetch that result. Pass offset to continue reading from a previous offset marker. Cite the page as a markdown link using its URL when you use it.',
        parameters={
            'type': 'object',
            'properties': {
                'url': {
                    'type': 'string',
                    'description': 'The full URL of the page to fetch',
                },
                'id': {
                    'type': 'integer',
                    'description': '1-based result number from the most recent web_search to open',
                },
                'offset': {
                    'type': 'integer',
                    'description': 'Character offset to resume reading from, as reported by the previous offset marker',
                },
            },
        },
        category='read',
        permission='read',
        key_arg='url',
        short='Open a web page or a web_search result',
        glyph='↓',
        verb='Fetch',
        status=_open_status,
        aliases=['open', 'fetch_page'],
        param_aliases={'cursor': 'offset'},
        note=lambda r: r in ('(end of content)', '(empty content)'),
        refs=_fetch_refs,
    )
    def web_fetch(url: str | None = None, id=None, offset: int = 0,
                  _config=None) -> str:
        target, err = _open_target(url, id)
        if err:
            return err
        try:
            text = REGISTRY.fetch(target, config=_config)
        except SearchError as e:
            return f'Error fetching page: {e.message}'
        if text is None:
            return _fetch_text(target, offset)
        return _paginate(text, offset)
