import json
import re
import sys
from pathlib import Path

from polyglav.modes import mode_name
from polyglav.ui import (DIM, GREEN, MAGENTA, RESET, YELLOW,
                        colors_enabled, display_width, terminal_columns)

BOLD = '\033[1m'

DEFAULT_PERSONA = ("You are the assistant for this project and the "
                   "user's single point of contact.")
OPERATING = ('Delegate work bigger than one step: create the roles, teams, and '
             'skills you need with the catalog tool, call the next role or team, '
             'and report back. Before composing a team, confirm the design with the '
             'user: the deliverable, whether the manager is a sequential stage '
             'or a hierarchical orchestrator that calls roles, and the per-role '
             'permissions. Keep answers short.')

SYSTEM_PROMPT_TEXT = ('Who the assistant is and what this project is for, '
                      'sent with every turn and combined with the active mode.')
VERBOSITY_TEXT = ('Quiet keeps stage lines and step counts, normal adds '
                  'sub-run task and result, verbose streams sub-run work.')
VERBOSITY_VALUES = ('quiet', 'normal', 'verbose')
OUTPUT_LOG_VALUES = ('off', 'plain', 'ansi')


def _paint(text: str, color: str) -> str:
    if not colors_enabled() or not color:
        return text
    return f'{color}{text}{RESET}'


def _print_dim(text: str = '') -> None:
    print(_paint(text, DIM), flush=True)


def _print_bold(text: str = '') -> None:
    print(_paint(text, BOLD), flush=True)


def _circle(filled: bool) -> str:
    mark = '●' if filled else '○'
    color = GREEN if filled else YELLOW
    return _paint(mark, color)


def compose_prompt(purpose: str, persona: str) -> str:
    purpose = (purpose or '').strip()
    persona = (persona or '').strip()
    parts = [persona or DEFAULT_PERSONA]
    if purpose:
        parts.append(f'Project purpose: {purpose}')
    parts.append(OPERATING)
    return '\n\n'.join(parts)


def should_run(chat) -> bool:
    config = getattr(chat, 'config', None)
    if config is None:
        return False
    try:
        if config.local_path.exists():
            return False
    except OSError:
        return False
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _visible_prompt(text: str) -> str:
    raw = str(text or '').strip()
    if raw.endswith(OPERATING):
        body = raw[:-len(OPERATING)].rstrip()
        if body.endswith('\n\n'):
            body = body[:-2]
        return body.strip()
    return raw


def _raw_value(config, attr: str, key: str):
    raw = getattr(config, attr, None) or {}
    if key in raw:
        return raw.get(key)
    return None


def _system_prompt_baseline(config) -> str:
    global_value = _raw_value(config, '_global_raw', 'system_prompt')
    if global_value is not None and str(global_value).strip():
        return str(global_value)
    return ''


def _verbosity_baseline(config) -> str:
    global_value = _raw_value(config, '_global_raw', 'verbosity')
    text = str(global_value or '').strip().lower()
    return text if text in VERBOSITY_VALUES else 'normal'


def _output_log_baseline(config) -> str:
    global_value = _raw_value(config, '_global_raw', 'output_log')
    text = str(global_value or '').strip().lower()
    return text if text in OUTPUT_LOG_VALUES else 'off'


def _resolve_system_prompt(config) -> tuple[str, str, bool]:
    local = _raw_value(config, '_local_raw', 'system_prompt')
    global_value = _raw_value(config, '_global_raw', 'system_prompt')
    if local is not None and str(local).strip():
        full = str(local)
    elif global_value is not None and str(global_value).strip():
        full = str(global_value)
    else:
        effective = str(config.get('system_prompt') or '')
        full = effective if effective.strip() else compose_prompt('', '')
    visible = _visible_prompt(full) or DEFAULT_PERSONA
    had_operating = full.strip().endswith(OPERATING)
    return full, visible, had_operating


def _resolve_verbosity(config) -> tuple[str, str]:
    local = _raw_value(config, '_local_raw', 'verbosity')
    global_value = _raw_value(config, '_global_raw', 'verbosity')
    current = 'normal'
    for val in (local, global_value, config.get('verbosity')):
        text = str(val or '').strip().lower()
        if text in VERBOSITY_VALUES:
            current = text
            break
    return current, _verbosity_baseline(config)


