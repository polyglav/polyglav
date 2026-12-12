import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from polyglav.config import Config
from polyglav.steps import (StepCounts, category_for_part, is_separator,
                            render_steps, turn_step_counts)
from polyglav.ui import DIM, RESET, format_duration, format_tokens, glyph_map

_render_path = Path(__file__).with_name('render.py')
_spec = importlib.util.spec_from_file_location(
    'polyglav_core_sessions_render', _render_path)
_render = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_render)
render_session = _render.render_session
render_session_tree = _render.render_session_tree
render_turn = _render.render_turn
session_to_json = _render.session_to_json
session_tree_to_json = _render.session_tree_to_json
turn_summary = _render.turn_summary
export_document = _render.export_document


def _live_session_for_run(chat, run_id):
    current = getattr(chat, 'current_run', None)
    if current is not None and current.id == run_id:
        return chat.current_session
    return None


def _target_session(chat, target):
    target = (target or '').strip()
    if not target:
        return None, 'Target not found: (empty)'
    if target.lower().startswith(('session:', 'sub:')):
        name = target.split(':', 1)[1].strip()
        session = chat.sessions.read(name)
        return (session, '') if session is not None else _target_error(target)
    explicit = target.startswith('#')
    token = target[1:] if explicit else target
    run = chat.runs.get(int(token)) if token.isdigit() else None
    if run is None and explicit:
        run = chat.runs.find_by_session_id(token)
    if run is not None:
        session = _live_session_for_run(chat, run.id) or \
            chat.sessions.read(run.session)
        return (session, '') if session is not None else _target_error(target)
    if explicit:
        session = chat.sessions.find_by_session_id(token)
        return (session, '') if session is not None else _target_error(target)
    for run in chat.runs.runs():
        if run.role != target and run.session != target:
            continue
        session = chat.sessions.read(run.session)
        return (session, '') if session is not None else _target_error(target)
    session = chat.sessions.read(target)
    return (session, '') if session is not None else _target_error(target)


def _target_error(target):
    return None, f'Target not found: {target}'


def _tree_nodes(chat, session):
    nodes = chat.sessions.tree(session.session_name)
    if nodes:
        return nodes
    out = []
    seen = set()
    names = chat.sessions.list()

    def walk(item, depth):
        if item.session_name in seen:
            return
        seen.add(item.session_name)
        out.append((depth, item))
        children = list(item.sub_sessions or [])
        for turn in item.turns or []:
            for part in turn.get('parts') or []:
                for name in part.get('sub_sessions') or []:
                    if name not in children:
                        children.append(name)
        for name in names:
            if name in children or name in seen:
                continue
            child = chat.sessions.read(name)
            if child is not None and child.parent_id == item.session_name:
                children.append(name)
        for name in children:
            child = chat.sessions.read(name)
            if child is not None:
                walk(child, depth + 1)

    walk(session, 0)
    return out


HISTORY_DEFAULT_LIMIT = 10
HISTORY_USAGE = ('Usage: /history [N|N-O|-O|N-|all] '
                 '[session:<name>|sub:<name> ...] [--thoughts [all]] '
                 '[--tree] [--calls] [--parts [--full]]')


def _parse_history(arg):
    import shlex
    thoughts: bool | str = False
    session_target = ''
    tree = False
    calls = False
    parts = False
    full = False
    positional: list[str] = []
    tokens = shlex.split(arg)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == '--thoughts':
            thoughts = True
            if i + 1 < len(tokens) and tokens[i + 1] == 'all':
                thoughts = 'all'
                i += 2
                continue
            i += 1
        elif tok == '--tree':
            tree = True
            i += 1
        elif tok == '--calls':
            calls = True
            i += 1
        elif tok == '--parts':
            parts = True
            i += 1
        elif tok == '--full':
            full = True
            i += 1
        else:
            positional.append(tok)
            i += 1
    if len(positional) > 2:
        return '', '', None, False, False, False, False, HISTORY_USAGE
    if positional and positional[0].lower().startswith(('session:', 'sub:')):
        session_target = positional[0].split(':', 1)[1].strip()
        if not session_target:
            return '', '', None, False, False, False, False, HISTORY_USAGE
        spec = positional[1] if len(positional) > 1 else ''
    else:
        spec = positional[0] if positional else ''
        if len(positional) > 1:
            return '', '', None, False, False, False, False, HISTORY_USAGE
    return spec, session_target, thoughts, tree, calls, parts, full, ''


