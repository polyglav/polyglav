import re
import sys
import threading
import time

from polyglav.config import streaming_mode, verbosity_level
from polyglav.steps import StepCounts, bucket_for_tool, is_separator
from polyglav.ui import (
    BRIGHT_BLUE, CYAN, DIM, GREEN, ITALIC_GRAY, MAGENTA, ORANGE, RED, RESET,
    YELLOW, SPINNER_FRAMES, SPINNER_INTERVAL, colors_enabled,
    display_width, format_duration, format_speed, format_tokens,
    glyph, glyph_map, reasoning_visible,
    render_markdown, flush_markdown, terminal_columns, truncate_display, _hidden_input,
    _key_input, _select_option, _timed_input,
    is_internal_verdict_line,
)


class _StepFrame:
    def __init__(self, indent: int, label: str = '', name: str = '',
                 call_indent: int = 0, call_name: str = ''):
        self.indent = indent
        self.label = label
        self.name = name
        self.call_indent = call_indent
        self.call_name = call_name
        self.counts = StepCounts()
        self.tokens = 0
        self.started = time.monotonic()


class ReplUI:
    interactive = True
    def __init__(self, loop):
        self._loop = loop
        self.content_newline = True
        self.md_state = {'code_block': False, 'inline_code': False, 'bold': False}
        self._spinner_thread: threading.Thread | None = None
        self._spinner_stop = threading.Event()
        self._spinner_lock = threading.Lock()
        self._spinner_frame = 0
        self._spinner_label = 'Thinking'
        self._prompting = threading.Event()
        self._status_visible = False
        self._status_width = 0
        self._status_drawn_columns = 0
        self._echo_saved = None
        self._word_buffer = ''
        self._thinking_streamed = False
        self._thinking_active = False
        self._status_name = ''
        self._status_metrics = None
        self._hints_shown: set[str] = set()
        self._step_frames: list[_StepFrame] = [_StepFrame(0)]
        self._turn_steps = StepCounts()
        self._turn_tokens = 0
        self._steps_printed = False

    def _compact_mode(self) -> bool:
        return verbosity_level(self._loop.config, 'tools') == 'off'

    def subruns_level(self) -> str:
        return verbosity_level(self._loop.config, 'subruns')

    def subruns_visible(self) -> bool:
        return self.subruns_level() in ('summary', 'full')

    def _frame_indent(self) -> str:
        return '  ' * (self._step_frames[-1].indent
                       if self._step_frames else 0)

    def _summary_glyph(self) -> str:
        return glyph(self._loop.config, 'summary', '~')

    def _stats_level(self) -> str:
        return verbosity_level(self._loop.config, 'stats')

    def _step_stats(self, duration: float, tokens: int) -> str:
        if self._stats_level() != 'all':
            return ''
        if tokens:
            return (f'({format_duration(duration)}, '
                    f'{format_tokens(tokens)} tokens)')
        return f'({format_duration(duration)})'

    def _flush_step(self) -> None:
        if not self._compact_mode() or not self._step_frames:
            return
        frame = self._step_frames[-1]
        text = frame.counts.render()
        if not text:
            return
        duration = max(0.0, time.monotonic() - frame.started)
        stats = self._step_stats(duration, frame.tokens)
        tail = f' {stats}' if stats else ''
        self.flush()
        self._stop_spinner()
        self._ensure_newline()
        self._emit(
            f'{self._frame_indent()}{self._summary_glyph()} {text}{tail}', DIM)
        self._steps_printed = True
        frame.counts.reset()
        frame.tokens = 0
        frame.started = time.monotonic()

    def _write(self, text, ansi=''):
        self._stop_spinner()
        if ansi:
            sys.stdout.write(f'\001{ansi}\002{text}\001\033[0m\002')
        else:
            sys.stdout.write(text)
        sys.stdout.flush()

    def _emit(self, text, ansi='', newline=True):
        self._write(text, ansi)
        if newline:
            sys.stdout.write('\n')
            sys.stdout.flush()
            self.content_newline = True

    def _ensure_newline(self):
        self._stop_spinner()
        if not self.content_newline:
            sys.stdout.write('\n')
            sys.stdout.flush()
        self.content_newline = True

    def token(self, text):
        if self._compact_mode() and str(text or '').strip():
            self._flush_step()
        if streaming_mode(self._loop.config) != 'plain':
            self._word_buffer += text
            self._flush_words()
        else:
            self._render(text)

    def _render(self, text):
        if streaming_mode(self._loop.config) == 'markdown':
            for seg, ansi in render_markdown(text, self.md_state):
                self._write(seg, ansi)
        else:
            self._write(text)
        self.content_newline = text.endswith('\n')

    def _flush_words(self):
        last = -1
        for i, ch in enumerate(self._word_buffer):
            if ch.isspace():
                last = i
        if last == -1 and len(self._word_buffer) < 120:
            return
        if last == -1:
            last = len(self._word_buffer) - 1
        self._render(self._word_buffer[:last + 1])
        self._word_buffer = self._word_buffer[last + 1:]

    def flush(self):
        if self._word_buffer:
            self._render(self._word_buffer)
            self._word_buffer = ''
        if streaming_mode(self._loop.config) == 'markdown':
            pending = flush_markdown(self.md_state)
            if pending:
                self._write(pending)
                self.content_newline = pending.endswith('\n')

    def _thinking_visible(self) -> bool:
        return reasoning_visible(
            self._loop.config,
            role=str(getattr(self._loop, 'role', '') or ''),
            sub_run=bool(getattr(self._loop, '_sub_run', False)))

    def output_visible(self, role: str = '') -> bool:
        return self.subruns_level() == 'full'

    def _output_visible(self, role: str = '') -> bool:
        return self.output_visible(role)

    def thinking_begin(self):
        self.flush()
        self._ensure_newline()
        self._thinking_streamed = False
        self._thinking_active = True
        self._start_spinner('Thinking')

    def status_begin(self, label: str, name: str = '', metrics=None,
                     prefix: str = ''):
        text = str(label or 'Working').rstrip('.').strip()
        child = (name or text).rstrip('.').strip()
        self.flush()
        if self._compact_mode():
            self._flush_step()
        self._ensure_newline()
        parent_indent = (self._step_frames[-1].indent
                         if self._step_frames else 0)
        indent = '  ' * parent_indent if self._compact_mode() else prefix
        mark = glyph(self._loop.config, 'enter', '↳')
        self._emit(f'{indent}{mark} {text}', BRIGHT_BLUE)
        self._status_name = child
        self._status_metrics = metrics
        self._step_frames.append(_StepFrame(
            parent_indent + 1, label=text, name=child,
            call_indent=parent_indent, call_name=child))
        self._start_spinner(text)

    def status_end(self, note: str = '', ok: bool = True,
                   paused: bool = False):
        self._stop_spinner()
        frame = self._step_frames[-1] if self._step_frames else None
        summary = frame.counts.render() if frame is not None else ''
        if summary:
            duration = max(0.0, time.monotonic() - frame.started)
            stats = self._step_stats(duration, frame.tokens)
            tail = f' {stats}' if stats else ''
            self.flush()
            self._ensure_newline()
            indent = '  ' * frame.indent
            self._emit(f'{indent}{self._summary_glyph()} {summary}{tail}', DIM)
        if frame is not None and len(self._step_frames) > 1:
            self._step_frames.pop()
        self._status_metrics = None
        name = (frame.call_name if frame is not None and frame.call_name
                else self._status_name)
        if paused:
            body = f'… {name}'
            color = YELLOW
        elif ok:
            mark = glyph(self._loop.config, 'done', '✓')
            body = f'{mark} Worked: {name}'
            if note:
                body += f' {note}'
            color = DIM
        else:
            mark = glyph(self._loop.config, 'error', '✗')
            body = f'{mark} {name}'
            color = RED
        indent = '  ' * (frame.call_indent if frame is not None else 0)
        self._emit(indent + body, color)
        if self._step_frames:
            self._step_frames[-1].started = time.monotonic()

    def worked(self, name: str, note: str = '', ok: bool = True):
        if self._compact_mode():
            self._flush_step()
            self.flush()
            self._ensure_newline()
            key = 'done' if ok else 'error'
            mark = glyph(self._loop.config, key, '✓' if ok else '✗')
            body = f'{mark} Worked: {name}' if ok else f'{mark} {name}'
            if note and ok:
                body += f' {note}'
            self._emit(self._frame_indent() + body, DIM if ok else RED)
            return
        self.flush()
        self._ensure_newline()
        key = 'done' if ok else 'error'
        mark = glyph(self._loop.config, key, '✓' if ok else '✗')
        body = f'{mark} Worked: {name}' if ok else f'{mark} {name}'
        if note and ok:
            body += f' {note}'
        self._emit(body, DIM if ok else RED)

    def turn_begin(self):
        self._thinking_active = False
        self._step_frames = [_StepFrame(0)]
        self._turn_steps = StepCounts()
        self._turn_tokens = 0
        self._steps_printed = False

    def turn_end(self, status: str = ''):
        self._thinking_active = False
        if self._compact_mode():
            self._flush_step()
        self._stop_spinner()
        self._step_frames = [_StepFrame(0)]
        self._turn_steps = StepCounts()
        self._turn_tokens = 0
        self._steps_printed = False

    def step_counts(self) -> dict:
        return self._turn_steps.to_dict()

    def tool_begin(self, name, category=''):
        bucket = bucket_for_tool(name, category)
        if not bucket:
            return
        frame = self._step_frames[-1] if self._step_frames else None
        if frame is not None:
            frame.counts.add(category, name=name)
        self._turn_steps.add(category, name=name)
        self._start_spinner()

    def tool_end(self, name, category='', tokens=0, ok=True,
                 duration=0.0):
        if is_separator(category):
            return
        try:
            amount = max(0, int(tokens or 0))
        except (TypeError, ValueError):
            amount = 0
        if self._step_frames:
            self._step_frames[-1].tokens += amount
        self._turn_tokens += amount
        self._start_spinner()

    def _spinner_frames(self):
        raw = glyph_map(self._loop.config).get('spinner')
        if isinstance(raw, str) and raw:
            return tuple(raw)
        return SPINNER_FRAMES

    def _status_columns(self) -> int:
        return terminal_columns()

    def _clear_status_locked(self) -> None:
        if not self._status_visible:
            return
        columns = self._status_columns()
        width = self._status_width
        rows = max(1, (width + columns - 1) // columns) if width else 1
        if rows > 1:
            sys.stdout.write(f'\033[{rows - 1}A')
        for index in range(rows):
            sys.stdout.write(f'\r{RESET}\033[K')
            if index < rows - 1:
                sys.stdout.write('\033[B')
        if rows > 1:
            sys.stdout.write(f'\033[{rows - 1}A\r')
        sys.stdout.flush()
        self._status_visible = False
        self._status_width = 0
        self._status_drawn_columns = 0

    def _draw_status_locked(self, text: str) -> None:
        columns = self._status_columns()
        if self._status_visible and columns != self._status_drawn_columns:
            self._clear_status_locked()
        line = truncate_display(
            ' '.join(str(text or '').splitlines()),
            max(1, columns - 1))
        sys.stdout.write(f'\r{RESET}\033[K{line}{RESET}')
        sys.stdout.flush()
        self._status_visible = True
        self._status_width = display_width(line)
        self._status_drawn_columns = columns

    def _disable_echo(self) -> None:
        if self._echo_saved is not None:
            return
        try:
            import termios
        except ImportError:
            return
        try:
            fd = sys.stdin.fileno()
            original = termios.tcgetattr(fd)
            updated = list(original)
            updated[3] &= ~termios.ECHO
            termios.tcsetattr(fd, termios.TCSADRAIN, updated)
            self._echo_saved = (fd, original)
        except (AttributeError, OSError, ValueError, termios.error):
            self._echo_saved = None

    def _restore_echo(self) -> None:
        saved = self._echo_saved
        self._echo_saved = None
        if saved is None:
            return
        try:
            import termios
        except ImportError:
            return
        try:
            fd, original = saved
            termios.tcsetattr(fd, termios.TCSADRAIN, original)
        except (AttributeError, OSError, ValueError, termios.error):
            pass

    def _spinner_indent(self) -> str:
        return '  ' * (self._step_frames[-1].indent
                       if self._step_frames else 0)

    def _spinner_line(self, frame: str) -> str:
        return f'{self._spinner_indent()}{frame} {self._spinner_text()}'

    def _spinner_run(self):
        while not self._spinner_stop.is_set():
            if self._prompting.is_set():
                self._spinner_stop.wait(SPINNER_INTERVAL)
                continue
            frames = self._spinner_frames()
            frame = frames[self._spinner_frame % len(frames)]
            self._spinner_frame += 1
            with self._spinner_lock:
                if self._spinner_stop.is_set():
                    break
                self._draw_status_locked(self._spinner_line(frame))
            self._spinner_stop.wait(SPINNER_INTERVAL)

    def _spinner_text(self) -> str:
        frame = self._step_frames[-1] if self._step_frames else None
        counts = StepCounts()
        if frame is not None:
            counts.merge(frame.counts)
        if self._compact_mode():
            if self._thinking_active:
                counts.thought()
            elif counts.empty() and not (frame is not None and frame.label):
                counts.thought()
        text = counts.render()
        if not text and self._compact_mode() and frame is not None and frame.label:
            text = frame.label
        if text:
            if (self._status_metrics is not None
                    and self._stats_level() in ('footer', 'all')):
                return (f'{text} '
                        f'{format_duration(self._status_metrics.elapsed())}')
            return text
        label = self._spinner_label
        if (self._status_metrics is not None
                and self._stats_level() in ('footer', 'all')):
            return (f'{label} '
                    f'{format_duration(self._status_metrics.elapsed())}')
        return label

    def _clear_spinner_line(self):
        self._stop_spinner()

    def _start_spinner(self, label: str | None = None):
        with self._spinner_lock:
            if self._spinner_thread is not None and self._spinner_thread.is_alive():
                if label:
                    self._spinner_label = label
                return
            if label:
                self._spinner_label = label
            self._spinner_stop.clear()
            self._spinner_frame = 0
            self._status_visible = False
            self._disable_echo()
            self._spinner_thread = threading.Thread(
                target=self._spinner_run, name='polyglav-spinner', daemon=True)
            self._spinner_thread.start()

    def _stop_spinner(self):
        thread = self._spinner_thread
        if thread is not None:
            self._spinner_stop.set()
            if thread is not threading.current_thread():
                thread.join(timeout=0.5)
        with self._spinner_lock:
            self._clear_status_locked()
            self._spinner_thread = None
        self._restore_echo()

    def request_begin(self, label: str = 'Waiting'):
        self.flush()
        self._start_spinner(None if self._status_metrics is not None else label)

    def interrupted(self):
        if self._compact_mode():
            self._flush_step()
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'warning', '!')
        self._emit(f'{mark} interrupted - type to steer, /continue to '
                   f'resume, /cancel to stop', DIM)

    def request_end(self):
        self._stop_spinner()

    def thinking(self, text):
        if self._compact_mode() and self._thinking_visible():
            self._flush_step()
        if not self._thinking_visible():
            return
        self.flush()
        if not self._thinking_streamed:
            self._stop_spinner()
            self._thinking_streamed = True
        self._write(text, DIM)
        self.content_newline = text.endswith('\n')

    def thinking_end(self, duration):
        with self._spinner_lock:
            self._thinking_active = False
            self.thought()
        self._stop_spinner()
        if not (self._thinking_visible() or not self._compact_mode()):
            return
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'done', '✓')
        indent = self._frame_indent() if self._compact_mode() else ''
        self._emit(f'{indent}{mark} Thought {format_duration(duration)}', DIM)
        self.content_newline = True

    def thought(self):
        if self._step_frames:
            self._step_frames[-1].counts.thought()
        self._turn_steps.thought()

    def warning(self, msg):
        indent = ''
        if self._compact_mode():
            self._flush_step()
            indent = self._frame_indent()
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'warning', '!')
        self._emit(f'{indent}{mark} {msg}', YELLOW)

    def error(self, code, msg):
        indent = ''
        if self._compact_mode():
            self._flush_step()
            indent = self._frame_indent()
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'error', '✗')
        text = f'{mark} [{code}] {msg}' if code else f'{mark} {msg}'
        self._emit(f'{indent}{text}', RED)

    def tool_call_progress(self, name, chars):
        if self._compact_mode():
            self._start_spinner(str(name))
            return
        self.flush()
        self._ensure_newline()
        self._start_spinner(str(name))

    def tool_status(self, name, value, body, prefix: str = ''):
        self._stop_spinner()
        if verbosity_level(self._loop.config, 'tools') != 'all':
            return
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'default', '*')
        self._emit(f'{prefix}{mark} {name} {value}', DIM)

    def activity(self, glyph, verb, label, body, prefix: str = ''):
        self._stop_spinner()
        if verbosity_level(self._loop.config, 'tools') != 'all':
            return
        self.flush()
        self._ensure_newline()
        if verb in ('Call', 'Delegate'):
            color = BRIGHT_BLUE
        elif glyph == '$' or verb in ('Run', 'Shell'):
            color = GREEN
        else:
            color = DIM
        self._emit(f'{prefix}{glyph} {verb} {label}', color)

    def tool_error(self, msg):
        if self._compact_mode():
            self._flush_step()
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'error', '✗')
        indent = self._frame_indent() if self._compact_mode() else ''
        self._emit(f'{indent}{mark} {msg.split(chr(10), 1)[0]}', RED)

    def tool_error_result(self, output):
        if self._compact_mode():
            self._flush_step()
        self.flush()
        self._ensure_newline()
        lines = output.splitlines()
        if not lines:
            return
        mark = glyph(self._loop.config, 'error', '✗')
        indent = self._frame_indent() if self._compact_mode() else ''
        self._emit(f'{indent}{mark} {lines[0]}', RED)

    def tool_note(self, output):
        if self._compact_mode():
            self._flush_step()
        self.flush()
        self._ensure_newline()
        lines = [l for l in output.splitlines() if l]
        if lines:
            indent = self._frame_indent() if self._compact_mode() else ''
            self._emit(f'{indent}{lines[-1]}', DIM)

    def tool_result(self, output):
        if str(output or '').strip():
            self._tool_output_hint()

    def sub_task(self, text: str):
        if not self.subruns_visible() or not str(text or '').strip():
            return
        self.flush()
        self._ensure_newline()
        self._emit(f'  task: {str(text).strip()}', DIM)

    def sub_result(self, text, role: str = ''):
        if not self.subruns_visible():
            return
        lines = []
        first = ''
        for line in str(text or '').splitlines():
            stripped = re.sub(r'^\[(?:call|delegate)[^\]]*\]\s*', '', line)
            if is_internal_verdict_line(stripped):
                continue
            if not lines:
                first = stripped
            lines.append(line)
        if not lines:
            return
        self.flush()
        self._ensure_newline()
        mark = glyph(self._loop.config, 'return', '↲')
        self._emit(f'{mark} {first}', DIM)
        for line in lines[1:]:
            self._emit(f'  {line}', DIM)

    def _tool_output_hint(self):
        session = getattr(self._loop, 'current_session', None)
        name = str(getattr(session, 'session_name', '') or '')
        key = f'tool_output:{name}'
        if key in self._hints_shown:
            return
        self._hints_shown.add(key)
        turns = getattr(session, 'turns', None) or []
        target = f' {len(turns)}' if turns else ''
        self._emit(f'/print{target} to see the full output', ITALIC_GRAY)

    def tool_refine(self, old, new):
        self.flush()
        self._ensure_newline()
        self._emit(f'  Refine query to: {new}', DIM)

    def footer(self, duration, counts, note='', status=''):
        level = self._stats_level()
        if self._compact_mode():
            self._flush_step()
        self.flush()
        self._ensure_newline()
        if status == 'paused':
            mark = '…'
            label = 'Interrupted'
            color = YELLOW
        elif status == 'error':
            mark = glyph(self._loop.config, 'error', '✗')
            label = 'Failed'
            color = RED
        elif status == 'truncated':
            mark = glyph(self._loop.config, 'warning', '!')
            label = 'Truncated'
            color = YELLOW
        elif status == 'empty':
            mark = glyph(self._loop.config, 'warning', '!')
            label = 'Empty'
            color = YELLOW
        else:
            mark = glyph(self._loop.config, 'done', '✓')
            label = 'Done'
            color = DIM
        if level == 'off':
            body = f'{mark} {label}'
        else:
            parts = [format_duration(duration)]
            total = counts.get('total')
            if total:
                parts.append(f'{format_tokens(total)} tokens')
            if level == 'all':
                speed = format_speed(counts.get('out'), duration)
                if speed:
                    parts.append(speed)
            stats = '(' + ', '.join(parts) + ')'
            body = f'{mark} {label} {stats}'
        if note:
            body += f'  {note}'
        self._emit(body, color)

    def info(self, msg):
        if self._compact_mode():
            self._flush_step()
            self.flush()
            self._ensure_newline()
            self._emit(self._frame_indent() + str(msg), DIM)
            return
        self.flush()
        self._ensure_newline()
        self._emit(msg, DIM)

    def confirm(self, name, label):
        if self._compact_mode():
            self._flush_step()
        indent = self._frame_indent() if self._compact_mode() else ''
        self.flush()
        self._ensure_newline()
        timeout = self._confirm_timeout()
        hidden = bool(self._loop.config.get('hide_confirm_input', False))
        mark = glyph(self._loop.config, 'question', '?')
        done = glyph(self._loop.config, 'done', '✓')
        question_color = ORANGE if colors_enabled() else ''
        prompt = (f'\001{question_color}\002{indent}{mark} {label} - approve? '
                  f'[Y/n] \001{RESET}\002')
        self._prompting.set()
        self._clear_spinner_line()
        try:
            while True:
                try:
                    answer = _key_input(prompt, timeout, ('y', 'n'),
                                        default='y', echo=not hidden)
                except EOFError:
                    sys.stdout.write('\n')
                    return False
                except KeyboardInterrupt:
                    sys.stdout.write('\n')
                    raise
                if answer is None:
                    self._emit(
                        f'{mark} {label} - no answer in {timeout:g}s, denied',
                        YELLOW)
                    return False
                normalized = answer.strip().lower()
                if normalized in ('', 'y', 'yes'):
                    self._emit(f'{done} approved', DIM)
                    self._start_spinner()
                    return True
                if normalized in ('n', 'no'):
                    return False
                self._emit(f'{mark} please answer y or n', YELLOW)
        finally:
            self._prompting.clear()
            if self._compact_mode() and self._step_frames:
                self._step_frames[-1].started = time.monotonic()

    def confirm_text(self, prompt, default='y'):
        timeout = self._confirm_timeout()
        try:
            answer = _key_input(prompt, timeout, ('y', 'n'),
                                default=default, echo=True)
        except (EOFError, KeyboardInterrupt):
            sys.stdout.write('\n')
            return False
        if answer is None:
            return False
        normalized = answer.strip().lower()
        if normalized == '':
            return default == 'y'
        if normalized in ('y', 'yes'):
            return True
        if normalized in ('n', 'no'):
            return False
        return False

    def secret(self, prompt):
        try:
            value = _hidden_input(prompt, 0.0, mask=True)
        except EOFError:
            sys.stdout.write('\n')
            return ''
        except KeyboardInterrupt:
            sys.stdout.write('\n')
            raise
        return str(value or '')

    def _confirm_timeout(self) -> float:
        loop = getattr(self, '_loop', None)
        config = getattr(loop, 'config', None) if loop is not None else None
        if config is None:
            return 0.0
        return max(0.0, float(config.get('confirm_timeout', 0) or 0))

    def ask(self, question, context='', options=None, origin=''):
        compact = self._compact_mode()
        if compact:
            self._flush_step()
        indent = self._frame_indent() if compact else ''
        self.flush()
        self._prompting.set()
        self._clear_spinner_line()
        self._ensure_newline()
        timeout = self._confirm_timeout()
        prefix = ''
        if origin and origin != self._loop.current_session.session_name:
            prefix = f'[{origin}] '
        options = list(options or [])
        mark = glyph(self._loop.config, 'question', '?')
        question_color = ORANGE if colors_enabled() else ''
        self._emit(f'{indent}{mark} {prefix}{question}', question_color)
        if context:
            for line in str(context).splitlines():
                self._emit(f'{indent}  {line}')
        for i, opt in enumerate(options, 1):
            suffix = '  (default)' if i == 1 else ''
            self._emit(f'{indent}  {i}) {opt}{suffix}')
        prompt = '> '
        try:
            answer = _timed_input(prompt, timeout)
        except EOFError:
            sys.stdout.write('\n')
            return None
        except KeyboardInterrupt:
            sys.stdout.write('\n')
            return None
        finally:
            self._prompting.clear()
            if compact and self._step_frames:
                self._step_frames[-1].started = time.monotonic()
        if answer is None:
            self._emit(f'{indent}{mark} no answer given', YELLOW)
            return None
        text = answer.strip()
        if not text:
            return options[0] if options else None
        selected = _select_option(text, options)
        if selected is not None:
            return selected
        return text


    def sub_ui(self, engine, role: str = '', label: str = '',
               depth: int = 0):
        return SubRunUI(self, engine, role=role, label=label, depth=depth)