def _resolve_output_log(config) -> tuple[str, str]:
    local = _raw_value(config, '_local_raw', 'output_log')
    global_value = _raw_value(config, '_global_raw', 'output_log')
    current = None
    for val in (local, global_value):
        if val is None:
            continue
        text = str(val).strip().lower()
        if text in OUTPUT_LOG_VALUES:
            current = text
            break
    if current is None:
        current = 'ansi'
    return current, _output_log_baseline(config)


def _save_or_unset(config, key: str, value: str, baseline: str) -> None:
    local_raw = getattr(config, '_local_raw', None) or {}
    has_local = key in local_raw
    if str(value).strip() == str(baseline).strip():
        if has_local:
            config.unset(key, scope='local')
    else:
        config.set(key, value, scope='local')


def _drop_invalid_local(config, key: str, values: tuple, label: str) -> None:
    raw = _raw_value(config, '_local_raw', key)
    if raw is None:
        return
    text = str(raw).strip().lower()
    if text in values:
        return
    print(_paint(f'Unknown {label} "{raw}", keeping default.', YELLOW))
    config.unset(key, scope='local')


def _prefilled_input(prompt: str, default: str) -> str:
    fallback_prompt = prompt or default
    try:
        import readline
    except ImportError:
        return input(fallback_prompt)
    if not hasattr(readline, 'insert_text'):
        return input(fallback_prompt)
    inserted = {'done': False}

    def insert_once():
        if inserted['done']:
            return
        inserted['done'] = True
        try:
            readline.insert_text(default)
        except Exception:
            pass

    if hasattr(readline, 'set_startup_hook'):
        def startup_hook():
            insert_once()

        try:
            readline.set_startup_hook(startup_hook)
        except Exception:
            pass
        else:
            try:
                return input(prompt)
            finally:
                try:
                    readline.set_startup_hook(None)
                except Exception:
                    pass
    if hasattr(readline, 'set_pre_input_hook'):
        def pre_input_hook():
            insert_once()
            try:
                readline.redisplay()
            except Exception:
                pass

        try:
            readline.set_pre_input_hook(pre_input_hook)
        except Exception:
            return input(fallback_prompt)
        try:
            return input(prompt)
        finally:
            try:
                readline.set_pre_input_hook(None)
            except Exception:
                pass
    return input(fallback_prompt)


def _prompt_command(ask, command: str) -> str:
    try:
        if ask is not None:
            answer = ask(command)
            if answer is None:
                return command
            return str(answer).strip()
        if sys.stdin.isatty():
            try:
                answer = _prefilled_input('', command)
            except (EOFError, KeyboardInterrupt):
                raise
            except Exception:
                answer = input(command)
        else:
            answer = input(command)
    except (EOFError, KeyboardInterrupt):
        print()
        return command
    return str(answer).strip() if answer is not None else ''