PRINT_USAGE = ('Usage: /print [N|N-O|-O|N-|all|N.M|N:M] '
               '[session:<name>|sub:<name>|#<run>|<name>] '
               '[--full] [--tree] [--calls]')


def _looks_turn_spec(token):
    text = str(token or '').lstrip('#')
    if not text:
        return False
    if text == 'all':
        return True
    if text.startswith('-') and text[1:].isdigit():
        return True
    if text.endswith('-') and text[:-1].isdigit():
        return True
    pieces = text.replace(':', '.').replace('-', '.').split('.')
    return bool(pieces) and all(piece.isdigit() for piece in pieces if piece)


def _parse_print(arg, chat=None):
    spec = ''
    session_target = ''
    full = False
    tree = False
    calls = False
    positional: list[str] = []
    import shlex
    tokens = shlex.split(arg)
    for tok in tokens:
        if tok == '--full':
            full = True
        elif tok == '--tree':
            tree = True
        elif tok == '--calls':
            calls = True
        else:
            positional.append(tok)
    if len(positional) > 2:
        return None, None, None, False, False, PRINT_USAGE
    target_token = ''
    if len(positional) == 2:
        first = positional[0]
        if _looks_turn_spec(first):
            return None, None, None, False, False, PRINT_USAGE
        target_token, spec = positional
    elif len(positional) == 1:
        token = positional[0]
        lower = token.lower()
        if lower.startswith(('session:', 'sub:')):
            target_token = token
        elif _looks_turn_spec(token):
            spec = token
        elif chat is not None and chat.sessions.read(token) is not None:
            target_token = token
        else:
            spec = token
    if target_token:
        if target_token.lower().startswith(('session:', 'sub:')):
            session_target = target_token.split(':', 1)[1].strip()
            if not session_target:
                return None, None, None, False, False, PRINT_USAGE
        else:
            session_target = target_token.strip()
    if not spec and not tree:
        return None, None, None, False, False, PRINT_USAGE
    return spec, full, session_target, tree, calls, ''


def _turn_indices(spec, total):
    if not spec:
        return [], ''
    text = spec[1:] if spec.startswith('#') else spec
    if text == 'all':
        return list(range(1, total + 1)), ''
    if '.' in text and not text.startswith('-') and not text.endswith('-'):
        n, _, rest = text.partition('.')
        if n.isdigit() and rest.isdigit():
            return [int(n)], ''
        return [], f'Invalid turn: {spec}'
    if text.startswith('-') and text[1:].isdigit():
        count = int(text[1:])
        if count <= 0:
            return [], f'Invalid range: {spec}'
        start = max(1, total - count + 1)
        return list(range(start, total + 1)), ''
    if text.endswith('-') and text[:-1].isdigit():
        start = int(text[:-1])
        if start <= 0 or start > total:
            return [], f'Turn out of range: {spec}'
        return list(range(start, total + 1)), ''
    if '-' in text:
        left, _, right = text.partition('-')
        if left.isdigit() and right.isdigit():
            start, end = int(left), int(right)
            if start <= 0 or end < start or start > total:
                return [], f'Turn out of range: {spec}'
            return list(range(start, min(end, total) + 1)), ''
        return [], f'Invalid range: {spec}'
    if text.isdigit():
        n = int(text)
        if n <= 0 or n > total:
            return [], f'Turn out of range: {spec}'
        return [n], ''
    return [], f'Invalid turn: {spec}'


def _parse_turn_ref(spec):
    token = spec[1:] if spec.startswith('#') else spec
    pieces = token.split('.', 1)
    n_str = pieces[0]
    m_str = pieces[1] if len(pieces) > 1 else ''
    if not n_str.isdigit() or int(n_str) <= 0:
        return None, None, f'Invalid turn: {spec}'
    m = None
    if m_str:
        if not m_str.isdigit() or int(m_str) <= 0:
            return None, None, f'Invalid part: {spec}'
        m = int(m_str)
    return int(n_str), m, ''


