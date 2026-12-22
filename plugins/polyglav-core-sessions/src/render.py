from __future__ import annotations

import json
from datetime import datetime

from polyglav.sessions.manager import Session
from polyglav.steps import render_steps, turn_step_counts
from polyglav.ui import format_duration

SUMMARY_PROMPT_CHARS = 80
THOUGHTS_CHARS = 100
PRINT_CAP = 4000
DIM = '\033[90m'
RESET = '\033[0m'


def prompt_origin(part: dict) -> str:
    origin = str(part.get('origin') or '').strip()
    if not origin or origin == 'user':
        return 'User'
    return origin[:1].upper() + origin[1:]


def turn_summary(turn: dict, thoughts: bool | str = False) -> str:
    lines = [_turn_line(turn)]
    if thoughts:
        lines.extend(_thought_lines(turn, full=(thoughts == 'all')))
    return '\n'.join(lines)


def render_turn(turn: dict, part=None, full: bool = False,
                cap: int = PRINT_CAP, resolve=None) -> str:
    parts = turn.get('parts') or []
    if part is not None:
        index = part - 1
        if index < 0 or index >= len(parts):
            return ''
        return '\n'.join(_part_lines(parts[index], full, cap, resolve,
                                     index=f'{turn.get("index", 0)}.{part}'))
    lines = [_turn_header(turn), *_turn_meta(turn)]
    for number, p in enumerate(parts, 1):
        lines.append('')
        lines.extend(_part_lines(
            p, full, cap, resolve,
            index=f'{turn.get("index", 0)}.{number}'))
    return '\n'.join(lines)


def export_document(session: Session) -> dict:
    info = {
        'session_name': session.session_name,
        'session_id': session.session_id,
        'role': session.role,
        'mode': session.mode,
        'plan': session.plan,
        'version': session.version,
        'created_at': session.created_at,
        'updated_at': session.updated_at,
        'parent_id': session.parent_id,
        'sub_sessions': session.sub_sessions,
        'title': session.derived_title(),
        'outcome': session.derived_outcome(),
        'idle_at': session.derived_idle_at(),
    }
    return {
        'info': info,
        'turns': session.to_dict().get('turns', []),
        'errors': session.errors,
        'permissions': session.permissions,
    }


def session_to_json(session: Session) -> str:
    return json.dumps(export_document(session), indent=2) + '\n'


def render_session_tree(sessions: list[tuple[int, Session]]) -> str:
    blocks = [render_session(session) for _, session in sessions]
    return '\n\n---\n\n'.join(blocks)


def session_tree_to_json(sessions: list[tuple[int, Session]]) -> str:
    return json.dumps(
        {'sessions': [export_document(session) for _, session in sessions]},
        indent=2) + '\n'


def render_session(session: Session) -> str:
    lines = [
        f'# Session: {session.session_name}',
        '',
        f'- Created: {session.created_at}',
        f'- Updated: {session.updated_at}',
        f'- Session id: {session.session_id or "-"}',
        f'- Role: {session.role or "-"}',
        f'- Mode: {session.mode or "-"}',
        f'- Plan: {session.plan or "-"}',
        f'- Version: {session.version or "-"}',
        f'- Turns: {len(session.turns)}',
        f'- Outcome: {session.derived_outcome()}',
        '',
        '---',
        '',
    ]
    for turn in session.turns:
        for part in turn.get('parts') or []:
            block = _render_part(part, turn)
            if not block:
                continue
            lines.extend(block)
            lines.append('')
    if session.errors:
        lines.extend(_render_errors(session.errors))
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def _render_part(part: dict, turn: dict) -> list[str]:
    kind = part.get('type')
    ts = part.get('timestamp', '')
    if kind == 'user':
        return [f'### {prompt_origin(part)} - {ts}', '',
                str(part.get('text') or '')]
    if kind == 'text':
        return _render_text(part, turn, ts)
    if kind == 'thinking':
        return [
            f'### Thinking - {ts}',
            '',
            *_blockquote(str(part.get('text') or '')),
        ]
    if kind == 'tool':
        return _render_tool(part, ts)
    if kind == 'attachment':
        name = part.get('name', 'file')
        mime = part.get('mime', 'application/octet-stream')
        size = part.get('size', 0)
        path = part.get('path', '')
        return [
            f'### Attachment: {name} - {ts}',
            '',
            f'*{mime}, {size} bytes - `{path}`*',
        ]
    if kind == 'command':
        return _render_command(part, ts)
    if kind == 'system':
        return [
            f'### System - {ts}',
            '',
            *_blockquote(str(part.get('text') or '')),
        ]
    return []


