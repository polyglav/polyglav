import argparse
import sys
from pathlib import Path

from polyglav.config import Config, verbosity_level
from polyglav.embed import Runtime
from polyglav.ui import HeadlessUI

SRC = Path(__file__).resolve().parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from broker import DecisionBroker  # noqa: E402
from server import (ChatHandler, HeadlessServer, _allow_unauthenticated,  # noqa: E402
                    _resolve_token)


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
    ui = HeadlessUI(auto='deny', verbose=False, stream=False,
                    thinking_level=verbosity_level(config, 'thinking'),
                    stats_level=verbosity_level(config, 'stats'))
    runtime = Runtime.open(config=config, ui=ui)
    plugin_manager = runtime.plugin_manager
    mcp_service = (plugin_manager.service('mcp_server')
                   if plugin_manager is not None else None)
    try:
        decision_timeout = float(
            config.get('serve.decision_timeout', 120) or 0)
    except (TypeError, ValueError):
        decision_timeout = 120.0
    broker = DecisionBroker(runtime, timeout=decision_timeout)
    runtime.set_decision_handler(broker.handle, timeout=decision_timeout)
    server = HeadlessServer((args.host, args.port), ChatHandler,
                            runtime=runtime, mcp_service=mcp_service,
                            token=token, broker=broker)
    auth = 'token' if token else 'no auth'
    print(f'polyglav serve ({config.get("mode")} mode, {auth}) - '
          f'http://{args.host}:{args.port} '
          f'(POST /chat, POST /turns, GET /turns/<id>, '
          f'GET /turns/<id>/events, POST /turns/<id>/cancel, '
          f'POST /decisions/<id>, POST /cancel, '
          f'GET /sessions, GET /health, GET /version'
          f'{", POST /mcp" if mcp_service else ""})', file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()
        server.server_close()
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
    p.set_defaults(func=_run)
