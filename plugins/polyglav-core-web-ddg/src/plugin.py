from __future__ import annotations

import search


class DuckDuckGoProvider:
    name = 'duckduckgo'
    label = 'web scraping'
    env_key = ''
    needs_key = False
    caps: frozenset[str] = frozenset()

    def search(self, query: str, *, key: str = '', count: int = 10,
               domains: list[str] | None = None,
               recency: str | None = None) -> list[dict]:
        return search.search(query, count)


PROVIDER = DuckDuckGoProvider()


def register_services(services) -> None:
    web = services.get('web')
    if web is None:
        return
    web.register_search('duckduckgo', PROVIDER, default=True)
