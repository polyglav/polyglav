import threading
import time


class _Pending:
    def __init__(self, event: dict, timeout: float):
        self.event = event
        self.timeout = timeout
        self.done = threading.Event()
        self.result: dict | None = None


class DecisionBroker:
    def __init__(self, runtime, timeout: float = 120.0):
        self.runtime = runtime
        try:
            self.timeout = max(0.0, float(timeout or 0.0))
        except (TypeError, ValueError):
            self.timeout = 0.0
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}

    @staticmethod
    def _default(event: dict) -> dict:
        if event.get('type') == 'permission.request':
            return {'decision': 'deny'}
        return {'answer': ''}

    def handle(self, event: dict) -> dict:
        request_id = str(event.get('request_id') or '')
        if not request_id:
            return self._default(event)
        entry = _Pending(event, self.timeout)
        with self._lock:
            self._pending[request_id] = entry
        try:
            if self.timeout <= 0:
                entry.done.wait()
            else:
                entry.done.wait(self.timeout)
        finally:
            with self._lock:
                self._pending.pop(request_id, None)
        result = entry.result
        if isinstance(result, dict):
            return result
        return self._default(event)

    @staticmethod
    def _validate(event: dict, decision: str, answer) -> tuple[dict | None, str]:
        event_type = event.get('type')
        if event_type == 'permission.request':
            if decision not in ('allow', 'deny'):
                return None, 'permission decisions are "allow" or "deny"'
            return {'decision': decision}, ''
        if event_type == 'ask.request':
            if decision == 'answer':
                if not isinstance(answer, str):
                    return None, 'answer must be a string'
                return {'decision': 'answer', 'answer': answer}, ''
            if decision == 'deny':
                return {'decision': 'deny', 'answer': ''}, ''
            return None, 'ask decisions are "answer" or "deny"'
        return None, 'unsupported decision request'

    def decide(self, request_id: str, decision, answer=None):
        rid = str(request_id or '')
        choice = str(decision or '').strip().lower()
        with self._lock:
            entry = self._pending.pop(rid, None)
        if entry is None:
            return 404, {'error': 'unknown or expired decision'}
        result, error = self._validate(entry.event, choice, answer)
        if result is None:
            with self._lock:
                self._pending[rid] = entry
            return 400, {'error': error}
        entry.result = result
        entry.done.set()
        return 200, {'status': 'decided', 'request_id': rid,
                     'decision': choice}

    def pending(self, turn_id: str | None = None) -> list[dict]:
        with self._lock:
            entries = list(self._pending.values())
        out: list[dict] = []
        for entry in entries:
            event = entry.event
            if turn_id is not None and str(event.get('turn_id') or '') != str(turn_id):
                continue
            item = {
                'request_id': event.get('request_id'),
                'type': event.get('type'),
                'turn_id': event.get('turn_id', ''),
                'deadline': event.get('deadline', ''),
                'role': event.get('role', ''),
                'session': event.get('session', ''),
            }
            for field in ('name', 'label', 'question', 'context', 'options',
                          'origin'):
                if field in event:
                    item[field] = event[field]
            out.append(item)
        return out

    def close(self) -> None:
        with self._lock:
            entries = list(self._pending.values())
            self._pending.clear()
        for entry in entries:
            entry.result = self._default(entry.event)
            entry.done.set()
