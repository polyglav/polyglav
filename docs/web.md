# Web Search

`polyglav-core-web` owns the `web_search` and `web_fetch` tools, the provider registry (`services['web']`), the `/web` commands, and the `polyglav web` CLI. Search and page extraction are pluggable: a provider plugin registers itself with the registry, and `polyglav-core-web` keeps the normalized result shape and tool behavior.

The default backend is the bundled `polyglav-core-web-ddg` plugin. It scrapes a search results page with no key and registers as the default and fallback provider with the display label `web scraping`. Onboarding and status output use that label instead of naming the vendor.

## How selection works

| Key | Default | Meaning |
|-----|---------|---------|
| `search_provider` | `""` | Provider name, empty uses the registered default backend |
| `search_fallback` | `""` | Provider retried once on a runtime search failure, empty uses the default backend, `off` disables |
| `fetch_provider` | `""` | Provider for `web_fetch` page text, empty uses built-in HTTP extraction |
| `search_results` | `10` | Default result count for `web_search` |

A missing API key for an explicitly selected provider is an error with no fallback. A runtime failure (HTTP error, timeout, bad response) retries the fallback once and prefixes the result with the failure reason. When no provider is registered, `web_search` returns an error naming the missing plugin instead of an empty result list.

Keys live in `~/.config/polyglav/search.json` with mode `0600`, separate from `config.json` so project-local config never holds secrets. A provider's environment variable is used when no key is stored. Manage keys and selection with `/web status`, `/web provider <name>`, `/web fallback <name>`, `/web fetch <name>`, `/web key <provider> [key]`, `/web test <query>`, or the matching `polyglav web` CLI subcommands.

`web_search` accepts optional `domains`, `recency`, and `count` filters. A provider declares which filters it supports in `caps`. An unsupported filter is dropped and the result names it in a header line, so the model can tell a missing filter from a missing result.

## Writing a provider plugin

A provider plugin declares its dependency on `polyglav-core-web`, lists its provider entries in the manifest, and registers from `register_services`:

```json
{
  "name": "polyglav-core-web-example",
  "depends": ["polyglav-core-web"],
  "provides": {
    "search": [{"name": "example", "label": "Example Search"}],
    "fetch": [{"name": "example", "label": "Example Extract"}]
  }
}
```

```python
class ExampleSearch:
    name = 'example'
    label = 'Example Search'
    env_key = 'EXAMPLE_API_KEY'
    needs_key = True
    caps = frozenset({'domains', 'recency'})

    def search(self, query, *, key='', count=10,
               domains=None, recency=None):
        return [{'title': '', 'url': '', 'snippet': '', 'content': ''}]


def register_services(services):
    services['web'].register_search('example', ExampleSearch())
```

A search provider returns a list of normalized results with `title`, `url`, and `snippet`, and may include `content` when the vendor returns extracted page text. A fetch provider implements `fetch(url, *, key='') -> str` and is selected with `fetch_provider`. Provider classes do not need to import the core plugin: the registry accepts any object with the matching methods and attributes.

Plugins load in dependency order, so `polyglav-core-web` publishes `services['web']` before a dependent provider registers itself. A disabled dependency disables its dependents, and a missing one is an error.

## Provider catalog

Every vendor below is planned as a separate bundled plugin. Only the default scraping plugin ships today, and the rest stay disabled until enabled with `/plugins enable <plugin>` and given a key with `/web key <provider> <key>`.

| Provider | Plugin | Role | Key | Capabilities | Notes |
|----------|--------|------|-----|--------------|-------|
| Apify RAG Web Browser | `polyglav-core-web-apify` | search, extract | `APIFY_TOKEN` | `excerpts` | One-call search plus markdown content, slower than a dedicated search API, also reachable through its MCP server |
| Brave Search API | `polyglav-core-web-brave` | search | `BRAVE_API_KEY` | `domains`, `recency` | Independent index, web and news results, simple REST JSON |
| Bright Data | `polyglav-core-web-brightdata` | extract, search | `BRIGHTDATA_TOKEN` | `domains` | Web Unlocker for anti-bot pages and SERP API, prefer MCP for browser and unlocking workflows |
| Browserbase | none planned | interactive browser | | | Not a search or fetch API, it runs live browser sessions, use MCP or a future browser plugin |
| DuckDuckGo | `polyglav-core-web-ddg` | search | none | | Default and fallback backend labeled `web scraping`, shipped and enabled by default |
| Exa | `polyglav-core-web-exa` | search, extract | `EXA_API_KEY` | `domains`, `recency`, `excerpts` | Semantic search and clean page text |
| Firecrawl | `polyglav-core-web-firecrawl` | search, extract | `FIRECRAWL_API_KEY` | `domains`, `excerpts` | Search, crawl, scrape, and markdown extraction through one API |
| Linkup | `polyglav-core-web-linkup` | search | `LINKUP_API_KEY` | `domains`, `recency`, `answer` | Grounded answers with citations or raw search results |
| Parallel Search API | `polyglav-core-web-parallel` | search, extract | `PARALLEL_API_KEY` | `domains`, `recency`, `excerpts` | Objective and keyword queries, source policy allowlists and blocklists, excerpts plus a separate extract API |
| SerpApi | `polyglav-core-web-serpapi` | search | `SERPAPI_API_KEY` | `recency` | Unified access to Google, Bing, DuckDuckGo, and other engines plus news, maps, and shopping results |
| Tavily | `polyglav-core-web-tavily` | search, extract | `TAVILY_API_KEY` | `domains`, `recency`, `excerpts`, `answer` | AI-native search with configurable depth, extracted content, and citations |

Bright Data, Browserbase, and Apify expose MCP servers. `polyglav-core-mcp` is off by default and can connect to them when a workflow needs browser automation or anti-bot access beyond search and extraction.

The registry keeps search and fetch separate, so a plugin can provide one or both. Firecrawl, Exa, Tavily, Parallel, and Apify can back both `web_search` and `web_fetch`. Brave, Linkup, SerpApi, and the default scraping backend provide search only. Bright Data is primarily an extract backend.