def _render_text(part: dict, turn: dict, ts: str) -> list[str]:
    lines = [f'### Assistant - {ts}', '']
    meta_parts: list[str] = []
    provider = turn.get('provider')
    model = turn.get('model')
    if provider or model:
        meta_parts.append(':'.join(p for p in (provider, model) if p))
    duration = _duration(turn)
    if duration is not None:
        meta_parts.append(format_duration(duration))
    if meta_parts:
        lines.append('*' + ' · '.join(meta_parts) + '*')
        lines.append('')
    content = part.get('text')
    if content:
        lines.append(str(content))
    citations = part.get('citations') or []
    if citations:
        lines.append('')
        for citation in citations:
            url = str(citation.get('url') or '').strip()
            title = str(citation.get('title') or '').strip()
            if not url:
                continue
            lines.append(f'- [{title or url}]({url})')
    return lines


def _render_tool(part: dict, ts: str) -> list[str]:
    name = part.get('name', '?')
    lines = [f'### Tool: {name} - {ts}', '']
    if part.get('input') is not None:
        lines.extend([
            f'**Tool call: {name}**',
            '',
            _fence(json.dumps(part['input']), 'json'),
            '',
        ])
    analysis = part.get('analysis')
    if analysis:
        lines.append(f'> _Analysis: {analysis}_')
        lines.append('')
    lines.append(_fence(str(part.get('output') or ''), 'text'))
    return lines


def _render_command(part: dict, ts: str) -> list[str]:
    lines = [f'### Command - {ts}', '']
    command = part.get('text')
    if command:
        lines.append(f'`{command}`')
    summary = part.get('summary')
    if summary:
        lines.extend([
            '',
            'Earlier conversation (summarized):',
            '',
            *_blockquote(str(summary)),
        ])
    compact_from = part.get('compact_from')
    if compact_from is not None:
        lines.append('')
        lines.append(f'Provider context trimmed at turn {compact_from}.')
    return lines


def _usage_text(usage: dict | None) -> str:
    usage = usage or {}
    prompt = usage.get('prompt_tokens') or 0
    completion = usage.get('completion_tokens') or 0
    total = usage.get('total_tokens') or (prompt + completion)
    if not total:
        return ''
    return f'{int(prompt):,} in / {int(completion):,} out / {int(total):,} total'


def _turn_line(turn: dict) -> str:
    index = turn.get('index', 0)
    status = turn.get('status', '')
    duration = _duration(turn)
    duration_str = (format_duration(duration)
                    if duration is not None else '-')
    steps = render_steps(turn_step_counts(turn))
    if not steps:
        count = _turn_tool_count(turn)
        steps = f'{count} tool' + ('' if count == 1 else 's')
    usage_text = _usage_text(turn.get('usage'))
    tokens = f'  {usage_text}' if usage_text else ''
    prompt = _clip(_turn_prompt(turn), SUMMARY_PROMPT_CHARS)
    return f'#{index}  [{status}]  {duration_str}  {steps}{tokens}  {prompt}'


def _turn_prompt(turn: dict) -> str:
    parts = turn.get('parts') or []
    for kind in ('user', 'command'):
        for part in parts:
            if part.get('type') == kind:
                text = _first_line(str(part.get('text') or ''))
                if text:
                    return text
    return '(no prompt)'


def _turn_tool_count(turn: dict) -> int:
    return sum(1 for p in (turn.get('parts') or [])
               if p.get('type') == 'tool')


def _thought_lines(turn: dict, full: bool) -> list[str]:
    lines: list[str] = []
    for part in turn.get('parts') or []:
        if part.get('type') != 'thinking':
            continue
        text = str(part.get('text') or '')
        if not text.strip():
            continue
        if full:
            body = text.splitlines()
        else:
            body = [_clip(_first_line(text), THOUGHTS_CHARS)]
        for line in body:
            lines.append(f'{DIM}    {line}{RESET}')
    return lines


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ''


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + '...'


def _turn_header(turn: dict) -> str:
    index = turn.get('index', 0)
    status = turn.get('status', '')
    duration = _duration(turn)
    duration_str = (format_duration(duration)
                    if duration is not None else '-')
    steps = render_steps(turn_step_counts(turn))
    if not steps:
        count = _turn_tool_count(turn)
        steps = f'{count} tool' + ('' if count == 1 else 's')
    return f'#{index}  [{status}]  {duration_str}  {steps}'


def _turn_meta(turn: dict) -> list[str]:
    return [
        f'started:   {_meta(turn.get("started_at"))}',
        f'ended:     {_meta(turn.get("ended_at"))}',
        f'model:     {_meta(turn.get("model"))}',
        f'provider:  {_meta(turn.get("provider"))}',
        f'mode:      {_meta(turn.get("mode"))}',
        f'reasoning: {_meta(turn.get("reasoning"))}',
        f'usage:     {_meta(_usage_text(turn.get("usage")))}',
    ]


