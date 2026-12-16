import sys
from pathlib import Path

from polyglav.config import output_log_mode
from polyglav.modes import mode_name
from polyglav.ui import DIM, GREEN, RESET, YELLOW, colors_enabled

BOLD = '\033[1m'

DEFAULT_PERSONA = ("You are the assistant for this project and the "
                   "user's single point of contact.")
OPERATING = ('Delegate work bigger than one step: create the roles, teams, and '
             'skills you need with the catalog tool, call the next role or team, '
             'and report back. Before composing a team, confirm the design with the '
             'user: the deliverable, whether the manager is a sequential stage '
             'or a hierarchical orchestrator that calls roles, and the per-role '
             'permissions. Keep answers short.')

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


def _resolve_system_prompt(config) -> tuple[str, str, bool, str]:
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
    if global_value is not None and str(global_value).strip():
        baseline = str(global_value)
    else:
        baseline = ''
    return full, visible, had_operating, baseline


def _resolve_verbosity(config) -> tuple[str, str]:
    local = _raw_value(config, '_local_raw', 'verbosity')
    global_value = _raw_value(config, '_global_raw', 'verbosity')
    current = 'normal'
    for val in (local, global_value, config.get('verbosity')):
        text = str(val or '').strip().lower()
        if text in VERBOSITY_VALUES:
            current = text
            break
    baseline = 'normal'
    global_text = str(global_value or '').strip().lower()
    if global_text in VERBOSITY_VALUES:
        baseline = global_text
    return current, baseline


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
    global_text = str(global_value or '').strip().lower()
    baseline = global_text if global_text in OUTPUT_LOG_VALUES else 'off'
    return current, baseline


def _save_or_unset(config, key: str, value: str, baseline: str) -> None:
    local_raw = getattr(config, '_local_raw', None) or {}
    has_local = key in local_raw
    if str(value).strip() == str(baseline).strip():
        if has_local:
            config.unset(key, scope='local')
    else:
        config.set(key, value, scope='local')


def _prefilled_input(prompt: str, default: str) -> str:
    try:
        import readline
    except ImportError:
        return input(prompt)
    if not (hasattr(readline, 'set_pre_input_hook')
            and hasattr(readline, 'insert_text')):
        return input(prompt)
    inserted = {'done': False}

    def hook():
        if inserted['done']:
            return
        inserted['done'] = True
        try:
            readline.insert_text(default)
            readline.redisplay()
        except Exception:
            pass

    try:
        readline.set_pre_input_hook(hook)
    except Exception:
        return input(prompt)
    try:
        return input(prompt)
    finally:
        try:
            readline.set_pre_input_hook(None)
        except Exception:
            pass


def _ask_value(ask, prompt: str, default: str,
               prefill: bool = False) -> str:
    try:
        if ask is not None:
            answer = ask(prompt)
        elif prefill and sys.stdin.isatty() and '\n' not in default:
            try:
                answer = _prefilled_input(prompt, default)
            except (EOFError, KeyboardInterrupt):
                raise
            except Exception:
                answer = input(prompt)
        else:
            answer = input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    if answer is None:
        return default
    text = str(answer).strip()
    return text or default


def _provider_and_model(chat) -> tuple[str, str]:
    config = chat.config
    model_set = config.origin('model') != 'default'
    base_set = config.origin('base_url') != 'default'
    model = str(config.get('model') or '').strip() if model_set else ''
    entries = sorted(
        chat.providers.all(),
        key=lambda e: str(getattr(e, 'last_used', '') or ''),
        reverse=True)
    if model_set or base_set:
        try:
            provider, _, _ = chat.model_target()
        except Exception:
            provider = ''
        return str(provider or ''), model
    if entries:
        return str(entries[0].provider or ''), ''
    return '', ''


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


