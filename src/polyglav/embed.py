from __future__ import annotations

import threading
import time
from typing import Iterator, Protocol, runtime_checkable

from .attachments import (decode_attachments, max_bytes_from_config,
                          store_attachments)
from .config import Config
from .config_service import ConfigError, ConfigService
from .engine import Engine, TurnResult
from .models import ModelRegistry
from .plugins.manager import PluginManager
from .providers.registry import ProviderRegistry
from .runs import RunRegistry
from .sessions.manager import SessionManager, session_id_from_name
from .sessions.turns import new_turn_id
from .workspace import Workspace


@runtime_checkable
class EventSink(Protocol):
    def emit(self, event: dict) -> None: ...


def _emit_sink(sink, event: dict) -> None:
    if sink is None:
        return
    try:
        emit = getattr(sink, 'emit', None)
        if callable(emit):
            emit(event)
        elif callable(sink):
            sink(event)
    except Exception:
        pass


class TurnHandle:
    def __init__(self, runtime: 'Runtime', turn_id: str,
                 engine: Engine | None = None, max_events: int = 0):
        self.runtime = runtime
        self.turn_id = turn_id
        self.engine = engine
        self.max_events = max(0, int(max_events or 0))
        self._sink = None
        self._cond = threading.Condition()
        self._events: list[dict] = []
        self._seq = 0
        self._closed = False
        self._result: TurnResult | None = None
        self._error: BaseException | None = None

    def _push(self, event: dict) -> None:
        with self._cond:
            self._events.append(event)
            if self.max_events and len(self._events) > self.max_events:
                del self._events[:len(self._events) - self.max_events]
            self._cond.notify_all()

    def _finish(self, result: TurnResult | None = None,
                error: BaseException | None = None) -> None:
        with self._cond:
            self._result = result
            self._error = error
            self._closed = True
            self._cond.notify_all()

    @property
    def closed(self) -> bool:
        with self._cond:
            return self._closed

    @property
    def result(self) -> TurnResult | None:
        with self._cond:
            return self._result

    @property
    def error(self) -> BaseException | None:
        with self._cond:
            return self._error

    @property
    def events_buffer(self) -> list[dict]:
        with self._cond:
            return list(self._events)

    def events(self, after_seq: int = 0,
               follow: bool = True) -> Iterator[dict]:
        last = int(after_seq or 0)
        while True:
            with self._cond:
                def ready() -> bool:
                    return any(int(e.get('seq') or 0) > last
                               for e in self._events)
                while follow and not self._closed and not ready():
                    self._cond.wait()
                pending = [e for e in self._events
                           if int(e.get('seq') or 0) > last]
                if not pending:
                    return
                event = pending[0]
                last = max(last, int(event.get('seq') or 0))
            yield event

    def __iter__(self) -> Iterator[dict]:
        return self.events()

    def wait_events(self, after_seq: int = 0,
                    timeout: float | None = None) -> tuple[list[dict], bool]:
        with self._cond:
            self._cond.wait_for(
                lambda: self._closed or any(
                    int(e.get('seq') or 0) > after_seq
                    for e in self._events),
                timeout)
            events = [e for e in self._events
                      if int(e.get('seq') or 0) > after_seq]
            return events, self._closed

    def wait(self, timeout: float | None = None) -> TurnResult:
        with self._cond:
            closed = self._cond.wait_for(lambda: self._closed, timeout)
            if not closed:
                raise TimeoutError(f'turn "{self.turn_id}" did not finish')
            if self._error is not None:
                raise self._error
            return self._result

    def cancel(self) -> bool:
        return self.runtime.cancel(self.turn_id)


