from __future__ import annotations

import threading
from typing import Iterator, Protocol, runtime_checkable

from .config import Config
from .engine import Engine, TurnResult
from .sessions.turns import new_turn_id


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
    def __init__(self, runtime: 'Runtime', turn_id: str):
        self.runtime = runtime
        self.turn_id = turn_id
        self._sink = None
        self._cond = threading.Condition()
        self._events: list[dict] = []
        self._closed = False
        self._result: TurnResult | None = None
        self._error: BaseException | None = None

    def _push(self, event: dict) -> None:
        with self._cond:
            self._events.append(event)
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
        index = 0
        with self._cond:
            while (index < len(self._events)
                   and int(self._events[index].get('seq') or 0) <= after_seq):
                index += 1
        while True:
            with self._cond:
                while (index >= len(self._events)
                       and not self._closed and follow):
                    self._cond.wait()
                if index >= len(self._events):
                    return
                event = self._events[index]
                index += 1
            yield event

    def __iter__(self) -> Iterator[dict]:
        return self.events()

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
                 approve_models: bool = False):
        if engine is not None:
            self.engine = engine
            self.config = engine.config
        else:
            self.config = config or Config()
            self.engine = Engine(self.config, ui=ui,
                                 plugin_manager=plugin_manager,
                                 provider=provider, runs=runs,
                                 approve_models=approve_models)
        self._sink = sink
        self._turn_lock = threading.Lock()
        self._handles_lock = threading.Lock()
        self._handles: dict[str, TurnHandle] = {}
        self._closed = False
        self.engine.add_observer(self._route)

    @classmethod
    def open(cls, path: str | None = None, *, sink: EventSink | None = None,
             ui=None, config: Config | None = None, engine: Engine | None = None,
             plugin_manager=None, provider=None, runs=None,
             approve_models: bool = False) -> 'Runtime':
        cfg = config
        if cfg is None:
            cfg = engine.config if engine is not None else Config(path=path)
        return cls(cfg, ui=ui, engine=engine, sink=sink,
                   plugin_manager=plugin_manager, provider=provider, runs=runs,
                   approve_models=approve_models)

    def _route(self, event: dict) -> None:
        turn_id = str(event.get('turn_id') or '')
        with self._handles_lock:
            handle = self._handles.get(turn_id)
        if handle is not None:
            _emit_sink(handle._sink, event)
            handle._push(event)
        _emit_sink(self._sink, event)

    def handle(self, turn_id: str) -> TurnHandle | None:
        with self._handles_lock:
            return self._handles.get(str(turn_id or ''))

    def chat(self, prompt: str, session: str | None = None, *,
             sink: EventSink | None = None, origin: str = 'embed',
             turn_id: str | None = None) -> TurnHandle:
        tid = str(turn_id or new_turn_id())
        handle = TurnHandle(self, tid)
        handle._sink = sink
        with self._handles_lock:
            self._handles[tid] = handle
        thread = threading.Thread(
            target=self._run_turn, args=(handle, prompt, session, origin),
            daemon=True, name=f'polyglav-turn-{tid}')
        thread.start()
        return handle

    def _run_turn(self, handle: TurnHandle, prompt: str, session: str | None,
                  origin: str) -> None:
        try:
            with self._turn_lock:
                if session and (self.engine.current_session is None
                                or self.engine.current_session.session_name
                                != session):
                    self.engine.load_or_create_session(session)
                result = self.engine.chat(
                    prompt, origin=origin, turn_id=handle.turn_id)
                if not result.turn_id:
                    result.turn_id = handle.turn_id
                handle._finish(result=result)
        except BaseException as e:
            handle._finish(error=e)

    def run(self, prompt: str, session: str | None = None, *,
            origin: str = 'embed') -> TurnResult:
        return self.chat(prompt, session=session, origin=origin).wait()

    def cancel(self, turn_id: str) -> bool:
        return self.engine.request_cancel(turn_id)

    @property
    def sessions(self):
        return self.engine.sessions

    def close(self) -> None:
        self._closed = True
        try:
            self.engine.sessions.materialize(self.engine.current_session)
        except Exception:
            pass
