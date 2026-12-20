import argparse
import sys
from pathlib import Path

from polyglav.config import Config, verbosity_level
from polyglav.embed import Runtime
from polyglav.ui import HeadlessUI
from polyglav.workspace import Workspace

SRC = Path(__file__).resolve().parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from api_broker import DecisionBroker  # noqa: E402
from api_server import (ChatHandler, HeadlessServer, _allow_unauthenticated,  # noqa: E402
                        _resolve_token)


def _make_ui(config):
    return HeadlessUI(
        auto='deny', verbose=False, stream=False,
        thinking_level=verbosity_level(config, 'thinking'),
        stats_level=verbosity_level(config, 'stats'))


def _workspace_specs(args, config) -> dict[str, Workspace]:
    specs: dict[str, Workspace] = {}
    raw = config.get('serve.workspaces') or {}
    if isinstance(raw, dict):
        for ws_id, spec in raw.items():
            try:
                specs[str(ws_id)] = Workspace.from_spec(str(ws_id), spec)
            except ValueError as e:
                print(f'[polyglav] {e}', file=sys.stderr)
    for item in (getattr(args, 'workspace', None) or []):
        text = str(item)
        if '=' in text:
            ws_id, _, path = text.partition('=')
        else:
            ws_id, path = text, text
        ws_id = ws_id.strip() or 'default'
        path = path.strip()
        if not path:
            continue
        previous = specs.get(ws_id)
        specs[ws_id] = Workspace(
            id=ws_id,
            root=Path(path),
            global_dir=previous.global_dir if previous else None,
            plugin_roots=previous.plugin_roots if previous else [],
            token=previous.token if previous else '',
        )
    return specs


def _run(args):
    config = Config(path=getattr(args, 'path', None))
    if getattr(args, 'mode', None):
        config.apply('mode', args.mode)
    token = _resolve_token(args, config)
    host = str(args.host or '')
    if host not in ('127.0.0.1', 'localhost', '::1', '::ffff:127.0.0.1') \
            and not token and not _allow_unauthenticated(args, config):
        print(f'polyglav serve refuses to bind {host} without a token. '
              f'Set --token, POLYGLAV_TOKEN, or serve.token, or pass '
              f'--allow-unauthenticated for a loopback-published container.',
              file=sys.stderr)
        return 2
    specs = _workspace_specs(args, config)
    runtimes: dict[str, Runtime] = {}
    workspace_tokens: dict[str, str] = {}
    if specs:
        for ws_id, workspace in specs.items():
            ws_config = workspace.config()
            if getattr(args, 'mode', None):
                ws_config.apply('mode', args.mode)
            runtimes[ws_id] = Runtime.open(
                config=ws_config, ui=_make_ui(ws_config), workspace=workspace)
            if workspace.token:
                workspace_tokens[ws_id] = workspace.token
        default_id = next(iter(runtimes))
        default_runtime = runtimes[default_id]
    else:
        default_runtime = Runtime.open(config=config, ui=_make_ui(config))
        default_id = ''
        runtimes = {default_id: default_runtime}
    plugin_manager = default_runtime.plugin_manager
    mcp_service = (plugin_manager.service('mcp_server')
                   if plugin_manager is not None else None)
    try:
        decision_timeout = float(
            config.get('serve.decision_timeout', 120) or 0)
    except (TypeError, ValueError):
        decision_timeout = 120.0
    broker = DecisionBroker(default_runtime, timeout=decision_timeout)
    default_runtime.set_decision_handler(broker.handle, timeout=decision_timeout)
    server = HeadlessServer(
        (args.host, args.port), ChatHandler,
        runtime=default_runtime, mcp_service=mcp_service, token=token,
        broker=broker, workspaces=runtimes,
        workspace_tokens=workspace_tokens, default_workspace=default_id)
    auth = 'token' if token else 'no auth'
    workspace_note = (f', {len(runtimes)} workspaces' if specs else '')
    print(f'polyglav serve ({config.get("mode")} mode, {auth}'
          f'{workspace_note}) - http://{args.host}:{args.port} '
          f'(POST /chat, POST /turns, GET /turns/<id>, '
          f'GET /turns/<id>/events, POST /turns/<id>/cancel, '
          f'POST /decisions/<id>, GET /sessions, GET /tools, GET /providers, '
          f'GET /roles, GET /teams, GET /plugins, GET /workspace, GET /config, '
          f'GET /health, GET /version'
          f'{", POST /mcp" if mcp_service else ""})', file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()
        server.server_close()
        for runtime in runtimes.values():
            runtime.close()
    return 0


def register_cli(cli):
    p = cli.add_parser('serve', help='HTTP JSON API server (stdlib http.server)')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8787)
    p.add_argument('--token', default=argparse.SUPPRESS,
                   help='Bearer token required on every route except /health '
                        'and /version (or POLYGLAV_TOKEN, serve.token)')
    p.add_argument('--allow-unauthenticated', action='store_true',
                   default=argparse.SUPPRESS,
                   help='Allow a non-loopback bind without a token. Use only '
                        'for a container published on loopback')
    p.add_argument('--path', default=argparse.SUPPRESS,
                   help='Project path (default: current directory)')
    p.add_argument('--mode', help='Agent mode override (read or write, default read)')
    p.add_argument('--workspace', action='append', default=argparse.SUPPRESS,
                   metavar='ID=PATH',
                   help='Serve a named workspace at PATH (repeatable); '
                        'requests select it with X-Polyglav-Workspace')
    p.set_defaults(func=_run)