def _meta(value) -> str:
    if value is None or value == '':
        return '-'
    return str(value)


def _part_lines(part: dict, full: bool, cap: int, resolve=None,
                index: str = '') -> list[str]:
    kind = part.get('type')
    if kind == 'user':
        lines = [f'[{prompt_origin(part).lower()}]',
                 *_body(str(part.get('text') or ''), full, cap)]
    elif kind == 'text':
        lines = ['[assistant]', *_body(str(part.get('text') or ''), full, cap)]
    elif kind == 'system':
        lines = ['[system]', *_body(str(part.get('text') or ''), full, cap)]
    elif kind == 'thinking':
        lines = ['[thinking]',
                 *_dim(_body(str(part.get('text') or ''), full, cap))]
    elif kind == 'tool':
        lines = _tool_lines(part, full, cap, resolve)
    elif kind == 'command':
        lines = _command_lines(part, full, cap)
    else:
        lines = [f'[{kind}]']
    if index and lines:
        lines[0] = f'#{index} {lines[0]}'
    return lines


def _tool_lines(part: dict, full: bool, cap: int, resolve=None) -> list[str]:
    label = f'[tool: {part.get("name", "?")}]'
    if part.get('is_error'):
        label += ' (error)'
    text = str(part.get('output') or '')
    if resolve is not None and part.get('ref'):
        loaded = resolve(str(part['ref']))
        text = loaded if loaded is not None else '[tool log missing]'
    lines = [label]
    for ref in part.get('refs') or []:
        title = str(ref.get('title') or '').strip()
        url = str(ref.get('url') or '').strip()
        snippet = str(ref.get('snippet') or '').strip()
        if title:
            lines.append(f'  - {title}')
        if url:
            lines.append(f'    {url}')
        if snippet:
            lines.append(f'    {snippet}')
    duration = part.get('duration')
    usage_text = _usage_text(part.get('usage'))
    if duration is not None:
        stats = f'duration: {format_duration(duration)}'
        if usage_text:
            stats += f' ({usage_text})'
        lines.append(stats)
    elif usage_text:
        lines.append(f'usage: {usage_text}')
    if part.get('input') is not None:
        lines.append('input:')
        lines.extend(_body(_arguments(part['input']), full, cap))
    lines.append('output:')
    lines.extend(_body(text, full, cap))
    if part.get('analysis'):
        lines.append('analysis:')
        lines.extend(_body(str(part['analysis']), full, cap))
    subs = [str(name) for name in (part.get('sub_sessions') or []) if name]
    if subs:
        lines.append('sub-sessions:')
        for name in subs:
            lines.append(f'  {name}')
        lines.append('use /print sub:<name> <turn>.<part> to read one')
    return lines


def _command_lines(part: dict, full: bool, cap: int) -> list[str]:
    lines = ['[command]']
    if part.get('text'):
        lines.extend(_body(str(part['text']), full, cap))
    if part.get('summary'):
        lines.append('summary:')
        lines.extend(_body(str(part['summary']), full, cap))
    compact_from = part.get('compact_from')
    if compact_from is not None:
        lines.append(f'provider context trimmed at turn {compact_from}')
    return lines


def _arguments(value) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return str(value)


def _body(text: str, full: bool, cap: int) -> list[str]:
    return _cap(text, full, cap).splitlines() or ['']


def _dim(lines: list[str]) -> list[str]:
    return [f'{DIM}{line}{RESET}' if line else line for line in lines]


def _cap(text: str, full: bool, cap: int) -> str:
    if full or not cap or len(text) <= cap:
        return text
    extra = len(text) - cap
    return text[:cap].rstrip() + f'\n... ({extra} more chars, use --full)'


def _duration(turn: dict) -> float | None:
    start = turn.get('started_at')
    end = turn.get('ended_at')
    if not start or not end:
        return None
    try:
        delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except ValueError:
        return None
    return round(delta.total_seconds(), 1)


def _render_errors(errors: list[dict]) -> list[str]:
    lines = ['## Errors', '']
    for e in errors:
        code = e.get('code', '')
        message = e.get('message', '')
        ts = e.get('timestamp', '')
        lines.append(f'- `{code}` {message} at {ts}')
    return lines


def _blockquote(text: str) -> list[str]:
    return [f'> {line}' if line else '>' for line in text.splitlines()]


def _fence(content: str, lang: str = '') -> str:
    ticks = '```'
    while ticks in content:
        ticks += '`'
    return f'{ticks}{lang}\n{content}\n{ticks}'