def _print_connection(chat, provider: str, model: str, mode: str) -> None:
    print('Connection:')
    if provider:
        hint = _paint('/connect to change', DIM)
        print(f'{_circle(True)} Provider ({provider})  {hint}')
    else:
        hint = _paint('/connect to add new', DIM)
        print(f'{_circle(False)} Provider (none)  {hint}')
    if model:
        hint = _paint('/model to show or select', DIM)
        print(f'{_circle(True)} Model ({model})  {hint}')
    else:
        hint = _paint('/model to show or select', DIM)
        print(f'{_circle(False)} Model (none)  {hint}')
    hint = _paint('/mode to show or switch', DIM)
    print(f'{_circle(True)} Mode ({mode})  {hint}')


def run(chat, force: bool = False, ask=None) -> bool:
    if not force and not should_run(chat):
        return False
    config = chat.config

    prompt_full, visible_prompt, had_operating, prompt_baseline = (
        _resolve_system_prompt(config))
    preset, verbosity_baseline = _resolve_verbosity(config)
    log_mode, log_baseline = _resolve_output_log(config)

    session = getattr(chat, 'current_session', None)
    session_mode = getattr(session, 'mode', '') or None
    mode = mode_name(config, session_mode)
    provider, model = _provider_and_model(chat)
    worktree = config.local_path.parent.parent

    _clear_and_banner(chat)
    _print_bold('Welcome to Polyglav')
    print()
    _print_connection(chat, provider, model, mode)
    print()
    print('System prompt:')
    print(f'"{visible_prompt}"')
    _print_dim('/config system_prompt to show or change later')
    print()
    print(f'Verbosity ({preset}):')
    print(VERBOSITY_TEXT)
    _print_dim('/verbosity [normal/quiet/verbose] to show or change later')
    _print_dim('/verbosity subruns [off/summary/full] to control sub-run detail')
    print()
    print(f'Output log ({log_mode}):')
    print('Writes everything printed to the terminal to a file per session.')
    _print_dim('/config output_log [off/plain/ansi] to show or change later')
    print()
    print('Tool output (hidden)')
    print('Use /print to read a tool part and /diff for changed files.')
    _print_dim('/verbosity tools [off/all] to show or hide individual call lines')
    print()

    if ask is not None:
        system_prompt_label = 'System prompt (Enter keeps current): '
    elif sys.stdin.isatty() and '\n' not in visible_prompt:
        system_prompt_label = 'System prompt: '
    else:
        system_prompt_label = 'System prompt (Enter keeps current): '
    system_answer = _ask_value(
        ask, system_prompt_label, visible_prompt,
        prefill=(ask is None and '\n' not in visible_prompt))
    if system_answer.strip() and system_answer.strip() != visible_prompt.strip():
        new_visible = system_answer.strip()
    else:
        new_visible = visible_prompt
    if had_operating or not prompt_full.strip():
        if new_visible.endswith(OPERATING):
            new_full = new_visible
        else:
            new_full = f'{new_visible}\n\n{OPERATING}'
    else:
        new_full = new_visible
    verbosity_answer = _ask_value(
        ask, f'Verbosity (quiet/normal/verbose) [{preset}]: ', preset)
    new_preset = verbosity_answer.strip().lower()
    if new_preset not in VERBOSITY_VALUES:
        print(_paint(f'Unknown verbosity "{verbosity_answer}", keeping {preset}.',
                     YELLOW))
        new_preset = preset
    log_answer = _ask_value(
        ask, f'Output log (off/plain/ansi) [{log_mode}]: ', log_mode)
    new_log = log_answer.strip().lower()
    if new_log not in OUTPUT_LOG_VALUES:
        print(_paint(f'Unknown output log "{log_answer}", keeping {log_mode}.',
                     YELLOW))
        new_log = log_mode

    _save_or_unset(config, 'system_prompt', new_full, prompt_baseline)
    _save_or_unset(config, 'verbosity', new_preset, verbosity_baseline)
    _save_or_unset(config, 'output_log', new_log, log_baseline)
    if not config.local_path.exists():
        config.save()

    print()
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
