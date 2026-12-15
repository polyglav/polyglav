import subprocess
import sys
import readline
import shutil
import signal
import threading
from pathlib import Path

from polyglav.config import Config, config_bool
from polyglav.engine import Engine
from polyglav.ui import DIM, MAGENTA, RESET, display_width
from repl_ui import ReplUI
from polyglav.modes import mode_color, resolve_mode, unknown_mode
from polyglav import get_version

HISTFILE = '.polyglav_history'

MAIN_PROMPT = '> '
CONT_PROMPT = '... '


_display_width = display_width


def _terminal_columns() -> int:
    try:
        return max(1, shutil.get_terminal_size().columns)
    except OSError:
        return 80


def _display_path(path: Path) -> str:
    try:
        rel = path.resolve().relative_to(Path.home())
    except ValueError:
        return str(path)
    return '~' if str(rel) == '.' else f'~/{rel}'


def _git_branch(path: Path) -> str:
    try:
        proc = subprocess.run(
            ['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
            cwd=str(path), capture_output=True, text=True, timeout=1)
    except (OSError, subprocess.SubprocessError):
        return ''
    branch = proc.stdout.strip()
    return branch if proc.returncode == 0 and branch != 'HEAD' else ''


def _open_delim(text: str) -> str | None:
    if _overlap_count(text, '"""') % 2 == 1:
        return '"""'
    if _overlap_count(text, "'''") % 2 == 1:
        return "'''"
    return None


def _overlap_count(text: str, delim: str) -> int:
    n = 0
    i = text.find(delim)
    while i != -1:
        n += 1
        i = text.find(delim, i + 1)
    return n


def _strip_framing(text: str, delim: str) -> str:
    first = text.find(delim)
    last = text.rfind(delim)
    if first == -1 or last <= first:
        return text
    return (text[:first] + text[first + len(delim):last]
            + text[last + len(delim):]).strip('\n')


class ChatLoop(Engine):
    def __init__(self, config: Config, plugin_manager=None):
        ui = ReplUI(self)
        super().__init__(config, ui=ui, plugin_manager=plugin_manager)
        self._model_cache: dict[str, list[str]] = {}
        self._output_log = None
        self._output_log_session = ''
        self._output_log_base = None
        self._input_columns = None
        self._load_history(config)
        self._setup_readline()

    def _run_startup(self):
        hooks: list = []
        self._plugin_manager.register_startup(hooks)
        for hook in hooks:
            try:
                hook(self)
            except Exception:
                pass

    def active(self) -> Engine:
        return self

    def _load_history(self, config):
        hist = config.local_path.parent / HISTFILE
        if hist.exists():
            try:
                readline.read_history_file(str(hist))
            except OSError:
                pass
        readline.set_history_length(1000)

    def _save_history(self):
        hist = self.config.local_path.parent / HISTFILE
        try:
            hist.parent.mkdir(parents=True, exist_ok=True)
            readline.write_history_file(str(hist))
        except OSError:
            pass

    def _setup_readline(self):
        readline.set_completer(self._completer)
        readline.set_completer_delims(' \t\n')
        if 'libedit' in (readline.__doc__ or ''):
            readline.parse_and_bind('bind ^I rl_complete')
        else:
            readline.parse_and_bind('tab: complete')
            try:
                readline.parse_and_bind('set enable-bracketed-paste on')
            except Exception:
                pass

    def _completer(self, text: str, state: int) -> str | None:
        line = readline.get_line_buffer()
        head = line[: len(line) - len(text)]
        for prefix in ('/session load ', '/sessions preview ', '/sessions delete ', '/sessions export '):
            if head.endswith(prefix):
                names = [n for n in self.sessions.list() if n.startswith(text)]
                if state < len(names):
                    return names[state] + ' '
                return None
        for prefix in ('/plugins enable ', '/plugins disable ',
                       '/plugins update ', '/plugins uninstall '):
            if head.endswith(prefix):
                pm = getattr(self, '_plugin_manager', None)
                names = [i.name for i in pm.status()] if pm else []
                options = sorted(n for n in names if n.startswith(text))
                if state < len(options):
                    return options[state] + ' '
                return None
        if head.endswith('/mode '):
            from polyglav.modes import mode_list
            options = sorted(m.name for m in mode_list(self.config)
                             if m.name.startswith(text))
            if state < len(options):
                return options[state] + ' '
            return None
        if head.endswith('/model '):
            return self._complete_model_ref(text, state)
        if (head.endswith('/connect ') or head.endswith('/provider ')
                or head.endswith('/providers ')
                or head.endswith('/models list ')):
            return self._complete_options(self._provider_names(), text, state)
        if head.lstrip().startswith('/'):
            cmd = head.lstrip()[1:].strip().split(maxsplit=1)[0]
            meta = self.registry.meta.get(cmd)
            if meta and meta.get('subcommands'):
                options = sorted(n for n, _ in meta['subcommands']
                                 if n.startswith(text))
                if state < len(options):
                    return options[state] + ' '
                return None
            return self._path_complete(text, state)
        if text.startswith('/'):
            term = text[1:]
            options = sorted(c for c in self.registry.commands if c.startswith(term))
            if state < len(options):
                return '/' + options[state] + ' '
            return None
        return None

    def _provider_names(self):
        names = set(self._merged_providers())
        names |= {e.provider for e in self.providers.all()}
        return sorted(names)

    def _complete_options(self, options, text: str, state: int,
                          suffix: str = ' ') -> str | None:
        matches = [o for o in options if o.startswith(text)]
        if state < len(matches):
            return matches[state] + suffix
        return None

    def _complete_model_ref(self, text: str, state: int) -> str | None:
        if '/' in text:
            provider, _, _ = text.partition('/')
            names: list[str] = []
            for entry in self.models.all():
                if entry.provider == provider and entry.model not in names:
                    names.append(entry.model)
            for model in getattr(self, '_model_cache', {}).get(provider, []):
                if model not in names:
                    names.append(model)
            options = [f'{provider}/{m}' for m in names
                       if f'{provider}/{m}'.startswith(text)]
            return self._complete_options(options, text, state)
        options = [n + '/' for n in self._provider_names()
                   if n.startswith(text)]
        return self._complete_options(options, text, state, '')

    def _path_complete(self, text: str, state: int) -> str | None:
        path = Path(text) if text else Path('.')
        name = path.name
        parent = path.parent if str(path.parent) else Path('.')
        try:
            options = sorted(p for p in parent.glob(name + '*'))
        except OSError:
            options = []
        if state < len(options):
            cand = options[state]
            return str(cand) + ('/' if cand.is_dir() else ' ')
        return None

    def _read_line(self) -> str | None:
        try:
            raw = self._read_input(self._prompt())
        except EOFError:
            print()
            return None
        except KeyboardInterrupt:
            import time
            now = time.monotonic()
            if now - getattr(self, '_last_interrupt', 0.0) < 2.0:
                print()
                return None
            self._last_interrupt = now
            print('\nCtrl-C again to exit, /exit to quit')
            return ''
        line = raw.strip()
        self._reprint_line(line)
        delim = _open_delim(line)
        if delim is not None:
            return self._read_block(line, delim)
        if line.endswith('\\'):
            return self._read_continued(line)
        return line

    def _read_input(self, prompt: str) -> str:
        prompting = getattr(self._ui, '_prompting', None)
        already = prompting.is_set() if prompting is not None else True
        if prompting is not None and not already:
            prompting.set()
        stop = getattr(self._ui, '_stop_spinner', None)
        if callable(stop):
            stop()
        try:
            self._input_columns = _terminal_columns()
            return input(prompt)
        finally:
            sys.stdout.write('\033[0m')
            sys.stdout.flush()
            if prompting is not None and not already:
                prompting.clear()

    def _reprint_line(self, text: str) -> None:
        if not text:
            self._input_columns = None
            return
        engine = self.active()
        if text.startswith('/'):
            color = MAGENTA
            label = '/'
            body = text[1:].strip()
        else:
            spec, _ = resolve_mode(self.config, engine._mode())
            color = mode_color(spec)
            label = '>'
            body = text
        columns = _terminal_columns()
        width = _display_width(MAIN_PROMPT) + _display_width(text)
        rows = max(1, (width + columns - 1) // columns)
        recorded = getattr(self, '_input_columns', None)
        self._input_columns = None
        safe = width <= columns and (recorded is None or recorded == columns)
        if safe:
            for _ in range(rows):
                sys.stdout.write('\033[A\r\033[K')
        sys.stdout.write(f'\001{color}\002{label} {body}\001\033[0m\002\n')
        sys.stdout.flush()

    def _read_block(self, line: str, delim: str) -> str | None:
        parts = [line]
        while True:
            try:
                nxt = self._read_input(self._cont_prompt())
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            parts.append(nxt)
            if nxt.strip() == delim:
                composed = _strip_framing('\n'.join(parts), delim)
                self._remember(composed)
                return composed

    def _read_continued(self, line: str) -> str | None:
        parts = [line[:-1].rstrip()]
        while True:
            try:
                nxt = self._read_input(self._cont_prompt()).rstrip()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if nxt.endswith('\\'):
                parts.append(nxt[:-1].rstrip())
                continue
            parts.append(nxt)
            composed = '\n'.join(parts)
            self._remember(composed)
            return composed

    def _remember(self, text: str):
        try:
            readline.add_history(text)
        except Exception:
            pass

    def _prompt(self) -> str:
        spec, _ = resolve_mode(self.config, self.active()._mode())
        color = mode_color(spec)
        if not color:
            return MAIN_PROMPT
        return f'\001{color}\002{MAIN_PROMPT}\001{RESET}\002'

    def _cont_prompt(self) -> str:
        return CONT_PROMPT

    def _open_output_log(self):
        if not config_bool(self.config.get('output_log', False)):
            return None
        from polyglav.ui import TeeStream
        worktree = self.config.local_path.parent.parent
        base = Path(str(self.config.get('output_log_dir', '.polyglav/output')
                         or '.polyglav/output'))
        if not base.is_absolute():
            base = worktree / base
        try:
            base.mkdir(parents=True, exist_ok=True)
            name = self.current_session.session_name or 'output'
            path = base / f'{name}.txt'
            stream = TeeStream(
                sys.stdout, path,
                ansi=config_bool(self.config.get('output_log_ansi', False)))
            stream.write(f'# Polyglav output log - {path.name}\n')
            return stream
        except OSError:
            return None

    def _close_output_log(self):
        tee = getattr(self, '_output_log', None)
        self._output_log = None
        self._output_log_session = ''
        if tee is None:
            return
        sys.stdout = tee._stream
        tee.close()

    def _sync_output_log(self):
        name = self.current_session.session_name if self.current_session else ''
        if not config_bool(self.config.get('output_log', False)):
            self._close_output_log()
            return
        if (getattr(self, '_output_log', None) is not None
                and name == getattr(self, '_output_log_session', '')):
            return
        self._close_output_log()
        tee = self._open_output_log()
        if tee is None:
            return
        self._output_log = tee
        self._output_log_session = name
        sys.stdout = tee

    def _install_resize_handler(self):
        if not hasattr(signal, 'SIGWINCH'):
            return None
        if threading.current_thread() is not threading.main_thread():
            return None
        previous = signal.getsignal(signal.SIGWINCH)

        def handle(signum, frame):
            self._ui._resize_flag.set()

        signal.signal(signal.SIGWINCH, handle)
        return previous, handle

    def _restore_resize_handler(self, installed):
        if installed is None:
            return
        previous, _ = installed
        signal.signal(signal.SIGWINCH, previous)

    def run(self):
        self._sync_output_log()
        installed = self._install_resize_handler()
        try:
            self._run_repl()
        finally:
            self._restore_resize_handler(installed)
            self._close_output_log()

    def print_header(self):
        provider_str, _, model_str = self.model_target()
        session_mode = self.current_session.mode or None
        unknown = unknown_mode(self.config, session_mode)
        if unknown:
            print(f'Unknown mode "{unknown}" - using read mode')
        spec, _ = resolve_mode(self.config, session_mode)
        mode_str = spec.name.capitalize()
        worktree = self.config.local_path.parent.parent
        location = _display_path(worktree)
        branch = _git_branch(worktree)
        if branch:
            location = f'{location}:{branch}'
        title = f'Polyglav v{get_version()}' if self.config.get('show_version', True) else 'Polyglav'
        print(f'\033[1m{title}\033[0m {DIM}{location}{RESET}')
        print(f'{DIM}\033[3m/help to list commands{RESET}')
        print(f'{DIM}@ {mode_str} mode ({provider_str}/{model_str}){RESET}')

    def redraw(self):
        sys.stdout.write('\033[3J\033[2J\033[H')
        sys.stdout.flush()
        self.print_header()

    def new_session(self):
        self.sessions.materialize(self.current_session)
        self.current_session = self.sessions.create(role=getattr(self, 'role', ''))
        print(f'New session: {self.current_session.session_name}')
        self.session_auto_save()
        self._sync_output_log()

    def continue_turn(self):
        current = self.current_agent()
        if current.paused_turn() is None:
            self.ui.info('No paused turn to continue')
            return None
        result = Engine.continue_turn(current)
        if result is not None:
            self.settle_agent(current, result.status, result.content,
                              result.usage, result.duration)
        return result

    def cancel_turn(self):
        current = self.current_agent()
        if current.paused_turn() is None:
            self.ui.info('No paused turn to cancel')
            return False
        Engine.cancel_turn(current)
        self.settle_agent(current, 'cancelled',
                          '[cancelled] Sub-run cancelled by user')
        return True

    def _run_repl(self):
        if self.config.get('clear_screen', True):
            sys.stdout.write('\033[3J\033[2J\033[H')
            sys.stdout.flush()

        self.print_header()

        self._run_startup()
        self._sync_output_log()

        while True:
            line = self._read_line()
            if line is None:
                self._save_sessions()
                self._save_history()
                break

            if not line:
                continue

            engine = self
            try:
                if line.startswith('/'):
                    engine.current_session.add_command(line)
                    engine.registry.dispatch(line)
                    self._sync_output_log()
                else:
                    current = engine.current_agent()
                    if current.paused_turn() is not None:
                        result = current.steer_turn(line)
                        if result is not None:
                            engine.settle_agent(
                                current, result.status, result.content,
                                result.usage, result.duration)
                    else:
                        engine.chat(line)
            except Exception as e:
                engine.current_session.add_error(0, str(e))
                print(f'\001\033[91m\002[Error]\001\033[0m\002 {e}')

        self._save_history()

    def _save_sessions(self):
        self.session_auto_save()
        self.sessions.materialize(self.current_session)
