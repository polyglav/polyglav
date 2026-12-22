from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from polyglav.config import Config


class SearchError(Exception):
    def __init__(self, provider: str, message: str,
                 status: int | None = None):
        super().__init__(message)
        self.provider = provider
        self.message = message
        self.status = status


class SearchProvider:
    name: str = ''
    label: str = ''
    env_key: str = ''
    needs_key: bool = False
    caps: frozenset[str] = frozenset()

    def search(self, query: str, *, key: str = '', count: int = 10,
               domains: list[str] | None = None,
               recency: str | None = None) -> list[dict]:
        raise NotImplementedError


class FetchProvider:
    name: str = ''
    label: str = ''
    env_key: str = ''
    needs_key: bool = False

    def fetch(self, url: str, *, key: str = '') -> str:
        raise NotImplementedError


@dataclass
class SearchResponse:
    provider: str
    label: str
    results: list[dict]
    fallback_from: str = ''
    fallback_label: str = ''
    fallback_error: str = ''
    ignored: list[str] = field(default_factory=list)


class SearchKeyStore:
    FILENAME = 'search.json'

    def __init__(self, config: Config | None = None,
                 base: Path | None = None):
        if base is not None:
            home = Path(base)
        elif config is not None:
            home = Path(getattr(config, 'global_dir', None)
                        or Config.GLOBAL_DIR or Path.home())
        else:
            home = Path(Config.GLOBAL_DIR or Path.home())
        self.path = home / '.config' / 'polyglav' / self.FILENAME
        self._keys: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for name, value in data.items():
            if isinstance(value, str) and value:
                self._keys[str(name)] = value
            elif isinstance(value, dict) and value.get('api_key'):
                self._keys[str(name)] = str(value['api_key'])

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._keys, indent=2) + '\n')
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def stored(self, provider: str) -> str:
        return self._keys.get(provider, '')

    def set(self, provider: str, key: str) -> None:
        self._keys[provider] = key
        self._save()

    def remove(self, provider: str) -> bool:
        if provider not in self._keys:
            return False
        del self._keys[provider]
        self._save()
        return True

    def all(self) -> dict[str, str]:
        return dict(self._keys)


