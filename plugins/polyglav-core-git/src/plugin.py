import subprocess
from pathlib import Path

from polyglav.ui import CYAN, DIM, GREEN, RED, RESET, colors_enabled
from polyglav.tools.output import cap_from_config as _cap
from polyglav.tools.output import truncate as _truncate

MAX_TIMEOUT = 600
DEFAULT_TIMEOUT = 30


def _clamp_timeout(timeout) -> int:
    try:
        return max(1, min(int(timeout), MAX_TIMEOUT))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def _run(argv: list[str], cwd: str | None, config) -> str:
    if cwd and not Path(cwd).is_dir():
        return f'Error: cwd not found: {cwd}'
    timeout = DEFAULT_TIMEOUT
    try:
        proc = subprocess.run(
            ['git'] + argv, capture_output=True, text=True,
            cwd=cwd, timeout=timeout,
        )
    except FileNotFoundError:
        return 'Error: git is not installed or not on PATH'
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ''
        return f'Error: git command timed out after {timeout}s' + (
            f'\n{_truncate(out, _cap(config))}' if out else '')
    except OSError as e:
        return f'Error running git: {e}'
    stdout = proc.stdout or ''
    stderr = proc.stderr or ''
    body = stdout if not stderr or stderr == stdout else f'{stdout}\n{stderr}'
    lines = [f'$ git {" ".join(argv)}']
    if cwd:
        lines.append(f'[cwd: {cwd}]')
    lines.append(f'exit {proc.returncode}')
    if body:
        lines.append(_truncate(body, _cap(config)))
    return '\n'.join(lines)


def _read_args(operation: str, path: str, limit: int, staged: bool,
               rev: str) -> list[str]:
    if operation == 'status':
        args = ['status', '--short', '--branch']
        if path:
            args += ['--', path]
        return args
    if operation == 'diff':
        args = ['diff']
        if staged:
            args.append('--cached')
        if path:
            args += ['--', path]
        return args
    if operation == 'log':
        n = max(1, min(int(limit), 100))
        args = ['log', '--oneline', f'-{n}']
        if path:
            args += ['--', path]
        return args
    if operation == 'branch':
        return ['branch', '-a']
    if operation == 'show':
        args = ['show', '--stat']
        if rev:
            args.append(rev)
        return args
    if operation == 'rev_parse':
        return ['rev-parse', rev or 'HEAD']
    return ['status', '--short', '--branch']


def _write_action(args: dict) -> str | None:
    if (args or {}).get('all'):
        return 'ask'
    return None


def register_tools(registry):
    @registry.register(
        name='git',
        description='Run a read-only git operation: status, diff, log, branch, show, or rev_parse. Use to inspect the repository state before changing files. Never modifies the repo; use git_commit to stage or commit changes.',
        parameters={
            'type': 'object',
            'properties': {
                'operation': {
                    'type': 'string',
                    'enum': ['status', 'diff', 'log', 'branch', 'show', 'rev_parse'],
                    'description': 'Which git operation to run (default status)',
                },
                'path': {
                    'type': 'string',
                    'description': 'Limit the operation to a path (status/diff/log)',
                },
                'limit': {
                    'type': 'integer',
                    'description': 'How many log entries to show (default 20, max 100)',
                },
                'staged': {
                    'type': 'boolean',
                    'description': 'diff only staged changes (git diff --cached)',
                },
                'rev': {
                    'type': 'string',
                    'description': 'Revision for show/rev_parse (default HEAD)',
                },
                'cwd': {
                    'type': 'string',
                    'description': 'Working directory for git (defaults to the current one)',
                },
            },
            'required': [],
        },
        category='read',
        permission='read',
        path_arg='cwd',
        key_arg='operation',
        short='Run a read-only git command',
        echo=True,
        glyph='*',
        verb='Git',
        aliases=['git_status', 'git_diff', 'git_log', 'git_branch', 'git_show'],
    )
    def git(operation: str = 'status', path: str = '', limit: int = 20,
            staged: bool = False, rev: str = '', cwd: str | None = None,
            _config=None) -> str:
        return _run(_read_args(operation, path, limit, staged, rev),
                    cwd, _config)

    @registry.register(
        name='git_commit',
        description='Stage or commit changes with git: add stages a path (or everything with all=true), commit creates a commit with the given message. This is a state-changing operation gated by the vcs permission category: a role whose vcs carve is allow commits without prompting, every other role confirms, and staging everything with all=true always asks. Does not push, merge, checkout, or rewrite history.',
        parameters={
            'type': 'object',
            'properties': {
                'operation': {
                    'type': 'string',
                    'enum': ['add', 'commit'],
                    'description': 'add stages changes; commit creates a commit',
                },
                'message': {
                    'type': 'string',
                    'description': 'Commit message (required for commit)',
                },
                'path': {
                    'type': 'string',
                    'description': 'Path to stage for add',
                },
                'all': {
                    'type': 'boolean',
                    'description': 'Stage all changes with git add -A (for add, or before commit)',
                },
                'cwd': {
                    'type': 'string',
                    'description': 'Working directory for git (defaults to the current one)',
                },
            },
            'required': [],
        },
        category='write',
        permission='vcs',
        path_arg='cwd',
        key_arg='operation',
        short='Stage or commit git changes',
        glyph='*',
        verb='Git',
        permission_fn=_write_action,
        aliases=['commit'],
        param_aliases={'msg': 'message', 'message_text': 'message'},
    )
    def git_commit(operation: str = 'commit', message: str = '',
                   path: str = '', all: bool = False,
                   cwd: str | None = None, _config=None) -> str:
        if operation == 'add':
            if not path and not all:
                return 'Error: add requires a path or all=true'
            argv = ['add', '-A'] if all else ['add', path]
            return _run(argv, cwd, _config)
        if not message:
            return 'Error: commit requires a message'
        parts = []
        if all:
            parts.append(_run(['add', '-A'], cwd, _config))
        parts.append(_run(['commit', '-m', message], cwd, _config))
        return '\n'.join(parts)