def _parse_call_ref(spec):
    token = spec[1:] if spec.startswith('#') else spec
    left, sep, right = token.partition(':')
    if not sep or not left.isdigit() or not right.isdigit():
        return None, None, f'Invalid call: {spec}'
    turn, call = int(left), int(right)
    if turn <= 0 or call <= 0:
        return None, None, f'Invalid call: {spec}'
    return turn, call, ''


def _parse_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _clip_text(text, limit):
    value = ' '.join(str(text or '').split())
    if len(value) <= limit:
        return value
    return value[:limit - 3].rstrip() + '...'


def _part_tokens(part):
    value = part.get('result_tokens')
    if isinstance(value, int) and value > 0:
        return value
    text = ''
    if part.get('type') in ('text', 'thinking'):
        text = str(part.get('text') or '')
    else:
        text = str(part.get('output') or '')
    return max(1, len(text) // 4) if text else 0


def _segment_stats(parts):
    tokens = sum(_part_tokens(part) for part in parts)
    first = None
    last = None
    for part in parts:
        stamp = _parse_timestamp(part.get('timestamp'))
        if stamp is None:
            continue
        if first is None:
            first = stamp
        duration = part.get('duration')
        try:
            duration = max(0.0, float(duration or 0))
        except (TypeError, ValueError):
            duration = 0.0
        end = stamp + timedelta(seconds=duration) if duration else stamp
        if last is None or end > last:
            last = end
    duration = 0.0
    if first is not None and last is not None:
        duration = max(0.0, (last - first).total_seconds())
    return duration, tokens


def _summary_line(counts, duration, tokens, indent='', mark='~'):
    text = render_steps(counts)
    if not text:
        return ''
    if tokens:
        stats = f'({format_duration(duration)}, {format_tokens(tokens)} tokens)'
    else:
        stats = f'({format_duration(duration)})'
    return f'{indent}{mark} {text} {stats}'


def _part_label(chat, part):
    name = str(part.get('name') or '?')
    registry = getattr(chat, '_tool_registry', None)
    if registry is not None:
        try:
            activity = registry.activity(
                name, part.get('input') or {}, glyphs=glyph_map(chat.config))
        except Exception:
            activity = None
        if activity is not None:
            mark, verb, label, _ = activity
            return f'{mark} {verb} {label}'
    data = part.get('input') or {}
    if name == 'call':
        return f'↳ Call {data.get("target") or data.get("task") or ""}'.rstrip()
    if name == 'delegate':
        return '↳ Delegate'
    if name == 'ask':
        return '? Ask'
    return name


def _call_line(chat, part, index):
    label = _part_label(chat, part)
    status = 'error' if part.get('is_error') else 'ok'
    pieces = [f'{label}  #{index}', status]
    duration = part.get('duration')
    if duration is not None:
        try:
            pieces.append(format_duration(duration))
        except (TypeError, ValueError):
            pass
    tokens = part.get('result_tokens')
    if isinstance(tokens, int) and tokens > 0:
        pieces.append(f'{format_tokens(tokens)} tok')
    subs = [str(name) for name in (part.get('sub_sessions') or []) if name]
    if subs:
        pieces.append('-> ' + ', '.join(subs))
    return '  '.join(pieces)


def _ask_line(part):
    data = part.get('input') or {}
    question = _clip_text(data.get('question') or part.get('name') or '?', 80)
    answer = _clip_text(part.get('output') or '', 60)
    status = 'error' if part.get('is_error') else ''
    tail = f'  -> {answer}' if answer else ''
    if status:
        tail += f'  ({status})'
    return f'? {question}{tail}'


def _child_lines(chat, part, indent, parts_mode, thoughts, seen, full=False,
                 resolve=None):
    lines = []
    for name in part.get('sub_sessions') or []:
        child = chat.sessions.read(str(name))
        if child is None:
            continue
        role = f' [{child.role}]' if child.role else ''
        lines.append(f'{indent}{child.session_name}{role}')
        lines.extend(_history_calls(
            chat, child, child.turns, parts_mode=parts_mode,
            thoughts=thoughts, indent=indent + '  ', recurse=True,
            seen=seen, full=full, resolve=resolve))
    return lines


def _detailed_parts(chat, turn, indent, thoughts, recurse, seen, full=False,
                    resolve=None):
    lines = []
    index_base = turn.get('index', 0)
    for number, part in enumerate(turn.get('parts') or [], 1):
        kind = part.get('type')
        rendered = _render._part_lines(
            part, full, 0 if full else 4000, resolve,
            index=f'{index_base}.{number}')
        for line in rendered:
            lines.append(indent + line)
        if (kind == 'tool' and recurse
                and str(part.get('name') or '') in ('call', 'delegate')):
            lines.extend(_child_lines(
                chat, part, indent + '  ', True, thoughts, seen, full=full,
                resolve=resolve))
    return lines


def _compact_parts(chat, turn, indent, recurse, seen, thoughts=False):
    lines = []
    segment = []
    counts = StepCounts()

    def flush():
        nonlocal segment, counts
        if counts.render():
            duration, tokens = _segment_stats(segment)
            lines.append(_summary_line(
                counts.to_dict(), duration, tokens, indent,
                glyph_map(chat.config).get('summary', '~')))
        segment = []
        counts = StepCounts()

    for number, part in enumerate(turn.get('parts') or [], 1):
        kind = part.get('type')
        name = str(part.get('name') or '')
        if kind == 'tool' and name in ('call', 'delegate'):
            flush()
            lines.append(indent + _call_line(
                chat, part, f'{turn.get("index", 0)}.{number}'))
            if recurse:
                lines.extend(_child_lines(
                    chat, part, indent + '  ', False, thoughts, seen))
        elif kind == 'tool' and name == 'ask':
            flush()
            lines.append(indent + _ask_line(part))
        elif kind == 'thinking' and thoughts:
            text = _clip_text(part.get('text') or '', 100)
            if text:
                flush()
                lines.append(f'{indent}{DIM}✓ Thought: {text}{RESET}')
        elif kind == 'tool':
            category = category_for_part(part)
            if is_separator(category):
                continue
            counts.add(category, name=name)
            segment.append(part)
        elif kind in ('text', 'thinking'):
            segment.append(part)
    flush()
    return lines


def _history_calls(chat, session, turns, parts_mode=False, thoughts=False,
                   indent='', recurse=True, seen=None, full=False,
                   resolve=None):
    if seen is None:
        seen = set()
    if session.session_name in seen:
        return []
    seen.add(session.session_name)
    lines = []
    for turn in turns:
        lines.append(indent + _render._turn_line(turn))
        if parts_mode:
            lines.extend(_detailed_parts(
                chat, turn, indent + '  ', thoughts, recurse, seen,
                full=full, resolve=resolve))
        else:
            lines.extend(_compact_parts(
                chat, turn, indent + '  ', recurse, seen, thoughts))
    return lines


def _render_calls(turn, full, cap, resolve):
    index_base = turn.get('index', 0)
    lines = [_render._turn_header(turn)]
    for number, part in enumerate(turn.get('parts') or [], 1):
        if part.get('type') != 'tool':
            continue
        lines.append('')
        lines.extend(_render._part_lines(
            part, full, cap, resolve, index=f'{index_base}.{number}'))
    return '\n'.join(lines)



def register_commands(commands):
    registry = commands
    chat = commands.chat_loop

    @registry.register('sessions', description='List or manage saved sessions', subcommands=[
        ('list', 'List saved sessions'),
        ('preview', 'Show a structural preview of a session'),
        ('delete', 'Delete a session'),
        ('prune', 'Delete sessions older than N days'),
        ('export', 'Export a session to Markdown or JSON'),
        ('import', 'Import a session from a JSON export'),
    ])
    def sessions_cmd(arg=''):
        parts = arg.strip().split(maxsplit=2)
        action = parts[0] if parts else ''

        if not action or action == 'list':
            sessions = [s for s in chat.sessions.list()
                        if not s.startswith('sub_')]
            if sessions:
                current = chat.sessions.current.session_name if chat.sessions.current else ''
                for s in sessions:
                    marker = '  <-- current' if s == current else ''
                    print(f'  {s}{marker}')
            else:
                print('  No sessions found')
            return
        if action == 'preview':
            name = parts[1] if len(parts) > 1 else ''
            if not name:
                print('Usage: /sessions preview <name>')
                return
            s = chat.preview_session(name)
            if s is None:
                print(f'Session not found: {name}')
        elif action == 'delete':
            name = parts[1] if len(parts) > 1 else ''
            if not name:
                print('Usage: /sessions delete <name>')
                return
            if chat.sessions.delete(name):
                print(f'Deleted session: {name}')
            else:
                print(f'Session not found: {name}')
        elif action == 'prune':
            tokens = arg.strip().split()[1:]
            days = ''
            dry_run = '--dry-run' in tokens
            skip_next = False
            for index, token in enumerate(tokens):
                if skip_next:
                    skip_next = False
                    continue
                if token == '--older-than':
                    days = tokens[index + 1] if index + 1 < len(tokens) else ''
                    skip_next = True
                elif token.startswith('--older-than='):
                    days = token.split('=', 1)[1]
                elif not token.startswith('-'):
                    days = token
            if not days:
                print('Usage: /sessions prune --older-than <days> [--dry-run]')
                return
            try:
                result = chat.sessions.prune(int(days), dry_run=dry_run)
            except ValueError:
                print('Usage: /sessions prune --older-than <days> [--dry-run]')
                return
            verb = 'Would delete' if dry_run else 'Deleted'
            print(f'{verb} {result["removed"]} session(s) older than '
                  f'{result["older_than_days"]} day(s), '
                  f'{result["bytes"]} bytes')
            for name in result['sessions']:
                print(f'  {name}')
            if result['removed'] and not dry_run:
                print('Removed: session files, tool logs, and summaries')
        elif action == 'export':
            tree = '--tree' in arg.split()
            tokens = [t for t in arg.strip().split()[1:]
                      if t not in ('--json', '--tree')]
            as_json = '--json' in arg.split()
            name = tokens[0] if tokens else ''
            out = tokens[1] if len(tokens) > 1 else ''
            if not name:
                print('Usage: /sessions export <name> [out] [--json] [--tree]')
                return
            s = chat.sessions.read(name)
            if s is None:
                print(f'Session not found: {name}')
                return
            ext = '.json' if as_json else '.md'
            if tree:
                nodes = chat.sessions.tree(name)
                content = (session_tree_to_json(nodes) if as_json
                           else render_session_tree(nodes))
                default = f'{name}_tree{ext}'
            else:
                content = session_to_json(s) if as_json else render_session(s)
                default = f'{name}{ext}'
            if out == '-':
                sys.stdout.write(content)
                return
            if out:
                path = Path(out)
            else:
                path = (chat.sessions.sessions_dir.parent / 'exports'
                        / default)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            print(f'Exported session: {name} -> {path}')
        elif action == 'import':
            tokens = [t for t in arg.strip().split()[1:] if t != '--force']
            force = '--force' in arg.split()
            file = tokens[0] if tokens else ''
            name = tokens[1] if len(tokens) > 1 else ''
            if not file:
                print('Usage: /sessions import <file> [name] [--force]')
                return
            try:
                data = json.loads(Path(file).read_text())
            except (OSError, json.JSONDecodeError) as e:
                print(f'Cannot read session file: {e}')
                return
            try:
                s = chat.sessions.import_document(data, name=name,
                                                  force=force)
            except ValueError as e:
                print(str(e))
                return
            print(f'Imported session: {s.session_name}')
        else:
            print('Usage: /sessions [list|preview|delete|export|import]')

    @registry.register('history',
                       description='List the session turns as a numbered index '
                                   '(/history [N|N-O|-O|N-|all] '
                                   '[session:<name>|sub:<name> ...] '
                                   '[--thoughts [all]] [--tree] [--calls] '
                                   '[--parts [--full]])')
    def history_cmd(arg=''):
        spec, session_target, thoughts, tree, calls, parts, full, error = \
            _parse_history(arg)
        if error:
            print(error)
            return
        session = chat.current_session
        if session_target:
            session, error = _target_session(chat, session_target)
            if session is None:
                print(error)
                return
        resolve = getattr(chat, 'resolve_tool_ref', None)

        def shown_turns(turns):
            if not spec:
                return turns[-HISTORY_DEFAULT_LIMIT:] if len(turns) > HISTORY_DEFAULT_LIMIT else turns
            indices, err = _turn_indices(spec, len(turns))
            if err:
                return err
            wanted = set(indices)
            return [t for t in turns if t.get('index') in wanted]

        if calls or parts:
            if tree:
                nodes = _tree_nodes(chat, session)
                for depth, item in nodes:
                    role = f' [{item.role}]' if item.role else ''
                    print(f'{"  " * depth}{item.session_name} - '
                          f'{len(item.turns)} turns{role}')
                    shown = shown_turns(item.turns)
                    if isinstance(shown, str):
                        print(shown)
                        continue
                    for line in _history_calls(
                            chat, item, shown, parts_mode=parts,
                            thoughts=bool(thoughts), indent='  ' * (depth + 1),
                            recurse=False, full=full, resolve=resolve):
                        print(line)
                return
            shown = shown_turns(session.turns or [])
            if isinstance(shown, str):
                print(shown)
                return
            for line in _history_calls(
                    chat, session, shown, parts_mode=parts,
                    thoughts=bool(thoughts), recurse=True, full=full,
                    resolve=resolve):
                print(line)
            print('/print <n>.<part> reprints a call, /print all prints every turn')
            return

        if tree:
            for depth, item in _tree_nodes(chat, session):
                role = f' [{item.role}]' if item.role else ''
                print(f'{"  " * depth}{item.session_name} - '
                      f'{len(item.turns)} turns{role}')
                shown = shown_turns(item.turns)
                if isinstance(shown, str):
                    print(shown)
                    continue
                for turn in shown:
                    print(f'{"  " * (depth + 1)}'
                          f'{turn_summary(turn, thoughts=thoughts)}')
            return
        turns = session.turns or []
        shown = shown_turns(turns)
        if isinstance(shown, str):
            print(shown)
            return
        role = f' [{session.role}]' if session.role else ''
        session_id = f' [{session.session_id}]' if session.session_id else ''
        print(f'{session.session_name} - {len(turns)} turns{role}{session_id}')
        for turn in shown:
            print(turn_summary(turn, thoughts=thoughts))
        print('/print <n> reprints a turn')

    @registry.register('print',
                       description='Reprint turns - /print [N|N-O|-O|N-|all|N.M|N:M] '
                                   '[session:<name>|sub:<name>|#<run>] '
                                   '[--full] [--tree] [--calls]')
    def print_cmd(arg=''):
        spec, full, session_target, tree, calls, error = _parse_print(arg, chat)
        if error:
            print(error)
            return
        session = chat.current_session
        if session_target:
            session, error = _target_session(chat, session_target)
            if session is None:
                print(error)
                return
        cap = 4000
        resolve = getattr(chat, 'resolve_tool_ref', None)
        if tree:
            for depth, item in _tree_nodes(chat, session):
                print(f'\n# Session: {item.session_name} '
                      f'({item.role or "root"})')
                for turn in item.turns:
                    if calls:
                        print(_render_calls(turn, full, cap, resolve))
                    else:
                        print(render_turn(turn, full=full, cap=cap,
                                          resolve=resolve))
                    print()
            return
        turns_list = session.turns or []
        if ':' in spec and not spec.startswith('-') and not spec.endswith('-'):
            n, call, error = _parse_call_ref(spec)
            if error:
                print(error)
                return
            turn = next((t for t in turns_list if t.get('index') == n), None)
            if turn is None:
                print(f'Turn not found: {n}')
                return
            tools = [index for index, part in enumerate(turn.get('parts') or [], 1)
                     if part.get('type') == 'tool']
            if call > len(tools):
                print(f'Turn {n} has no call {call} (1-{len(tools)})')
                return
            print(render_turn(turn, part=tools[call - 1], full=full, cap=cap,
                              resolve=resolve))
            return
        if '.' in spec and not spec.startswith('-') and not spec.endswith('-'):
            n, m, error = _parse_turn_ref(spec)
            if error:
                print(error)
                return
            turn = next((t for t in turns_list if t.get('index') == n), None)
            if turn is None:
                print(f'Turn not found: {n}')
                return
            parts = turn.get('parts') or []
            if m is not None and m > len(parts):
                print(f'Turn {n} has no part {m} (1-{len(parts)})')
                return
            print(render_turn(turn, part=m, full=full, cap=cap,
                              resolve=resolve))
            return
        indices, error = _turn_indices(spec, len(turns_list))
        if error:
            print(error)
            return
        for n in indices:
            turn = next((t for t in turns_list if t.get('index') == n), None)
            if turn is None:
                print(f'Turn not found: {n}')
                continue
            if calls:
                print(_render_calls(turn, full, cap, resolve))
            else:
                print(render_turn(turn, full=full, cap=cap, resolve=resolve))
            print()


def cmd_export(args) -> int:
    from polyglav.sessions.manager import SessionManager
    config = Config(path=getattr(args, 'path', None))
    sessions = SessionManager(config.local_path.parent / 'sessions')
    session = sessions.read(args.name)
    if session is None:
        print(f'Session not found: {args.name}', file=sys.stderr)
        return 1
    ext = '.json' if getattr(args, 'json', False) else '.md'
    if getattr(args, 'tree', False):
        nodes = sessions.tree(args.name)
        content = (session_tree_to_json(nodes)
                   if getattr(args, 'json', False)
                   else render_session_tree(nodes))
        default = f'{args.name}_tree{ext}'
    else:
        content = (session_to_json(session)
                   if getattr(args, 'json', False)
                   else render_session(session))
        default = f'{args.name}{ext}'
    out = getattr(args, 'out', None)
    if out == '-':
        sys.stdout.write(content)
        return 0
    if out:
        path = Path(out)
    else:
        path = sessions.sessions_dir.parent / 'exports' / default
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    print(f'Exported session: {args.name} -> {path}')
    return 0


def cmd_import(args) -> int:
    from polyglav.sessions.manager import SessionManager
    config = Config(path=getattr(args, 'path', None))
    sessions = SessionManager(config.local_path.parent / 'sessions')
    path = Path(args.file)
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        print(f'Cannot read session file: {e}', file=sys.stderr)
        return 1
    try:
        session = sessions.import_document(
            data, name=getattr(args, 'name', '') or '',
            force=getattr(args, 'force', False))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f'Imported session: {path} -> {session.session_name}')
    return 0