def _echo_command(chat, line: str, replace: bool = True) -> None:
    line = str(line or '').strip()
    if not line:
        return
    text = _paint(line, MAGENTA)
    if replace and sys.stdout.isatty():
        columns = terminal_columns()
        if columns <= 1:
            columns = 80
        rows = max(1, (display_width(line) + columns - 1) // columns)
        sys.stdout.write('\033[A\r\033[K' * rows)
        sys.stdout.write(text + '\n')
        sys.stdout.flush()
        return
    print(text)


def _dispatch(chat, line: str) -> None:
    registry = getattr(chat, 'registry', None)
    dispatch = getattr(registry, 'dispatch', None)
    if not callable(dispatch):
        return
    try:
        dispatch(line)
    except Exception as e:
        print(_paint(f'Error: {e}', YELLOW))


def _command_value(value: str) -> str:
    text = str(value)
    if '\n' in text or '\r' in text:
        return json.dumps(text)
    try:
        json.loads(text.strip())
    except Exception:
        return text
    return json.dumps(text)


def _ordered_provider_entries(chat) -> list:
    entries = list(chat.providers.all())
    provider_registry = getattr(chat, 'providers', None)
    api_key_for = getattr(provider_registry, 'api_key_for', None)

    def has_key(entry) -> bool:
        name = str(getattr(entry, 'provider', '') or '')
        if callable(api_key_for):
            try:
                return bool(api_key_for(name))
            except Exception:
                pass
        return bool(getattr(entry, 'api_key', ''))

    def name(entry) -> str:
        return str(getattr(entry, 'provider', '') or '')

    ordered = sorted(entries, key=name)
    ordered.sort(key=lambda e: str(getattr(e, 'last_used', '') or ''),
                 reverse=True)
    return ([e for e in ordered if has_key(e)]
            + [e for e in ordered if not has_key(e)])


def _provider_and_model(chat) -> tuple[str, str]:
    config = chat.config
    model_set = config.origin('model') != 'default'
    base_set = config.origin('base_url') != 'default'
    model = str(config.get('model') or '').strip() if model_set else ''
    entries = _ordered_provider_entries(chat)
    if model_set or base_set:
        try:
            provider, _, _ = chat.model_target()
        except Exception:
            provider = ''
        return str(provider or ''), model
    if entries:
        return str(entries[0].provider or ''), ''
    return '', ''


def _known_models(chat, provider: str) -> list[str]:
    models: list[str] = []
    model_registry = getattr(chat, 'models', None)
    all_models = getattr(model_registry, 'all', None)
    if callable(all_models):
        try:
            for entry in all_models():
                if str(getattr(entry, 'provider', '') or '') != provider:
                    continue
                model = str(getattr(entry, 'model', '') or '')
                if model and model not in models:
                    models.append(model)
        except Exception:
            pass
    cache = getattr(chat, '_model_cache', None)
    if isinstance(cache, dict):
        for model in list(cache.get(provider) or []):
            text = str(model)
            if text and text not in models:
                models.append(text)
    return models


def _provider_connection(chat, provider: str) -> tuple[str | None, str | None]:
    base_url = ''
    api_key = ''
    registry = getattr(chat, 'providers', None)
    base_url_for = getattr(registry, 'base_url_for', None)
    api_key_for = getattr(registry, 'api_key_for', None)
    if callable(base_url_for):
        try:
            base_url = str(base_url_for(provider) or '')
        except Exception:
            base_url = ''
    if callable(api_key_for):
        try:
            api_key = str(api_key_for(provider) or '')
        except Exception:
            api_key = ''
    if not base_url:
        try:
            target_provider, target_url, _ = chat.model_target()
            if str(target_provider or '') == provider:
                base_url = str(target_url or '')
        except Exception:
            base_url = ''
    if not base_url:
        try:
            merged = chat._merged_providers()
            factory = merged.get(provider)
            base_url = str(getattr(factory, 'DEFAULT_BASE_URL', '') or '')
        except Exception:
            base_url = ''
    return (base_url or None), (api_key or None)


def _cache_provider_models(chat, provider: str) -> list[str]:
    if not provider:
        return []
    cache = getattr(chat, '_model_cache', None)
    cached = cache.get(provider) if isinstance(cache, dict) else None
    if not cached:
        lister = getattr(chat, 'list_models', None)
        if callable(lister):
            base_url, api_key = _provider_connection(chat, provider)
            try:
                try:
                    result = lister(provider, base_url=base_url,
                                    api_key=api_key)
                except TypeError:
                    result = lister(provider)
                models = None
                if isinstance(result, tuple):
                    if len(result) >= 2:
                        if not result[1]:
                            models = result[0]
                    elif result:
                        models = result[0]
                else:
                    models = result
                if models:
                    models = [str(m) for m in models if str(m)]
                    if not isinstance(cache, dict):
                        cache = {}
                        try:
                            setattr(chat, '_model_cache', cache)
                        except Exception:
                            cache = None
                    if isinstance(cache, dict):
                        cache[provider] = list(models)
                    return models
            except Exception:
                pass
    return _known_models(chat, provider)


def _normalize_model_command(line: str) -> str:
    text = str(line or '').strip()
    if not text.startswith('/'):
        return text
    text = '/' + text.lstrip('/')
    return re.sub(r'/{2,}', '/', text)


def _model_command_arg(line: str):
    text = _normalize_model_command(line)
    if not text.startswith('/model'):
        return None
    rest = text[len('/model'):]
    if rest and not rest[0].isspace():
        return None
    return rest.strip()


def _model_hint(models: list[str], provider: str) -> str:
    if models:
        shown = ', '.join(models[:10])
        if len(models) > 10:
            shown += ', ...'
        prefix = f' for {provider}' if provider else ''
        return (f'Available models{prefix}: {shown}. '
                'Tab completes; clear the line to skip.')
    target = f' for {provider}' if provider else ''
    return (f'Choose a model{target} with Tab completion; '
            'clear the line to skip.')


def _fetch_provider_models(chat, provider: str) -> list[str]:
    if not provider:
        return []
    label = f'Fetching models for {provider}'
    ui = getattr(chat, '_ui', None)
    start = getattr(ui, '_start_spinner', None)
    stop = getattr(ui, '_stop_spinner', None)
    frames = getattr(ui, '_step_frames', None)
    started = False
    saved_label = None
    if callable(start) and callable(stop):
        try:
            if frames:
                saved_label = frames[-1].label
                frames[-1].label = label
            start(label)
            started = True
        except Exception:
            started = False
    if started:
        try:
            return _cache_provider_models(chat, provider)
        finally:
            try:
                stop()
            except Exception:
                pass
            if frames and saved_label is not None:
                frames[-1].label = saved_label
    print(_paint(f'{label} ...', DIM), flush=True)
    return _cache_provider_models(chat, provider)


def _output_log_path(chat) -> Path:
    config = chat.config
    worktree = config.local_path.parent.parent
    base = Path(str(config.get('output_log_dir', '.polyglav/output')
                     or '.polyglav/output'))
    if not base.is_absolute():
        base = worktree / base
    session = getattr(chat, 'current_session', None)
    name = str(getattr(session, 'session_name', '') or '') or 'output'
    return base / f'{name}.txt'


def _clear_and_banner(chat) -> None:
    config = chat.config
    if config.get('clear_screen', True):
        if sys.stdout.isatty():
            sys.stdout.write('\033[3J\033[2J\033[H')
            sys.stdout.flush()
        banner = getattr(chat, 'print_banner', None)
        if callable(banner):
            banner()
    print(flush=True)


def _connection_section(chat, ask, mode: str) -> None:
    print('Connection:')
    provider, model = _provider_and_model(chat)
    if provider:
        hint = _paint('/connect to change', DIM)
        print(f'{_circle(True)} Provider ({provider})  {hint}')
    else:
        hint = _paint('/connect to add new', DIM)
        print(f'{_circle(False)} Provider (none)  {hint}')
        raw = _prompt_command(ask, '/connect ')
        source = raw.strip()
        if source:
            line = source if source.startswith('/') else f'/connect {source}'
            _echo_command(chat, line, replace=(source == line))
            _dispatch(chat, line)
            print()
        provider, model = _provider_and_model(chat)
    if model:
        hint = _paint('/model to show or select', DIM)
        print(f'{_circle(True)} Model ({model})  {hint}')
    else:
        hint = _paint('/model to show or select', DIM)
        print(f'{_circle(False)} Model (none)  {hint}')
        models = _fetch_provider_models(chat, provider) if provider else []
        default_command = f'/model {provider}/' if provider else '/model '
        incomplete_seen = False
        while True:
            raw = _prompt_command(ask, default_command)
            line = raw.strip()
            if not line:
                break
            source = line
            if not line.startswith('/'):
                if provider and '/' not in line:
                    line = f'/model {provider}/{line}'
                else:
                    line = f'/model {line}'
            line = _normalize_model_command(line)
            if not provider and line in ('/model', '/model/'):
                break
            if provider and line == '/':
                line = f'/model {provider}/'
            arg = _model_command_arg(line)
            if arg is not None and (not arg or arg.endswith('/')):
                if incomplete_seen:
                    break
                incomplete_seen = True
                _print_dim(_model_hint(models, provider))
                continue
            _echo_command(chat, line, replace=(source == line))
            _dispatch(chat, line)
            print()
            break
    hint = _paint('/mode to show or switch', DIM)
    print(f'{_circle(True)} Mode ({mode})  {hint}')
    print()


def _web_provider_entries(provides) -> list:
    if not isinstance(provides, dict):
        return []
    entries = provides.get('search') or []
    return entries if isinstance(entries, list) else []


def _web_section(chat, ask) -> None:
    pm = getattr(chat, '_plugin_manager', None)
    service = getattr(pm, 'service', None)
    web = service('web') if callable(service) else None
    if web is None:
        return
    config = chat.config
    try:
        status = web.status(config) if hasattr(web, 'status') else {}
    except Exception:
        status = {}
    registered = set()
    if hasattr(web, 'search_provider_names'):
        try:
            registered = set(web.search_provider_names())
        except Exception:
            registered = set()
    default_label = str(status.get('default_label') or '')
    available = []
    if pm is not None and hasattr(pm, 'status'):
        try:
            infos = pm.status()
        except Exception:
            infos = []
        for info in infos:
            for entry in _web_provider_entries(getattr(info, 'provides', {})):
                if isinstance(entry, dict):
                    name = str(entry.get('name') or '')
                    label = str(entry.get('label') or name)
                    is_default = bool(entry.get('default'))
                else:
                    name = str(entry)
                    label = name
                    is_default = False
                if is_default:
                    if not default_label:
                        default_label = label
                    continue
                if name in registered:
                    continue
                plugin_name = str(getattr(info, 'name', '') or '')
                available.append((label, plugin_name))
    label = str(status.get('label') or '')
    configured = str(status.get('configured') or '')
    print('Web search:')
    if label:
        marker = _paint('/web provider to switch', DIM)
        suffix = '' if configured else ', default'
        print(f'{_circle(True)} Web search ({label}{suffix})  {marker}')
    elif default_label:
        marker = _paint('/plugins enable to restore', DIM)
        print(f'{_circle(False)} Web search ({default_label} unavailable)  {marker}')
    else:
        marker = _paint('/web provider to choose', DIM)
        print(f'{_circle(False)} Web search (none)  {marker}')
    if available:
        labels = ', '.join(label for label, _ in available)
        _print_dim(f'Available providers: {labels}')
        _print_dim('Enable with /plugins enable <plugin>, set a key with /web key <provider>')
        for label, plugin_name in available:
            if plugin_name:
                _print_dim(f'  {label}: /plugins enable {plugin_name}')
    print()


def _apply_system_prompt(chat, raw: str, visible_prompt: str,
                         prompt_full: str, had_operating: bool) -> str:
    config = chat.config
    line = str(raw or '').strip()
    if not line:
        new_visible = visible_prompt
    elif line.startswith('/'):
        _echo_command(chat, line)
        _dispatch(chat, line)
        effective = str(config.get('system_prompt') or '').strip()
        if effective:
            if effective.endswith(OPERATING):
                return effective
            new_visible = _visible_prompt(effective) or effective
        else:
            new_visible = visible_prompt
    else:
        new_visible = line
    if had_operating or not prompt_full.strip():
        if new_visible.endswith(OPERATING):
            return new_visible
        return f'{new_visible}\n\n{OPERATING}'
    return new_visible


def _apply_verbosity(chat, raw: str, default: str) -> str:
    config = chat.config
    line = str(raw or '').strip()
    if not line:
        return default
    if line.startswith('/'):
        _echo_command(chat, line)
        _dispatch(chat, line)
        _drop_invalid_local(config, 'verbosity', VERBOSITY_VALUES, 'verbosity')
        current, _ = _resolve_verbosity(config)
        return current
    value = line.lower()
    if value not in VERBOSITY_VALUES:
        print(_paint(f'Unknown verbosity "{line}", keeping {default}.', YELLOW))
        return default
    return value


def _apply_output_log(chat, raw: str, default: str) -> str:
    config = chat.config
    line = str(raw or '').strip()
    if not line:
        return default
    if line.startswith('/'):
        _echo_command(chat, line)
        _dispatch(chat, line)
        _drop_invalid_local(config, 'output_log', OUTPUT_LOG_VALUES,
                            'output log')
        current, _ = _resolve_output_log(config)
        return current
    value = line.lower()
    if value not in OUTPUT_LOG_VALUES:
        print(_paint(f'Unknown output log "{line}", keeping {default}.', YELLOW))
        return default
    return value


def run(chat, force: bool = False, ask=None) -> bool:
    if not force and not should_run(chat):
        return False
    config = chat.config
    session = getattr(chat, 'current_session', None)
    session_mode = getattr(session, 'mode', '') or None
    mode = mode_name(config, session_mode)
    worktree = config.local_path.parent.parent

    _clear_and_banner(chat)
    _print_bold('Welcome to Polyglav')
    print()
    _connection_section(chat, ask, mode)
    _web_section(chat, ask)

    prompt_full, visible_prompt, had_operating = _resolve_system_prompt(config)
    print('System prompt:')
    print(SYSTEM_PROMPT_TEXT)
    _print_dim('/config system_prompt to show or change later')
    default_command = f'/config system_prompt {_command_value(visible_prompt)}'
    raw = _prompt_command(ask, default_command)
    new_full = _apply_system_prompt(chat, raw, visible_prompt,
                                    prompt_full, had_operating)
    _save_or_unset(config, 'system_prompt', new_full,
                   _system_prompt_baseline(config))
    print()

    preset, _ = _resolve_verbosity(config)
    print('Verbosity:')
    print(VERBOSITY_TEXT)
    _print_dim('/verbosity [quiet/normal/verbose] to show or change later')
    raw = _prompt_command(ask, f'/verbosity {preset}')
    new_preset = _apply_verbosity(chat, raw, preset)
    _save_or_unset(config, 'verbosity', new_preset, _verbosity_baseline(config))
    print()

    log_mode, _ = _resolve_output_log(config)
    print('Output log:')
    print('Writes everything printed to the terminal to a file per session.')
    _print_dim('/config output_log [off/plain/ansi] to show or change later')
    raw = _prompt_command(ask, f'/config output_log {log_mode}')
    new_log = _apply_output_log(chat, raw, log_mode)
    _save_or_unset(config, 'output_log', new_log, _output_log_baseline(config))
    print()

    print('Tool output (hidden)')
    print('Use /print to read a tool part and /diff for changed files.')
    _print_dim('/verbosity tools [off/all] to show or hide individual call lines')
    print()

    if not config.local_path.exists():
        config.save()
    print(f'Saved project setup to {config.local_path}')
    if new_log != 'off':
        print(f'Saved output log to {_output_log_path(chat)}')
    if not (worktree / 'AGENTS.md').exists():
        _print_dim('No AGENTS.md found - run /init to create one.')
    _print_dim('/config to show every setting, /config --verbose for descriptions')
    return True


def register_startup(hooks: list) -> None:
    hooks.append(run)


def register_commands(registry) -> None:
    def onboard_cmd(arg: str = ''):
        run(registry.chat_loop, force=True)

    registry.register(
        'onboard', handler=onboard_cmd,
        description='Show project setup and commands for this project')

    def init_cmd(arg: str = ''):
        tokens = arg.split()
        ok, message = write_agents_md(
            registry.chat_loop.config,
            force='--force' in tokens,
            update='--update' in tokens)
        print(message)
        if not ok:
            print('  /init --force rewrites, /init --update refreshes the generated block')

    registry.register(
        'init', handler=init_cmd,
        description='Generate an AGENTS.md skeleton for this project')


_START = '<!-- polyglav:init:start -->'
_END = '<!-- polyglav:init:end -->'

_STACK_FILES = (
    ('pyproject.toml', 'Python'),
    ('setup.py', 'Python'),
    ('package.json', 'Node'),
    ('Cargo.toml', 'Rust'),
    ('go.mod', 'Go'),
    ('composer.json', 'PHP'),
    ('Gemfile', 'Ruby'),
)

_TEST_COMMANDS = {
    'Python': 'python -m unittest discover',
    'Node': 'npm test',
    'Rust': 'cargo test',
    'Go': 'go test ./...',
    'PHP': 'vendor/bin/phpunit',
    'Ruby': 'bundle exec rake test',
}


def project_scan(root: Path) -> dict:
    stack = []
    for filename, label in _STACK_FILES:
        if (root / filename).exists() and label not in stack:
            stack.append(label)
    dirs = sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and not p.name.startswith('.')
        and p.name not in ('node_modules', 'vendor', '__pycache__')
    ) if root.exists() else []
    return {'stack': stack, 'dirs': dirs}