def _color_diff(text: str) -> list[str]:
    color = colors_enabled()
    lines: list[str] = []
    for line in str(text or '').splitlines():
        if not color:
            lines.append(line)
            continue
        if line.startswith(('+++', '---')) or line.startswith(
                ('diff --git', 'index ')):
            lines.append(f'{DIM}{line}{RESET}')
        elif line.startswith('+'):
            lines.append(f'{GREEN}{line}{RESET}')
        elif line.startswith('-'):
            lines.append(f'{RED}{line}{RESET}')
        elif line.startswith('@@'):
            lines.append(f'{CYAN}{line}{RESET}')
        else:
            lines.append(line)
    return lines


def _git_output(argv: list[str], cwd: Path) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ['git'] + argv, capture_output=True, text=True,
            cwd=str(cwd), timeout=DEFAULT_TIMEOUT)
    except FileNotFoundError:
        return 127, '', 'git is not installed or not on PATH'
    except subprocess.TimeoutExpired:
        return 124, '', f'git command timed out after {DEFAULT_TIMEOUT}s'
    except OSError as e:
        return 1, '', f'Error running git: {e}'
    return proc.returncode, proc.stdout or '', proc.stderr or ''


def register_commands(commands):
    registry = commands
    chat = commands.chat_loop

    @registry.register('diff', description='Show changed files in git diff style')
    def diff_cmd(arg=''):
        worktree = chat.config.local_path.parent.parent
        path = arg.strip()
        code, _, err = _git_output(
            ['rev-parse', '--is-inside-work-tree'], worktree)
        if code != 0 or err:
            print(f'{RED}✗ Not a git repository: {worktree}{RESET}')
            return
        code, _, _ = _git_output(['rev-parse', '--verify', 'HEAD'], worktree)
        argv = ['diff', '--no-ext-diff', '--color=never']
        argv.append('HEAD' if code == 0 else '--cached')
        if path:
            argv.extend(['--', path])
        code, stdout, stderr = _git_output(argv, worktree)
        if code not in (0, 1):
            print(f'{RED}✗ {stderr.strip() or "git diff failed"}{RESET}')
            return
        untracked: list[str] = []
        u_argv = ['ls-files', '--others', '--exclude-standard']
        if path:
            u_argv.extend(['--', path])
        u_code, u_out, _ = _git_output(u_argv, worktree)
        if u_code == 0:
            untracked = [line for line in u_out.splitlines() if line.strip()]
        if not stdout.strip() and not untracked:
            print(f'{DIM}No changes{RESET}')
            return
        if stdout.strip():
            for line in _color_diff(stdout):
                print(line)
        if untracked:
            print(f'{DIM}Untracked:{RESET}')
            for name in untracked:
                print(f'{GREEN}+ {name}{RESET}')