class WebRegistry:
    def __init__(self, config: Config | None = None,
                 keys: SearchKeyStore | None = None):
        self._config = config
        self.keys = keys
        self._search: dict[str, SearchProvider] = {}
        self._fetch: dict[str, FetchProvider] = {}
        self._default_search = ''
        self._default_fetch = ''

    def key_store(self, config: Config | None = None) -> SearchKeyStore:
        if self.keys is None:
            self.keys = SearchKeyStore(config or self._config)
        return self.keys

    def key_for(self, provider_name: str,
                config: Config | None = None) -> str:
        store = self.key_store(config)
        stored = store.stored(provider_name)
        if stored:
            return stored
        provider = self._search.get(provider_name) or self._fetch.get(provider_name)
        env_name = getattr(provider, 'env_key', '') if provider else ''
        if env_name:
            return os.environ.get(env_name, '')
        return ''

    def register_search(self, name: str, provider: SearchProvider,
                        default: bool = False) -> None:
        provider.name = name
        if not provider.label:
            provider.label = name
        self._search[name] = provider
        if default or not self._default_search:
            self._default_search = name

    def register_fetch(self, name: str, provider: FetchProvider,
                       default: bool = False) -> None:
        provider.name = name
        if not provider.label:
            provider.label = name
        self._fetch[name] = provider
        if default or not self._default_fetch:
            self._default_fetch = name

    def search_provider_names(self) -> list[str]:
        return sorted(self._search)

    def fetch_provider_names(self) -> list[str]:
        return sorted(self._fetch)

    def default_search_name(self) -> str:
        return self._default_search

    def default_search_label(self) -> str:
        provider = self._search.get(self._default_search)
        return provider.label if provider else ''

    def search_provider(self, config: Config | None = None) -> SearchProvider:
        cfg = config if config is not None else self._config
        configured = ''
        if cfg is not None:
            configured = str(cfg.get('search_provider', '') or '').strip()
        name = configured or self._default_search
        if not name:
            raise SearchError(
                '', 'No web search provider loaded. Enable a search provider plugin.')
        provider = self._search.get(name)
        if provider is None:
            available = ', '.join(self.search_provider_names()) or 'none'
            raise SearchError(
                name, f'Search provider "{name}" is not loaded. '
                      f'Available: {available}')
        return provider

    def fallback_provider(self, config: Config | None = None,
                          primary: SearchProvider | None = None) -> SearchProvider | None:
        cfg = config if config is not None else self._config
        configured = ''
        if cfg is not None:
            configured = str(cfg.get('search_fallback', '') or '').strip()
        if configured.lower() in ('off', 'none', 'false', '0'):
            return None
        name = configured or self._default_search
        if not name:
            return None
        if primary is not None and name == primary.name:
            return None
        return self._search.get(name)

    def _call_search(self, provider: SearchProvider, query: str, *,
                     count: int, domains: list[str] | None,
                     recency: str | None, key: str) -> tuple[list[dict], list[str]]:
        caps = provider.caps
        ignored: list[str] = []
        if domains and 'domains' not in caps:
            ignored.append('domains')
        if recency and 'recency' not in caps:
            ignored.append('recency')
        kwargs: dict = {'key': key, 'count': count}
        if domains and 'domains' in caps:
            kwargs['domains'] = list(domains)
        if recency and 'recency' in caps:
            kwargs['recency'] = recency
        try:
            results = provider.search(query, **kwargs)
        except SearchError:
            raise
        except Exception as e:
            raise SearchError(provider.name, str(e)) from e
        return list(results or []), ignored

    def _require_key(self, provider: SearchProvider | FetchProvider,
                     config: Config | None) -> str:
        key = self.key_for(provider.name, config)
        if provider.needs_key and not key:
            env = provider.env_key
            hint = (f' (set it with /web key {provider.name} or {env})'
                    if env else f' (set it with /web key {provider.name})')
            raise SearchError(provider.name,
                              f'{provider.label} needs an API key{hint}')
        return key

    def search(self, query: str, *, count: int = 10,
               domains: list[str] | None = None,
               recency: str | None = None,
               config: Config | None = None) -> SearchResponse:
        provider = self.search_provider(config)
        key = self._require_key(provider, config)
        try:
            results, ignored = self._call_search(
                provider, query, count=count, domains=domains,
                recency=recency, key=key)
        except SearchError as e:
            fallback = self.fallback_provider(config, provider)
            if fallback is None:
                raise SearchError(provider.name,
                                  f'{provider.label} search failed: {e.message}',
                                  e.status)
            fallback_key = self._require_key(fallback, config)
            try:
                fb_results, fb_ignored = self._call_search(
                    fallback, query, count=count, domains=domains,
                    recency=recency, key=fallback_key)
            except SearchError as fe:
                raise SearchError(
                    provider.name,
                    f'{provider.label} search failed: {e.message}; '
                    f'fallback {fallback.label} failed: {fe.message}')
            return SearchResponse(
                provider=fallback.name, label=fallback.label,
                results=fb_results, fallback_from=provider.name,
                fallback_label=provider.label,
                fallback_error=e.message, ignored=fb_ignored)
        return SearchResponse(provider=provider.name, label=provider.label,
                              results=results, ignored=ignored)

    def fetch_provider(self, config: Config | None = None) -> FetchProvider | None:
        cfg = config if config is not None else self._config
        configured = ''
        if cfg is not None:
            configured = str(cfg.get('fetch_provider', '') or '').strip()
        if not configured:
            return None
        provider = self._fetch.get(configured)
        if provider is None:
            available = ', '.join(self.fetch_provider_names()) or 'none'
            raise SearchError(
                configured, f'Fetch provider "{configured}" is not loaded. '
                            f'Available: {available}')
        return provider

    def fetch(self, url: str, config: Config | None = None) -> str | None:
        provider = self.fetch_provider(config)
        if provider is None:
            return None
        key = self._require_key(provider, config)
        try:
            return provider.fetch(url, key=key)
        except SearchError:
            raise
        except Exception as e:
            raise SearchError(provider.name, str(e)) from e

    def status(self, config: Config | None = None) -> dict:
        cfg = config if config is not None else self._config
        configured = ''
        fallback = ''
        fetch = ''
        if cfg is not None:
            configured = str(cfg.get('search_provider', '') or '').strip()
            fallback = str(cfg.get('search_fallback', '') or '').strip()
            fetch = str(cfg.get('fetch_provider', '') or '').strip()
        active = ''
        error = ''
        try:
            active = self.search_provider(cfg).name
        except SearchError as e:
            error = e.message
        providers = []
        for name in self.search_provider_names():
            provider = self._search[name]
            providers.append({
                'name': name,
                'label': provider.label,
                'default': name == self._default_search,
                'key': bool(self.key_for(name, cfg)),
            })
        active_label = self._search[active].label if active in self._search else ''
        fallback_name = fallback
        if fallback_name.lower() in ('off', 'none', 'false', '0'):
            fallback_name = ''
        elif not fallback_name:
            fallback_name = self._default_search
        fallback_label = (self._search[fallback_name].label
                          if fallback_name in self._search else fallback_name)
        return {
            'provider': active,
            'label': active_label,
            'configured': configured,
            'default': self._default_search,
            'default_label': self.default_search_label(),
            'fallback': fallback,
            'fallback_label': fallback_label,
            'fetch': fetch,
            'providers': providers,
            'fetch_providers': self.fetch_provider_names(),
            'error': error,
        }