def agents_md_template(config, root: Path | None = None) -> str:
    root = root or config.local_path.parent.parent
    scan = project_scan(root)
    stack = scan['stack'] or ['Unknown']
    commands = [_TEST_COMMANDS[s] for s in stack if s in _TEST_COMMANDS]
    dirs = scan['dirs']
    lines = [
        _START,
        '# AGENTS.md',
        '',
        '## Project',
        'Describe what this project is for and who uses it.',
        '',
        '## Stack',
    ]
    lines.extend(f'- {item}' for item in stack)
    lines.extend(['', '## Commands'])
    if commands:
        lines.extend(f'- Test: `{cmd}`' for cmd in commands)
    else:
        lines.append('- Test: TODO')
    lines.extend(['', '## Structure'])
    if dirs:
        lines.extend(f'- `{name}/`' for name in dirs[:20])
    else:
        lines.append('- TODO')
    lines.extend([
        '',
        '## Conventions',
        '- TODO',
        '',
        '## Extension points',
        '- TODO',
        _END,
        '',
    ])
    return '\n'.join(lines)


def write_agents_md(config, force: bool = False, update: bool = False) -> tuple[bool, str]:
    root = config.local_path.parent.parent
    path = root / 'AGENTS.md'
    content = agents_md_template(config, root)
    if path.exists() and not force:
        old = path.read_text(encoding='utf-8', errors='replace')
        if update and _START in old and _END in old:
            before, _, rest = old.partition(_START)
            _, _, after = rest.partition(_END)
            path.write_text(before + content + after, encoding='utf-8')
            return True, f'Updated {path}'
        return False, f'{path} already exists - use /init --force to rewrite'
    path.write_text(content, encoding='utf-8')
    return True, f'Wrote {path}'
