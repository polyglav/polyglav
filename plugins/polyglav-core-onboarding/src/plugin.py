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


def _provider_and_model(chat) -> tuple[str, str]:
    config = chat.config
    model_set = config.origin('model') != 'default'
    model = str(config.get('model') or '').strip() if model_set else ''
    entries = sorted(
        chat.providers.all(),
        key=lambda e: str(getattr(e, 'last_used', '') or ''),
        reverse=True)
    if model_set:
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


def run(chat, force: bool = False) -> bool:
    if not force and not should_run(chat):
        return False
    config = chat.config
    if not str(config.get('system_prompt') or '').strip():
        config.set('system_prompt', compose_prompt('', ''), scope='local')
    elif not config.local_path.exists():
        config.save()

    session = getattr(chat, 'current_session', None)
    session_mode = getattr(session, 'mode', '') or None
    mode = mode_name(config, session_mode)
    provider, model = _provider_and_model(chat)
    prompt = _visible_prompt(str(config.get('system_prompt') or ''))
    preset = str(config.get('verbosity', 'normal') or 'normal').strip().lower()
    if preset not in ('quiet', 'normal', 'verbose'):
        preset = 'normal'
    log_mode = output_log_mode(config)
    worktree = config.local_path.parent.parent

    _clear_and_banner(chat)
    _print_bold('Welcome to Polyglav')
    print()
    _print_connection(chat, provider, model, mode)
    print()
    print('System prompt:')
    print(f'"{prompt}"')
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
    print('Tools:')
    print('Tool output is hidden. Use /print to read a tool part and /diff '
          'for changed files.')
    _print_dim('/verbosity tools [off/all] to show or hide individual call lines')
    print()
    print(f'Saved project setup to {config.local_path}')
    if log_mode != 'off':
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