def cmd_prune(args) -> int:
    from polyglav.sessions.manager import SessionManager
    config = Config(path=getattr(args, 'path', None))
    sessions = SessionManager(config.local_path.parent / 'sessions')
    dry_run = bool(getattr(args, 'dry_run', False)) or not bool(getattr(args, 'yes', False))
    try:
        result = sessions.prune(int(args.older_than), dry_run=dry_run)
    except ValueError:
        print('--older-than must be an integer number of days', file=sys.stderr)
        return 1
    verb = 'Would delete' if dry_run else 'Deleted'
    print(f'{verb} {result["removed"]} session(s) older than '
          f'{result["older_than_days"]} day(s), {result["bytes"]} bytes')
    for name in result['sessions']:
        print(f'  {name}')
    if dry_run and result['removed']:
        print('Re-run with --yes to delete them')
    return 0


def _run_export(args):
    return cmd_export(args)


def _run_import(args):
    return cmd_import(args)


def _run_prune(args):
    return cmd_prune(args)


def register_cli(cli):
    import argparse
    p = cli.add_parser('export', help='Export a saved session to Markdown or JSON')
    p.add_argument('name', help='Session name to export')
    p.add_argument('--out', help='Output file (default: .polyglav/exports/<name>.md, - for stdout)')
    p.add_argument('--json', action='store_true',
                   help='Export as JSON (default: .polyglav/exports/<name>.json)')
    p.add_argument('--tree', action='store_true',
                   help='Include sub-runs in the export')
    p.add_argument('--path', default=argparse.SUPPRESS,
                   help='Project path (default: current directory)')
    p.set_defaults(func=_run_export)
    p = cli.add_parser('import', help='Import a session from a JSON export')
    p.add_argument('file', help='JSON export to import')
    p.add_argument('--name',
                   help="Session name to import as (default: the file's session name, or a fresh ses_ name)")
    p.add_argument('--force', action='store_true',
                   help='Overwrite an existing session with that name')
    p.add_argument('--path', default=argparse.SUPPRESS,
                   help='Project path (default: current directory)')
    p.set_defaults(func=_run_import)
    p = cli.add_parser('prune',
                       help='Delete sessions older than N days')
    p.add_argument('--older-than', type=int, required=True,
                   help='Delete sessions not updated in this many days')
    p.add_argument('--dry-run', action='store_true',
                   help='List what would be deleted')
    p.add_argument('--yes', action='store_true',
                   help='Delete without the dry run')
    p.add_argument('--path', default=argparse.SUPPRESS,
                   help='Project path (default: current directory)')
    p.set_defaults(func=_run_prune)