class Runtime:
    def __init__(self, config: Config | None = None, *, ui=None,
                 engine: Engine | None = None, sink: EventSink | None = None,
                 plugin_manager=None, provider=None, runs=None,
                 approve_models: bool = False,
                 workspace: Workspace | None = None):
        self._fixed_engine = engine
        self._workspace = workspace
        self._ui = ui
        self._provider = provider
        self._approve_models = approve_models
        if engine is not None:
            self.config = engine.config
            self._plugin_manager = getattr(engine, '_plugin_manager', None)
            self._runs = getattr(engine, 'runs', None) or RunRegistry()
            self._sessions = engine.sessions
            self._providers = engine.providers
            self._models = engine.models
        else:
            self.config = config or Config()
            self._plugin_manager = plugin_manager
            if self._plugin_manager is None:
                self._plugin_manager = PluginManager(self.config)
                self._plugin_manager.load()
            self._runs = runs if runs is not None else RunRegistry()
            self._sessions = self._make_sessions()
            global_dir = getattr(self.config, 'global_dir', None)
            self._providers = ProviderRegistry(global_dir=global_dir)
            self._models = ModelRegistry(global_dir=global_dir)
        self._model_cache: dict[str, tuple[float, list[str], str]] = {}
        self._sink = sink
        self._decision_handler = None
        self._decision_timeout = 0.0
        self._pool_lock = threading.Lock()
        self._engines: dict[str, Engine] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._last_used: dict[str, float] = {}
        self._busy: dict[str, int] = {}
        self._handles_lock = threading.Lock()
        self._handles: dict[str, TurnHandle] = {}
        self._closed = False
        if engine is not None:
            engine.add_observer(self._route)

    @classmethod
    def open(cls, path: str | None = None, *, sink: EventSink | None = None,
             ui=None, config: Config | None = None, engine: Engine | None = None,
             plugin_manager=None, provider=None, runs=None,
             approve_models: bool = False,
             workspace: Workspace | None = None) -> 'Runtime':
        cfg = config
        if cfg is None:
            if engine is not None:
                cfg = engine.config
            elif workspace is not None:
                cfg = workspace.config()
            else:
                cfg = Config(path=path)
        return cls(cfg, ui=ui, engine=engine, sink=sink,
                   plugin_manager=plugin_manager, provider=provider, runs=runs,
                   approve_models=approve_models, workspace=workspace)

    def _make_sessions(self) -> SessionManager:
        sessions_dir = self.config.local_path.parent / 'sessions'
        storage = self.config.get('session.storage', 'json')
        store = None
        if storage == 'sqlite':
            factory = (self._plugin_manager.service('session_store')
                       if self._plugin_manager is not None else None)
            if factory is None:
                storage = 'json'
            else:
                store = factory(sessions_dir)
        return SessionManager(sessions_dir, storage=storage, store=store)

    @property
    def sessions(self) -> SessionManager:
        return self._sessions

    @property
    def runs(self) -> RunRegistry:
        return self._runs

    @property
    def plugin_manager(self):
        return self._plugin_manager

    @property
    def providers(self) -> ProviderRegistry:
        return self._providers

    @property
    def models(self) -> ModelRegistry:
        return self._models

    def _max_sessions(self) -> int:
        try:
            return max(1, int(self.config.get('serve.max_sessions', 32) or 32))
        except (TypeError, ValueError):
            return 32

    def _idle_seconds(self) -> float:
        try:
            return max(0.0, float(
                self.config.get('serve.session_idle_seconds', 1800) or 1800))
        except (TypeError, ValueError):
            return 1800.0

    def _create_engine(self, key: str) -> Engine:
        cfg = self.config.clone()
        engine = Engine(cfg, ui=self._ui, plugin_manager=self._plugin_manager,
                        provider=self._provider, runs=self._runs,
                        approve_models=self._approve_models)
        engine.sessions = self._sessions
        engine._providers = self._providers
        engine._models = self._models
        if key:
            engine.load_or_create_session(key)
        if self._decision_handler is not None:
            engine.set_decision_handler(
                self._decision_handler, timeout=self._decision_timeout)
        engine.add_observer(self._route)
        return engine

    def _evict(self, key: str) -> None:
        engine = self._engines.pop(key, None)
        self._locks.pop(key, None)
        self._last_used.pop(key, None)
        self._busy.pop(key, None)
        if engine is not None:
            try:
                engine.sessions.materialize(engine.current_session)
            except Exception:
                pass

    def _sweep_idle(self, now: float) -> None:
        idle = self._idle_seconds()
        if idle <= 0:
            return
        stale = [key for key, stamp in self._last_used.items()
                 if self._busy.get(key, 0) == 0 and now - stamp > idle]
        for key in stale:
            self._evict(key)

    def _get_engine(self, session: str | None):
        key = '' if self._fixed_engine is not None else (session or '')
        with self._pool_lock:
            if self._fixed_engine is not None:
                engine = self._fixed_engine
                lock = self._locks.setdefault('', threading.Lock())
                self._last_used[''] = time.monotonic()
                return engine, lock, ''
            now = time.monotonic()
            self._sweep_idle(now)
            engine = self._engines.get(key)
            if engine is None:
                cap = self._max_sessions()
                while len(self._engines) >= cap:
                    candidates = [k for k in self._engines
                                  if self._busy.get(k, 0) == 0]
                    if not candidates:
                        break
                    victim = min(candidates,
                                 key=lambda k: self._last_used.get(k, 0.0))
                    self._evict(victim)
                engine = self._create_engine(key)
                self._engines[key] = engine
                self._locks.setdefault(key, threading.Lock())
            self._last_used[key] = now
            return engine, self._locks[key], key

    def default_engine(self) -> Engine:
        if self._fixed_engine is not None:
            return self._fixed_engine
        return self._get_engine(None)[0]

    @property
    def engine(self) -> Engine:
        return self.default_engine()

    def engines(self) -> list[Engine]:
        if self._fixed_engine is not None:
            return [self._fixed_engine]
        with self._pool_lock:
            return list(self._engines.values())

    def _route(self, event: dict) -> None:
        turn_id = str(event.get('turn_id') or '')
        with self._handles_lock:
            handle = self._handles.get(turn_id)
        if handle is not None:
            with handle._cond:
                handle._seq += 1
                event = dict(event)
                event['seq'] = handle._seq
            _emit_sink(handle._sink, event)
            handle._push(event)
        _emit_sink(self._sink, event)

    def handle(self, turn_id: str) -> TurnHandle | None:
        with self._handles_lock:
            return self._handles.get(str(turn_id or ''))

    def handles(self) -> list[TurnHandle]:
        with self._handles_lock:
            return list(self._handles.values())

    def chat(self, prompt: str, session: str | None = None, *,
             sink: EventSink | None = None, origin: str = 'embed',
             turn_id: str | None = None,
             attachments: list | None = None) -> TurnHandle:
        decoded = decode_attachments(
            attachments, max_bytes_from_config(self.config)) if attachments else []
        tid = str(turn_id or new_turn_id())
        engine, lock, key = self._get_engine(session)
        try:
            max_events = int(self.config.get('serve.event_buffer', 2000) or 0)
        except (TypeError, ValueError):
            max_events = 2000
        handle = TurnHandle(self, tid, engine=engine, max_events=max_events)
        handle._sink = sink
        with self._handles_lock:
            self._handles[tid] = handle
        with self._pool_lock:
            self._busy[key] = self._busy.get(key, 0) + 1
        thread = threading.Thread(
            target=self._run_turn, args=(handle, prompt, session, origin, lock,
                                         key, decoded),
            daemon=True, name=f'polyglav-turn-{tid}')
        thread.start()
        return handle

    def _run_turn(self, handle: TurnHandle, prompt: str, session: str | None,
                  origin: str, lock: threading.Lock, key: str,
                  attachments: list | None = None) -> None:
        engine = handle.engine
        try:
            with lock:
                if (session and engine.current_session is not None
                        and engine.current_session.session_name != session):
                    engine.load_or_create_session(session)
                stored = None
                if attachments:
                    worktree = engine.config.local_path.parent.parent
                    stored = store_attachments(
                        worktree, engine.current_session.session_name,
                        attachments)
                result = engine.chat(
                    prompt, origin=origin, turn_id=handle.turn_id,
                    attachments=stored)
                if not result.turn_id:
                    result.turn_id = handle.turn_id
                handle._finish(result=result)
        except BaseException as e:
            handle._finish(error=e)
        finally:
            with self._pool_lock:
                self._last_used[key] = time.monotonic()
                self._busy[key] = max(0, self._busy.get(key, 0) - 1)

    def run(self, prompt: str, session: str | None = None, *,
            origin: str = 'embed',
            attachments: list | None = None) -> TurnResult:
        return self.chat(prompt, session=session, origin=origin,
                         attachments=attachments).wait()

    def set_decision_handler(self, fn, timeout: float = 0.0) -> None:
        self._decision_handler = fn
        try:
            self._decision_timeout = max(0.0, float(timeout or 0.0))
        except (TypeError, ValueError):
            self._decision_timeout = 0.0
        with self._pool_lock:
            engines = list(self._engines.values())
        if self._fixed_engine is not None:
            engines = [self._fixed_engine]
        for engine in engines:
            engine.set_decision_handler(
                self._decision_handler, timeout=self._decision_timeout)

    def _live_engines(self) -> list[Engine]:
        if self._fixed_engine is not None:
            return [self._fixed_engine]
        with self._pool_lock:
            return list(self._engines.values())

    @staticmethod
    def _reinit_engine(engine: Engine) -> None:
        if not getattr(engine, '_owns_provider', True):
            return
        try:
            engine._reinit_provider()
        except Exception:
            pass

    def update_config(self, key: str, value, *, persist: bool = True,
                      reinit_provider: bool = False) -> None:
        if persist:
            self.config.set(key, value, 'local')
        else:
            self.config.apply(key, value)
        for engine in self._live_engines():
            engine.config.apply(key, value)
            if reinit_provider:
                self._reinit_engine(engine)

    def _merged_provider_classes(self) -> dict:
        from .providers import PROVIDERS
        merged = dict(PROVIDERS)
        if self._plugin_manager is not None:
            try:
                merged.update(self._plugin_manager.provider_classes())
            except Exception:
                pass
        return merged

    @staticmethod
    def _mask_key(key: str) -> str:
        text = str(key or '')
        if not text:
            return ''
        if len(text) <= 8:
            return '****'
        return f'{text[:3]}...{text[-4:]}'

    def current_target(self) -> dict:
        ref = str(self.config.get('model') or '')
        if '/' in ref:
            provider, _, model = ref.partition('/')
        else:
            provider, model = '', ref
        base = str(self.config.get('base_url') or '')
        if provider and not base:
            base = self._providers.base_url_for(provider, '')
        return {
            'provider': provider,
            'model': model,
            'base_url': base,
            'mode': self.config.get('mode', 'read'),
        }

    def provider_entries(self) -> list[dict]:
        entries = []
        for entry in self._providers.all():
            entries.append({
                'provider': entry.provider,
                'base_url': entry.base_url,
                'api_key': self._mask_key(entry.api_key),
                'has_key': bool(entry.api_key),
                'added_at': entry.added_at,
                'last_used': entry.last_used,
            })
        return entries

    def _provider_base(self, provider: str, base_url: str = '') -> str:
        if base_url:
            return base_url
        stored = self._providers.base_url_for(provider, '')
        if stored:
            return stored
        merged = self._merged_provider_classes()
        factory = merged.get(provider)
        return str(getattr(factory, 'DEFAULT_BASE_URL', '') or '')

    def connect_provider(self, provider: str, base_url: str = '',
                         api_key: str | None = None,
                         model: str = '') -> dict:
        from .providers import detect_provider
        name = str(provider or '').strip()
        base = str(base_url or '').strip()
        merged = self._merged_provider_classes()
        if not name:
            if base:
                name = detect_provider(base, merged)
            if not name:
                raise ValueError('provider is required')
        if name not in merged and not base:
            raise ValueError(f'Unknown provider "{name}"')
        existing = self._providers.find(name)
        candidate_key = (existing.api_key if existing is not None else '')
        if api_key is not None:
            candidate_key = str(api_key).strip()
        check_base = self._provider_base(name, base)
        engine = self.default_engine()
        ok, message, models = engine.check_connection(
            base_url=check_base, api_key=candidate_key,
            model=model or None, provider=name)
        if not ok:
            return {'provider': name, 'connected': False,
                    'message': message, 'models': []}
        self._providers.put(name, base_url=base, api_key=candidate_key)
        if model:
            self._models.put(name, str(model))
            self.update_config('model', f'{name}/{model}',
                               persist=True, reinit_provider=True)
        else:
            for instance in self._live_engines():
                self._reinit_engine(instance)
        return {'provider': name, 'connected': True,
                'message': message, 'models': list(models or [])}

    def remove_provider(self, provider: str) -> bool:
        removed = self._providers.remove(str(provider or ''))
        if removed:
            for instance in self._live_engines():
                self._reinit_engine(instance)
        return removed

    def check_provider(self, provider: str | None = None,
                       base_url: str = '', api_key: str | None = None,
                       model: str | None = None) -> dict:
        engine = self.default_engine()
        target = self.current_target()
        name = str(provider or target['provider'] or '').strip()
        if not name:
            return {'provider': '', 'connected': False,
                    'message': 'No provider configured', 'models': []}
        check_base = self._provider_base(name, str(base_url or ''))
        key = api_key if api_key is not None else None
        ok, message, models = engine.check_connection(
            base_url=check_base, api_key=key,
            model=model if model is not None else '',
            provider=name)
        return {'provider': name, 'connected': bool(ok),
                'message': message, 'models': list(models or [])}

    def provider_models(self, provider: str, refresh: bool = False) -> dict:
        name = str(provider or '').strip()
        if not name:
            raise ValueError('provider is required')
        cached = self._model_cache.get(name)
        now = time.monotonic()
        if cached is not None and not refresh and now - cached[0] < 300:
            return {'provider': name, 'models': list(cached[1]),
                    'error': cached[2], 'cached': True}
        engine = self.default_engine()
        models, error = engine.list_models(
            provider=name, base_url=self._provider_base(name),
            api_key=self._providers.api_key_for(name), model='')
        models = list(models or [])
        error_text = str(error or '')
        self._model_cache[name] = (now, models, error_text)
        return {'provider': name, 'models': models, 'error': error_text,
                'cached': False}

    def select_model(self, provider: str, model: str) -> dict:
        name = str(provider or '').strip()
        target = str(model or '').strip()
        if not name or not target:
            raise ValueError('provider and model are required')
        if name not in self._merged_provider_classes() and \
                self._providers.find(name) is None:
            raise ValueError(f'Unknown provider "{name}"')
        self._models.put(name, target)
        self.update_config('model', f'{name}/{target}',
                           persist=True, reinit_provider=True)
        return self.current_target()

    def list_tools(self, session: str | None = None) -> list[dict]:
        engine, lock, _key = self._get_engine(session)
        with lock:
            if (session and engine.current_session is not None
                    and engine.current_session.session_name != session):
                engine.load_or_create_session(session)
            schemas = engine._init_tooling() or []
            registry = getattr(engine, '_tool_registry', None)
            out: list[dict] = []
            if registry is not None:
                for schema in schemas:
                    fn = schema.get('function') or {}
                    name = fn.get('name', '')
                    info = registry.info(name) or {}
                    out.append({
                        'name': name,
                        'description': fn.get('description', ''),
                        'category': info.get('category', ''),
                        'permission': info.get('permission', ''),
                        'loop': registry.loop_for(name),
                        'aliases': registry.aliases_for(name),
                        'parameters': fn.get('parameters') or {},
                    })
            out.sort(key=lambda item: item['name'])
            return out

    def execute_tool(self, name: str, arguments: dict | None = None,
                     session: str | None = None) -> dict:
        engine, lock, key = self._get_engine(session)
        tool_name = str(name or '').strip()
        if arguments is not None and not isinstance(arguments, dict):
            raise ValueError('arguments must be an object')
        args = dict(arguments or {})
        with lock:
            if (session and engine.current_session is not None
                    and engine.current_session.session_name != session):
                engine.load_or_create_session(session)
            engine._init_tooling()
            registry = getattr(engine, '_tool_registry', None)
            if registry is None or not getattr(engine, '_tool_policy', None):
                return {'error': 'Tool calling is disabled'}
            if not registry.is_registered(tool_name):
                return {'error': f'Unknown tool "{tool_name}"'}
            is_loop = bool(registry.loop_for(tool_name))
            if not is_loop:
                return engine.execute_tool(tool_name, args)
        handle = self._start_work_turn(
            engine, lock, key,
            lambda instance, tid: instance.chat_tool(
                tool_name, args, turn_id=tid))
        return {'status': 'running', 'turn_id': handle.turn_id, 'loop': True}

    def _start_work_turn(self, engine: Engine, lock: threading.Lock, key: str,
                         work) -> TurnHandle:
        tid = new_turn_id()
        try:
            max_events = int(self.config.get('serve.event_buffer', 2000) or 0)
        except (TypeError, ValueError):
            max_events = 2000
        handle = TurnHandle(self, tid, engine=engine, max_events=max_events)
        with self._handles_lock:
            self._handles[tid] = handle
        with self._pool_lock:
            self._busy[key] = self._busy.get(key, 0) + 1
        thread = threading.Thread(
            target=self._run_work_turn,
            args=(handle, work, lock, key),
            daemon=True, name=f'polyglav-turn-{tid}')
        thread.start()
        return handle

    def _run_work_turn(self, handle: TurnHandle, work, lock: threading.Lock,
                       key: str) -> None:
        engine = handle.engine
        try:
            with lock:
                result = work(engine, handle.turn_id)
                if result is not None and not result.turn_id:
                    result.turn_id = handle.turn_id
                handle._finish(result=result)
        except BaseException as e:
            handle._finish(error=e)
        finally:
            with self._pool_lock:
                self._last_used[key] = time.monotonic()
                self._busy[key] = max(0, self._busy.get(key, 0) - 1)

    def run_role(self, role_name: str, task: str, session: str | None = None,
                 mode: str = '') -> TurnHandle:
        name = str(role_name or '').strip()
        if not name:
            raise ValueError('role name is required')
        engine, lock, key = self._get_engine(session)
        with lock:
            if (session and engine.current_session is not None
                    and engine.current_session.session_name != session):
                engine.load_or_create_session(session)
            if engine.roles is None or engine.roles.find(name) is None:
                raise LookupError(f'Unknown role: {name}')
        return self._start_work_turn(
            engine, lock, key,
            lambda instance, tid: instance.run_subagent_turn(
                name, str(task or ''), mode=mode, turn_id=tid))

    def run_team(self, team_name: str, task: str,
                 session: str | None = None) -> TurnHandle:
        name = str(team_name or '').strip()
        if not name:
            raise ValueError('team name is required')
        engine, lock, key = self._get_engine(session)
        with lock:
            if (session and engine.current_session is not None
                    and engine.current_session.session_name != session):
                engine.load_or_create_session(session)
            if engine.teams is None:
                raise ValueError('teams plugin is not loaded')
            team = engine.teams.find(name)
            if team is None:
                raise LookupError(f'Unknown team: {name}')
        return self._start_work_turn(
            engine, lock, key,
            lambda instance, tid: instance.run_team_turn(
                team, str(task or ''), turn_id=tid))

    def _catalog_adapter(self, kind: str):
        engine = self.default_engine()
        adapter = engine.catalog.get(kind)
        if adapter is None:
            raise ValueError(f'{kind} catalog is not available')
        return engine, adapter

    def list_roles(self) -> list[dict]:
        engine, adapter = self._catalog_adapter('role')
        if engine.roles is None:
            return []
        return adapter.entries(engine)

    def get_role(self, name: str) -> dict | None:
        engine, adapter = self._catalog_adapter('role')
        if engine.roles is None:
            return None
        return adapter.get(engine, str(name or ''))

    def validate_role(self, name: str, values: dict) -> dict:
        engine, adapter = self._catalog_adapter('role')
        errors = adapter.validate_role(engine, str(name or ''), values or {})
        return {'name': str(name or ''), 'valid': not errors, 'errors': errors}

    def save_role(self, name: str, values: dict) -> dict:
        engine, adapter = self._catalog_adapter('role')
        return adapter.put_role(engine, str(name or ''), dict(values or {}))

    def delete_role(self, name: str) -> bool:
        engine, adapter = self._catalog_adapter('role')
        return adapter.delete_role(engine, str(name or ''))

    def list_teams(self) -> list[dict]:
        engine, adapter = self._catalog_adapter('team')
        if engine.teams is None:
            return []
        return adapter.entries(engine)

    def get_team(self, name: str) -> dict | None:
        engine, adapter = self._catalog_adapter('team')
        if engine.teams is None:
            return None
        return adapter.get(engine, str(name or ''))

    def validate_team(self, name: str, values: dict) -> dict:
        engine, adapter = self._catalog_adapter('team')
        errors = adapter.validate_team(engine, str(name or ''), values or {})
        return {'name': str(name or ''), 'valid': not errors, 'errors': errors}

    def save_team(self, name: str, values: dict) -> dict:
        engine, adapter = self._catalog_adapter('team')
        return adapter.put_team(engine, str(name or ''), dict(values or {}))

    def delete_team(self, name: str) -> bool:
        engine, adapter = self._catalog_adapter('team')
        return adapter.delete_team(engine, str(name or ''))

    def list_skills(self) -> list[dict]:
        engine = self.default_engine()
        registry = engine.skills
        if registry is None:
            return []
        out = []
        for skill in registry.all():
            out.append({
                'name': skill.name,
                'description': getattr(skill, 'description', '') or '',
                'tags': list(getattr(skill, 'tags', []) or []),
                'origin': registry.origin(skill.name),
            })
        return out

    def get_skill(self, name: str) -> dict | None:
        engine = self.default_engine()
        registry = engine.skills
        if registry is None:
            return None
        skill = registry.find(str(name or ''))
        if skill is None:
            return None
        return {
            'name': skill.name,
            'description': getattr(skill, 'description', '') or '',
            'content': getattr(skill, 'content', '') or '',
            'tags': list(getattr(skill, 'tags', []) or []),
            'origin': registry.origin(skill.name),
        }

    def plugin_entries(self) -> list[dict]:
        manager = self._plugin_manager
        if manager is None:
            return []
        entries = []
        for info in manager.status():
            entries.append({
                'name': info.name,
                'version': info.version,
                'description': info.description,
                'origin': info.origin,
                'status': info.status,
                'error': info.error,
                'depends': list(info.depends or []),
                'provides': {
                    key: sorted(value.keys()) if isinstance(value, dict)
                    else list(value or [])
                    for key, value in (info.provides or {}).items()
                },
            })
        entries.sort(key=lambda item: item['name'])
        return entries

    def set_plugin_enabled(self, name: str, enabled: bool) -> dict:
        manager = self._plugin_manager
        if manager is None:
            raise ValueError('plugin manager is not available')
        info = manager.get(name)
        if info is None:
            raise LookupError(f'Unknown plugin: {name}')
        configured = self.config.get('plugins') or []
        if isinstance(configured, list) and configured:
            names = {str(item) for item in configured}
        else:
            names = {entry.name for entry in manager.status()}
        if enabled:
            names.add(name)
        else:
            names.discard(name)
        self.update_config('plugins', sorted(names), persist=True)
        manager.load()
        updated = manager.get(name)
        if updated is None:
            raise LookupError(f'Unknown plugin: {name}')
        return {
            'name': updated.name,
            'status': updated.status,
            'error': updated.error,
            'enabled': name in names,
        }

    def describe_workspace(self) -> dict:
        workspace = self._workspace
        cfg = self.config
        data = {
            'id': workspace.id if workspace is not None else '',
            'root': str(cfg.local_path.parent.parent),
            'global_dir': str(getattr(cfg, 'global_dir', '') or ''),
            'plugin_roots': list(cfg.get('plugin_roots') or []),
            'plugins': list(cfg.get('plugins') or []),
            'mode': cfg.get('mode', 'read'),
            'model': cfg.get('model', ''),
            'catalog_write': bool(cfg.get('serve.catalog_write', False)),
            'config_write': bool(cfg.get('serve.config_write', False)),
        }
        return data

    def update_workspace(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError('workspace patch must be an object')
        allowed = {'mode', 'model', 'plugins', 'plugin_roots',
                   'catalog_write', 'config_write'}
        unknown = sorted(set(patch) - allowed)
        if unknown:
            raise ValueError(f'unknown workspace field(s): {", ".join(unknown)}')
        reload_plugins = False
        for key, value in patch.items():
            if key == 'mode':
                if str(value) not in ('read', 'write'):
                    raise ValueError('mode must be read or write')
                self.update_config('mode', str(value), persist=True,
                                   reinit_provider=False)
            elif key == 'model':
                if not isinstance(value, str):
                    raise ValueError('model must be a string')
                ref = value.strip()
                if '/' in ref:
                    provider, _, model = ref.partition('/')
                    self._models.put(provider, model)
                self.update_config('model', ref, persist=True,
                                   reinit_provider=True)
            elif key == 'plugins':
                if not isinstance(value, list) or any(
                        not isinstance(item, str) for item in value):
                    raise ValueError('plugins must be a list of strings')
                self.update_config('plugins', list(value), persist=True)
                reload_plugins = True
            elif key == 'plugin_roots':
                if not isinstance(value, list) or any(
                        not isinstance(item, str) for item in value):
                    raise ValueError('plugin_roots must be a list of strings')
                self.update_config('plugin_roots', list(value), persist=True)
                reload_plugins = True
            elif key in ('catalog_write', 'config_write'):
                if not isinstance(value, bool):
                    raise ValueError(f'{key} must be a boolean')
                self.update_config(f'serve.{key}', value, persist=True)
        if reload_plugins and self._plugin_manager is not None:
            self._plugin_manager.load()
        return self.describe_workspace()

    @staticmethod
    def _is_secret_key(key: str) -> bool:
        name = str(key or '')
        return (name in ('api_key', 'serve.token')
                or name.endswith('.api_key') or name.endswith('.token'))

    def config_listing(self) -> list[dict]:
        service = ConfigService(self.config)
        items = []
        for key in service.keys():
            value = self.config.data.get(key)
            if self._is_secret_key(key) and isinstance(value, str) and value:
                value = self._mask_key(value)
            items.append({
                'key': key,
                'value': value,
                'origin': service.origin(key),
                'description': service.description(key),
                'owner': service.owner(key),
                'default': service.default(key),
            })
        return items

    def set_config(self, key: str, value) -> dict:
        service = ConfigService(self.config)
        try:
            service.validate(key)
        except ConfigError as e:
            raise ValueError(str(e)) from None
        reinit = key in ('model', 'base_url', 'api_key')
        self.update_config(key, value, persist=True, reinit_provider=reinit)
        shown = value
        if self._is_secret_key(key) and isinstance(shown, str) and shown:
            shown = self._mask_key(shown)
        return {'key': key, 'value': shown, 'origin': 'local'}

    def cancel(self, turn_id: str) -> bool:
        handle = self.handle(turn_id)
        if handle is None or handle.engine is None:
            return False
        return handle.engine.request_cancel(turn_id)

    def rename_session(self, old: str, new: str) -> bool:
        old_name = str(old or '').strip()
        fixed = None
        with self._pool_lock:
            if self._fixed_engine is not None:
                cur = getattr(self._fixed_engine, 'current_session', None)
                if cur is not None and cur.session_name == old_name:
                    if self._busy.get('', 0) > 0:
                        raise ValueError('session is running')
                    fixed = self._fixed_engine
            elif old_name in self._engines:
                if self._busy.get(old_name, 0) > 0:
                    raise ValueError('session is running')
                self._evict(old_name)
        changed = self._sessions.rename(old_name, new)
        if changed and fixed is not None:
            fixed.current_session.session_name = str(new).strip()
            fixed.current_session.session_id = session_id_from_name(
                str(new).strip())
            fixed.current_session._dirty = True
        return changed

    def delete_session(self, name: str) -> bool:
        key = str(name or '').strip()
        with self._pool_lock:
            if self._fixed_engine is not None:
                if self._busy.get('', 0) > 0:
                    raise ValueError('session is running')
                cur = getattr(self._fixed_engine, 'current_session', None)
                if cur is not None and cur.session_name == key:
                    fresh = self._sessions.create(role=getattr(
                        self._fixed_engine, 'role', ''))
                    self._fixed_engine.current_session = fresh
                    run = getattr(self._fixed_engine, 'current_run', None)
                    if run is not None:
                        run.session = fresh.session_name
                        run.session_id = fresh.session_id
            elif key in self._engines:
                if self._busy.get(key, 0) > 0:
                    raise ValueError('session is running')
                self._evict(key)
        return self._sessions.delete(key)

    @property
    def memory(self):
        if self._plugin_manager is None:
            return None
        return self._plugin_manager.service('memory')

    def _worktree(self):
        return self.config.local_path.parent.parent

    @staticmethod
    def _valid_memory_scope(scope: str) -> str:
        value = str(scope or '').strip().lower()
        if value not in ('role', 'team', 'job'):
            raise ValueError('scope must be role, team, or job')
        return value

    def read_memory(self, scope: str, name: str) -> dict:
        service = self.memory
        if service is None:
            raise ValueError('memory plugin is not loaded')
        scope_value = self._valid_memory_scope(scope)
        target = str(name or '').strip()
        if not target:
            raise ValueError('memory name is required')
        worktree = self._worktree()
        content = service.read_memory(worktree, scope_value, target)
        path = service.memory_path(worktree, scope_value, target)
        return {
            'scope': scope_value,
            'name': target,
            'content': content,
            'exists': path.exists(),
        }

    def write_memory(self, scope: str, name: str, content: str) -> dict:
        service = self.memory
        if service is None:
            raise ValueError('memory plugin is not loaded')
        scope_value = self._valid_memory_scope(scope)
        target = str(name or '').strip()
        if not target:
            raise ValueError('memory name is required')
        if not isinstance(content, str):
            raise ValueError('content must be a string')
        path = service.write_memory(
            self._worktree(), scope_value, target, content)
        return {
            'scope': scope_value,
            'name': target,
            'content': content,
            'exists': True,
            'path': str(path),
        }

    def delete_memory(self, scope: str, name: str) -> bool:
        service = self.memory
        if service is None:
            raise ValueError('memory plugin is not loaded')
        scope_value = self._valid_memory_scope(scope)
        target = str(name or '').strip()
        if not target:
            raise ValueError('memory name is required')
        path = service.memory_path(self._worktree(), scope_value, target)
        if not path.exists():
            return False
        try:
            path.unlink()
            return True
        except OSError:
            return False

    def close(self) -> None:
        self._closed = True
        with self._pool_lock:
            engines = list(self._engines.values())
        if self._fixed_engine is not None:
            engines = [self._fixed_engine]
        for engine in engines:
            try:
                engine.sessions.materialize(engine.current_session)
            except Exception:
                pass
