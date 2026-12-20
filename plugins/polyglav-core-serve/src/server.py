import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from polyglav.embed import Runtime

from stream import sse_format, sse_heartbeat

LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1', '::ffff:127.0.0.1'}
OPEN_PATHS = {'/health', '/version'}


class HeadlessServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, engine=None, mcp_service=None,
                 token: str = '', runtime: Runtime | None = None, broker=None):
        super().__init__(address, handler)
        if runtime is None and engine is not None:
            runtime = Runtime(engine=engine)
        self.runtime = runtime
        self.engine = engine
        self.mcp_service = mcp_service
        self.token = str(token or '')
        self.broker = broker
        if self.broker is not None and self.runtime is not None:
            self.runtime.set_decision_handler(
                self.broker.handle, timeout=self.broker.timeout)


def _resolve_token(args, config) -> str:
    import os
    return str(getattr(args, 'token', '') or os.environ.get('POLYGLAV_TOKEN', '')
               or config.get('serve.token') or '').strip()


def _allow_unauthenticated(args, config) -> bool:
    if getattr(args, 'allow_unauthenticated', False):
        return True
    return bool(config.get('serve.allow_unauthenticated'))


class ChatHandler(BaseHTTPRequestHandler):

    def _authorized(self) -> bool:
        token = getattr(self.server, 'token', '')
        if not token:
            return True
        header = self.headers.get('Authorization', '') or ''
        scheme, _, value = header.partition(' ')
        if scheme.lower() != 'bearer':
            return False
        return hmac.compare_digest(value.strip(), token)

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self._send(401, {'error': 'unauthorized'})
        return False

    def _parts(self) -> tuple[str, dict]:
        split = urlsplit(self.path)
        path = unquote(split.path)
        query = {key: values[-1] for key, values in
                 parse_qs(split.query).items() if values}
        return path, query

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get('Content-Length', 0))
            raw = self.rfile.read(length) if length else b'{}'
            body = json.loads(raw.decode('utf-8') or '{}')
        except (ValueError, json.JSONDecodeError):
            self._send(400, {'error': 'invalid JSON body'})
            return None
        if not isinstance(body, dict):
            self._send(400, {'error': 'invalid JSON body'})
            return None
        return body

    def _send(self, code, payload: dict):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_raw(self, code, headers: dict, body: bytes):
        self.send_response(code)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _mcp_request(self):
        server = self.server
        service = server.mcp_service
        if service is None:
            self._send(404, {'error': 'not found'})
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
            raw = self.rfile.read(length) if length else b''
        except (ValueError, OSError):
            self._send(400, {'error': 'invalid request'})
            return
        engine = server.runtime.default_engine()
        code, headers, body = service.handle_http(engine, raw)
        self._send_raw(code, headers, body)

    def _prompt_from(self, body: dict) -> tuple[str, str | None] | None:
        prompt = body.get('prompt', '')
        if not isinstance(prompt, str) or not prompt.strip():
            self._send(400, {'error': 'missing "prompt"'})
            return None
        session = body.get('session')
        if session is not None and not isinstance(session, str):
            self._send(400, {'error': 'invalid "session"'})
            return None
        return prompt, session or None

    def _post_chat(self):
        body = self._body()
        if body is None:
            return
        parsed = self._prompt_from(body)
        if parsed is None:
            return
        prompt, session = parsed
        runtime = self.server.runtime
        try:
            handle = runtime.chat(prompt, session=session, origin='api')
            result = handle.wait()
        except Exception as e:
            self._send(500, {'error': str(e)})
            return
        self._send(200, result.to_dict())

    def _post_turn(self):
        body = self._body()
        if body is None:
            return
        parsed = self._prompt_from(body)
        if parsed is None:
            return
        prompt, session = parsed
        origin = body.get('origin')
        origin = str(origin) if isinstance(origin, str) and origin else 'api'
        handle = self.server.runtime.chat(
            prompt, session=session, origin=origin)
        self._send(202, {'turn_id': handle.turn_id, 'status': 'running'})

    def _post_turn_cancel(self, turn_id: str):
        runtime = self.server.runtime
        handle = runtime.handle(turn_id)
        if handle is None or handle.closed:
            self._send(404, {'error': 'not found'})
            return
        if runtime.cancel(turn_id):
            self._send(200, {'status': 'cancelling', 'turn_id': turn_id})
            return
        self._send(409, {'error': 'turn not running'})

    def _post_decision(self, request_id: str):
        server = self.server
        if server.broker is None:
            self._send(404, {'error': 'not found'})
            return
        body = self._body()
        if body is None:
            return
        decision = body.get('decision')
        if not isinstance(decision, str) or not decision.strip():
            self._send(400, {'error': 'missing "decision"'})
            return
        answer = body.get('answer')
        code, payload = server.broker.decide(request_id, decision, answer)
        self._send(code, payload)

    def _get_turn_pending(self, turn_id: str):
        runtime = self.server.runtime
        if runtime.handle(turn_id) is None:
            self._send(404, {'error': 'not found'})
            return
        broker = self.server.broker
        pending = broker.pending(turn_id) if broker is not None else []
        self._send(200, {'turn_id': turn_id, 'pending': pending})

    def _post_cancel(self):
        runtime = self.server.runtime
        cancelled = 0
        for engine in runtime.engines():
            try:
                if engine.paused_turn() is not None:
                    if engine.cancel_turn():
                        cancelled += 1
            except Exception:
                pass
        if not cancelled:
            for handle in runtime.handles():
                if handle.closed:
                    continue
                if runtime.cancel(handle.turn_id):
                    cancelled += 1
        if cancelled:
            self._send(200, {'status': 'cancelled', 'turns': cancelled})
        else:
            self._send(200, {'status': 'idle'})

    def _get_turn(self, turn_id: str):
        handle = self.server.runtime.handle(turn_id)
        if handle is None:
            self._send(404, {'error': 'not found'})
            return
        payload: dict = {'turn_id': handle.turn_id, 'closed': handle.closed}
        if handle.closed:
            if handle.error is not None:
                payload['status'] = 'error'
                payload['error'] = str(handle.error)
            elif handle.result is not None:
                payload['status'] = handle.result.status
                payload['result'] = handle.result.to_dict()
        self._send(200, payload)

    def _get_turn_events(self, turn_id: str, query: dict):
        runtime = self.server.runtime
        handle = runtime.handle(turn_id)
        if handle is None:
            self._send(404, {'error': 'not found'})
            return
        after = 0
        raw_after = self.headers.get('Last-Event-ID') or query.get('after')
        if raw_after not in (None, ''):
            try:
                after = max(0, int(raw_after))
            except (TypeError, ValueError):
                after = 0
        try:
            heartbeat = max(0.05, float(
                runtime.config.get('serve.stream_heartbeat', 15) or 15))
        except (TypeError, ValueError):
            heartbeat = 15.0
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Accel-Buffering', 'no')
        self.end_headers()
        try:
            self.wfile.flush()
            while True:
                events, closed = handle.wait_events(after, timeout=heartbeat)
                if events:
                    for event in events:
                        self.wfile.write(sse_format(event))
                        try:
                            seq = int(event.get('seq') or 0)
                        except (TypeError, ValueError):
                            seq = 0
                        if seq > after:
                            after = seq
                    self.wfile.flush()
                elif not closed:
                    self.wfile.write(sse_heartbeat())
                    self.wfile.flush()
                if closed:
                    events, _ = handle.wait_events(after, timeout=0)
                    for event in events:
                        self.wfile.write(sse_format(event))
                    self.wfile.flush()
                    break
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def do_POST(self):
        path, _query = self._parts()
        if path not in OPEN_PATHS and not self._require_auth():
            return
        if path == '/chat':
            self._post_chat()
            return
        if path == '/turns':
            self._post_turn()
            return
        if path == '/cancel':
            self._post_cancel()
            return
        if path == '/mcp':
            self._mcp_request()
            return
        segments = [part for part in path.split('/') if part]
        if (len(segments) == 3 and segments[0] == 'turns'
                and segments[2] == 'cancel'):
            self._post_turn_cancel(segments[1])
            return
        if len(segments) == 2 and segments[0] == 'decisions':
            self._post_decision(segments[1])
            return
        self._send(404, {'error': 'not found'})

    def do_GET(self):
        path, query = self._parts()
        if path not in OPEN_PATHS and not self._require_auth():
            return
        server = self.server
        if path == '/health':
            self._send(200, {'status': 'ok'})
        elif path == '/version':
            from polyglav import get_version
            self._send(200, {'version': get_version()})
        elif path == '/sessions':
            names = server.runtime.sessions.list()
            self._send(200, {'sessions': names})
        else:
            segments = [part for part in path.split('/') if part]
            if (len(segments) == 2 and segments[0] == 'turns'):
                self._get_turn(segments[1])
            elif (len(segments) == 3 and segments[0] == 'turns'
                  and segments[2] == 'events'):
                self._get_turn_events(segments[1], query)
            elif (len(segments) == 3 and segments[0] == 'turns'
                  and segments[2] == 'pending'):
                self._get_turn_pending(segments[1])
            else:
                self._send(404, {'error': 'not found'})

    def log_message(self, fmt, *args):
        sys.stderr.write(f'[polyglav] {fmt % args}\n')
