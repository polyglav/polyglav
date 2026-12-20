import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from polyglav.embed import Runtime

SRC = Path(__file__).resolve().parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sessions_api import (list_sessions, session_detail, session_meta,  # noqa: E402
                          session_transcript, session_tree, sub_sessions)
from stream import sse_format, sse_heartbeat  # noqa: E402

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

    def _post_session(self):
        body = self._body()
        if body is None:
            return
        runtime = self.server.runtime
        name = body.get('name')
        role = body.get('role', '')
        if name is not None and not isinstance(name, str):
            self._send(400, {'error': 'invalid "name"'})
            return
        if not isinstance(role, str):
            self._send(400, {'error': 'invalid "role"'})
            return
        if name:
            name = name.strip()
            if not runtime.sessions.valid_session_name(name):
                self._send(400, {'error': f'invalid session name: {name}'})
                return
            if runtime.sessions.read(name) is not None:
                self._send(409, {'error': f'session exists: {name}'})
                return
        session = runtime.sessions.create(session_name=name or None,
                                          role=role)
        runtime.sessions.save(session)
        self._send(201, {'session': session_meta(session)})

    def _post_session_import(self):
        body = self._body()
        if body is None:
            return
        runtime = self.server.runtime
        document = body.get('document')
        if document is None and ('turns' in body or 'info' in body):
            document = body
        if not isinstance(document, dict):
            self._send(400, {'error': 'missing "document"'})
            return
        name = body.get('name')
        if name is not None and not isinstance(name, str):
            self._send(400, {'error': 'invalid "name"'})
            return
        if name:
            name = name.strip()
            if not runtime.sessions.valid_session_name(name):
                self._send(400, {'error': f'invalid session name: {name}'})
                return
        force = bool(body.get('force', False))
        try:
            session = runtime.sessions.import_document(
                document, name=name or '', force=force)
        except ValueError as e:
            message = str(e)
            code = 409 if 'exists' in message.lower() else 400
            self._send(code, {'error': message})
            return
        except (TypeError, KeyError):
            self._send(400, {'error': 'invalid session document'})
            return
        self._send(201, {'session': session_meta(session)})

    def _post_session_prune(self):
        body = self._body()
        if body is None:
            return
        runtime = self.server.runtime
        days = body.get('older_than_days')
        if not isinstance(days, int) or isinstance(days, bool) or days < 0:
            self._send(400, {'error': 'older_than_days must be a non-negative integer'})
            return
        keep = body.get('keep')
        if keep is not None and not isinstance(keep, str):
            self._send(400, {'error': 'invalid "keep"'})
            return
        if keep is None:
            engines = runtime.engines()
            keep = (engines[-1].current_session.session_name
                    if engines and engines[-1].current_session else '')
        try:
            result = runtime.sessions.prune(
                days, dry_run=bool(body.get('dry_run', False)),
                keep=keep or None)
        except ValueError as e:
            self._send(400, {'error': str(e)})
            return
        self._send(200, result)

    def _patch_session(self, name: str):
        body = self._body()
        if body is None:
            return
        new_name = body.get('name')
        if not isinstance(new_name, str) or not new_name.strip():
            self._send(400, {'error': 'missing "name"'})
            return
        runtime = self.server.runtime
        try:
            changed = runtime.rename_session(name, new_name)
        except ValueError as e:
            message = str(e)
            code = 409 if ('exists' in message.lower()
                           or 'running' in message.lower()) else 400
            self._send(code, {'error': message})
            return
        if not changed:
            self._send(404, {'error': 'not found'})
            return
        session = runtime.sessions.read(new_name.strip())
        self._send(200, {
            'status': 'renamed',
            'old': name,
            'session': session_meta(session) if session is not None else None,
        })

    def _delete_session(self, name: str):
        runtime = self.server.runtime
        try:
            deleted = runtime.delete_session(name)
        except ValueError as e:
            self._send(409, {'error': str(e)})
            return
        if not deleted:
            self._send(404, {'error': 'not found'})
            return
        self._send(200, {'deleted': name})

    def _get_sessions(self, segments: list[str], query: dict):
        runtime = self.server.runtime
        if len(segments) == 1:
            self._send(200, list_sessions(runtime, query))
            return
        name = segments[1]
        if len(segments) == 2:
            detail = session_detail(runtime, name)
            if detail is None:
                self._send(404, {'error': 'not found'})
                return
            self._send(200, detail)
            return
        action = segments[2]
        if action == 'transcript':
            data = session_transcript(runtime, name)
            if data is None:
                self._send(404, {'error': 'not found'})
                return
            self._send(200, data)
            return
        if action == 'tree':
            tree = session_tree(runtime, name)
            if tree is None:
                self._send(404, {'error': 'not found'})
                return
            self._send(200, {'session': name, 'tree': tree})
            return
        if action == 'sub-sessions':
            children = sub_sessions(runtime, name)
            if children is None:
                self._send(404, {'error': 'not found'})
                return
            self._send(200, {'session': name, 'sub_sessions': children})
            return
        if action == 'export':
            session = runtime.sessions.read(name)
            if session is None:
                self._send(404, {'error': 'not found'})
                return
            fmt = str(query.get('format', 'json') or 'json').lower()
            service = (runtime.plugin_manager.service('session_export')
                       if runtime.plugin_manager is not None else None)
            if fmt == 'json':
                if service is not None:
                    payload = service.export_document(session)
                else:
                    payload = session.to_dict()
                self._send(200, payload)
                return
            if fmt == 'md':
                if service is None:
                    self._send(500, {'error': 'session export service unavailable'})
                    return
                body = service.render_session(session).encode('utf-8')
                self._send_raw(200, {
                    'Content-Type': 'text/markdown; charset=utf-8',
                }, body)
                return
            self._send(400, {'error': 'format must be json or md'})
            return
        self._send(404, {'error': 'not found'})

    def _get_runs(self, segments: list[str]):
        runtime = self.server.runtime
        if len(segments) == 1:
            runs = [run.to_dict() for run in runtime.runs.runs()]
            self._send(200, {'runs': runs, 'count': len(runs)})
            return
        try:
            run_id = int(segments[1])
        except (TypeError, ValueError):
            self._send(404, {'error': 'not found'})
            return
        run = runtime.runs.get(run_id)
        if run is None:
            self._send(404, {'error': 'not found'})
            return
        self._send(200, {
            'run': run.to_dict(),
            'children': [child.to_dict()
                         for child in runtime.runs.children(run_id)],
            'rollup': runtime.runs.rollup(run_id),
        })

    def _get_tools(self, query: dict):
        runtime = self.server.runtime
        session = query.get('session') or None
        if session is not None and not isinstance(session, str):
            self._send(400, {'error': 'invalid "session"'})
            return
        try:
            tools = runtime.list_tools(session=session)
        except Exception as e:
            self._send(500, {'error': str(e)})
            return
        self._send(200, {'tools': tools, 'count': len(tools)})

    def _post_tool_execute(self, name: str):
        body = self._body()
        if body is None:
            return
        runtime = self.server.runtime
        arguments = body.get('arguments', {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            self._send(400, {'error': 'arguments must be an object'})
            return
        session = body.get('session')
        if session is not None and not isinstance(session, str):
            self._send(400, {'error': 'invalid "session"'})
            return
        try:
            result = runtime.execute_tool(name, arguments, session=session or None)
        except ValueError as e:
            self._send(400, {'error': str(e)})
            return
        if isinstance(result, dict) and result.get('error'):
            message = str(result['error'])
            code = 404 if message.lower().startswith('unknown tool') else 400
            self._send(code, {'error': message})
            return
        if isinstance(result, dict) and result.get('turn_id'):
            payload = dict(result)
            payload.setdefault('status', 'running')
            self._send(202, payload)
            return
        self._send(200, result)

    def _get_providers(self):
        runtime = self.server.runtime
        self._send(200, {
            'providers': runtime.provider_entries(),
            'current': runtime.current_target(),
            'available': sorted(runtime._merged_provider_classes().keys()),
        })

    def _post_provider(self):
        body = self._body()
        if body is None:
            return
        provider = body.get('provider', '')
        base_url = body.get('base_url', '')
        model = body.get('model', '')
        api_key = body.get('api_key')
        if not isinstance(provider, str):
            self._send(400, {'error': 'invalid "provider"'})
            return
        if not isinstance(base_url, str):
            self._send(400, {'error': 'invalid "base_url"'})
            return
        if not isinstance(model, str):
            self._send(400, {'error': 'invalid "model"'})
            return
        if api_key is not None and not isinstance(api_key, str):
            self._send(400, {'error': 'invalid "api_key"'})
            return
        runtime = self.server.runtime
        try:
            result = runtime.connect_provider(
                provider, base_url=base_url, api_key=api_key, model=model)
        except ValueError as e:
            self._send(400, {'error': str(e)})
            return
        self._send(200, result)

    def _delete_provider(self, name: str):
        runtime = self.server.runtime
        if not runtime.remove_provider(name):
            self._send(404, {'error': 'not found'})
            return
        self._send(200, {'deleted': name})

    def _post_provider_check(self, name: str):
        body = self._body()
        if body is None:
            return
        base_url = body.get('base_url', '')
        model = body.get('model')
        api_key = body.get('api_key')
        if not isinstance(base_url, str):
            self._send(400, {'error': 'invalid "base_url"'})
            return
        if model is not None and not isinstance(model, str):
            self._send(400, {'error': 'invalid "model"'})
            return
        if api_key is not None and not isinstance(api_key, str):
            self._send(400, {'error': 'invalid "api_key"'})
            return
        runtime = self.server.runtime
        result = runtime.check_provider(
            name, base_url=base_url, api_key=api_key, model=model)
        self._send(200, result)

    def _get_provider_models(self, name: str, query: dict):
        refresh = str(query.get('refresh', '') or '').lower() in (
            '1', 'true', 'yes', 'on')
        runtime = self.server.runtime
        try:
            result = runtime.provider_models(name, refresh=refresh)
        except ValueError as e:
            self._send(400, {'error': str(e)})
            return
        self._send(200, result)

    def _post_model_select(self):
        body = self._body()
        if body is None:
            return
        provider = body.get('provider')
        model = body.get('model')
        if not isinstance(provider, str) or not isinstance(model, str):
            self._send(400, {'error': 'provider and model are required'})
            return
        runtime = self.server.runtime
        try:
            target = runtime.select_model(provider, model)
        except ValueError as e:
            self._send(400, {'error': str(e)})
            return
        payload = {'status': 'selected'}
        payload.update(target)
        self._send(200, payload)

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
        if segments == ['sessions']:
            self._post_session()
            return
        if segments == ['sessions', 'import']:
            self._post_session_import()
            return
        if segments == ['sessions', 'prune']:
            self._post_session_prune()
            return
        if segments == ['providers']:
            self._post_provider()
            return
        if segments == ['models', 'select']:
            self._post_model_select()
            return
        if (len(segments) == 3 and segments[0] == 'providers'
                and segments[2] == 'check'):
            self._post_provider_check(segments[1])
            return
        if (len(segments) == 3 and segments[0] == 'tools'
                and segments[2] == 'execute'):
            self._post_tool_execute(segments[1])
            return
        self._send(404, {'error': 'not found'})

    def do_DELETE(self):
        path, _query = self._parts()
        if path not in OPEN_PATHS and not self._require_auth():
            return
        segments = [part for part in path.split('/') if part]
        if len(segments) == 2 and segments[0] == 'sessions':
            self._delete_session(segments[1])
            return
        if len(segments) == 2 and segments[0] == 'providers':
            self._delete_provider(segments[1])
            return
        self._send(404, {'error': 'not found'})

    def do_PATCH(self):
        path, _query = self._parts()
        if path not in OPEN_PATHS and not self._require_auth():
            return
        segments = [part for part in path.split('/') if part]
        if len(segments) == 2 and segments[0] == 'sessions':
            self._patch_session(segments[1])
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
        else:
            segments = [part for part in path.split('/') if part]
            if segments and segments[0] == 'sessions':
                self._get_sessions(segments, query)
            elif segments and segments[0] == 'runs':
                self._get_runs(segments)
            elif segments == ['tools']:
                self._get_tools(query)
            elif segments == ['providers']:
                self._get_providers()
            elif (len(segments) == 3 and segments[0] == 'providers'
                  and segments[2] == 'models'):
                self._get_provider_models(segments[1], query)
            elif len(segments) == 2 and segments[0] == 'turns':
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