class SubRunUI:
    interactive = True
    is_sub_run = True
    def __init__(self, parent, engine, role: str = '', label: str = '',
                 depth: int = 0):
        self.parent = parent
        self._loop = engine
        self.role = role
        self.label = label
        self.depth = depth
        self._prefix = '  ' * (depth + 1)
        self._at_line_start = True
        self.streamed = False
        self.content_newline = True

    def _enabled(self) -> bool:
        return self.parent.output_visible(self.role)

    def _compact(self) -> bool:
        return self.parent._compact_mode()

    def _thinking_visible(self) -> bool:
        return reasoning_visible(
            self._loop.config, role=self.role, sub_run=True)

    def _begin(self) -> None:
        if self._at_line_start:
            self.parent._stop_spinner()
            self.parent._ensure_newline()

    def _stream(self, text: str, ansi: str = '') -> None:
        if not self._enabled() or not text:
            return
        self.parent.flush()
        self._begin()
        for chunk in text.splitlines(keepends=True):
            if self._at_line_start:
                self.parent._write(self._prefix, DIM)
                self._at_line_start = False
            self.parent._write(chunk, ansi or DIM)
            if chunk.endswith('\n'):
                self._at_line_start = True
        if not text.endswith('\n'):
            self._at_line_start = False
        self.parent.content_newline = text.endswith('\n')

    def _line(self, text: str, ansi: str = DIM) -> None:
        self.parent.flush()
        self._begin()
        self.parent._emit(self._prefix + text, ansi)
        self._at_line_start = True

    def token(self, text):
        if self._enabled():
            self.streamed = True
            self._stream(text)

    def thinking(self, text):
        if self._thinking_visible():
            self.parent.flush()
            self._begin()
            self._stream(text, DIM)

    def thinking_begin(self):
        if self._compact():
            self.parent._thinking_active = True
            self.parent._start_spinner('Thinking')

    def thinking_end(self, duration):
        if self._compact():
            with self.parent._spinner_lock:
                self.parent._thinking_active = False
                self.parent.thought()
        else:
            self.parent.thought()
        self.parent._stop_spinner()
        if not (self._thinking_visible() or not self._compact()):
            return
        mark = glyph(self._loop.config, 'done', '✓')
        text = f'{mark} Thought {format_duration(duration)}'
        if self._compact():
            self.parent.flush()
            self.parent._ensure_newline()
            indent = self.parent._frame_indent()
            self.parent._emit(f'{indent}{text}', DIM)
            return
        self._line(text, DIM)

    def request_begin(self, label='Waiting'):
        self.parent.request_begin(label)

    def interrupted(self):
        self.parent.interrupted()

    def request_end(self):
        self.parent.request_end()

    def status_begin(self, label, name='', metrics=None):
        self.parent.status_begin(
            label, name=name, metrics=metrics,
            prefix='' if self._compact() else self._prefix)

    def status_end(self, note='', ok=True, paused=False):
        self.parent.status_end(note, ok=ok, paused=paused)

    def worked(self, name, note='', ok=True):
        if self._compact():
            self.parent.worked(name, note, ok=ok)
            return
        self.parent.worked(self._prefix + str(name), note, ok=ok)

    def output_visible(self, role=''):
        return self.parent.output_visible(role)

    def sub_task(self, text):
        if self.parent.subruns_visible():
            self.parent.sub_task(text)

    def sub_result(self, text, role=''):
        if self.parent.subruns_visible():
            self.parent.sub_result(text, role=role)

    def warning(self, msg):
        if self._compact():
            self.parent.warning(msg)
            return
        self._line(f'{glyph(self._loop.config, "warning", "!")} {msg}',
                   YELLOW)

    def error(self, code, msg):
        if self._compact():
            self.parent.error(code, msg)
            return
        mark = glyph(self._loop.config, 'error', '✗')
        text = f'{mark} [{code}] {msg}' if code else f'{mark} {msg}'
        self._line(text, RED)

    def tool_call_progress(self, name, chars):
        self.parent.tool_call_progress(name, chars)

    def tool_begin(self, name, category=''):
        self.parent.tool_begin(name, category)

    def tool_end(self, name, category='', tokens=0, ok=True,
                 duration=0.0):
        self.parent.tool_end(name, category, tokens, ok, duration=duration)

    def tool_status(self, name, value, body):
        self.parent.tool_status(name, str(value), body, prefix=self._prefix)

    def activity(self, glyph_value, verb, label, body):
        self.parent.activity(glyph_value, verb, label, body,
                             prefix=self._prefix)

    def tool_error(self, msg):
        self.parent.tool_error(msg)

    def tool_error_result(self, output):
        self.parent.tool_error_result(output)

    def tool_note(self, output):
        self.parent.tool_note(output)

    def tool_result(self, output):
        self.parent.tool_result(output)

    def tool_refine(self, old, new):
        self.parent.tool_refine(old, new)

    def footer(self, duration, counts, note='', status=''):
        pass

    def turn_begin(self):
        pass

    def turn_end(self, status=''):
        pass

    def step_counts(self):
        return {}

    def info(self, msg):
        if self._compact():
            self.parent.info(msg)
            return
        self._line(str(msg), DIM)

    def confirm(self, name, label):
        return False

    def confirm_text(self, prompt, default='y'):
        return False

    def secret(self, prompt):
        return ''

    def ask(self, question, context='', options=None, origin=''):
        return self.parent.ask(question, context=context, options=options,
                               origin=origin)

    def _stop_spinner(self):
        self.parent._stop_spinner()

    def _ensure_newline(self):
        self.parent._ensure_newline()
