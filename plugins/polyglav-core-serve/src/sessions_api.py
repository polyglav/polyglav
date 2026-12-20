def session_meta(session) -> dict:
    return {
        'name': session.session_name,
        'session_id': session.session_id,
        'title': session.derived_title(),
        'outcome': session.derived_outcome(),
        'idle_at': session.derived_idle_at(),
        'created_at': session.created_at,
        'updated_at': session.updated_at,
        'role': session.role,
        'team': session.team,
        'parent': session.parent_id,
        'turns': len(session.turns),
        'sub_sessions': list(session.sub_sessions or []),
    }


def turn_summary(turn: dict) -> dict:
    return {
        'index': turn.get('index', 0),
        'turn_id': turn.get('turn_id', ''),
        'status': turn.get('status', ''),
        'started_at': turn.get('started_at', ''),
        'ended_at': turn.get('ended_at', ''),
        'model': turn.get('model', ''),
        'provider': turn.get('provider', ''),
        'mode': turn.get('mode', ''),
        'usage': dict(turn.get('usage') or {}),
        'context_tokens': turn.get('context_tokens', 0),
        'finish_reason': turn.get('finish_reason', ''),
        'parts': len(turn.get('parts') or []),
    }


def _parse_int(value, default=None):
    if value in (None, ''):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def list_sessions(runtime, query: dict) -> dict:
    names = runtime.sessions.list()
    q = str(query.get('q') or '').strip().lower()
    role = str(query.get('role') or '').strip()
    items = []
    for name in names:
        session = runtime.sessions.read(name)
        if session is None:
            continue
        meta = session_meta(session)
        if role and meta['role'] != role:
            continue
        if q:
            haystack = ' '.join((meta['name'], meta['title'], meta['role'],
                                 meta['team'])).lower()
            if q not in haystack:
                continue
        items.append(meta)
    total = len(items)
    offset = max(0, _parse_int(query.get('offset'), 0) or 0)
    limit = _parse_int(query.get('limit'), None)
    if offset:
        items = items[offset:]
    if limit is not None:
        items = items[:max(0, limit)]
    return {
        'sessions': [item['name'] for item in items],
        'items': items,
        'total': total,
    }


def session_detail(runtime, name: str) -> dict | None:
    session = runtime.sessions.read(name)
    if session is None:
        return None
    return {
        'session': session_meta(session),
        'turns': [turn_summary(turn) for turn in session.turns],
    }


def session_transcript(runtime, name: str) -> dict | None:
    session = runtime.sessions.read(name)
    if session is None:
        return None
    data = session.to_dict()
    return {
        'session': session_meta(session),
        'turns': data.get('turns', []),
        'errors': data.get('errors', []),
        'permissions': data.get('permissions', []),
    }


def session_tree(runtime, name: str) -> list[dict] | None:
    nodes = runtime.sessions.tree(name)
    if not nodes:
        return None
    out = []
    for depth, session in nodes:
        item = session_meta(session)
        item['depth'] = depth
        out.append(item)
    return out


def sub_sessions(runtime, name: str) -> list[dict] | None:
    session = runtime.sessions.read(name)
    if session is None:
        return None
    names = list(session.sub_sessions or [])
    for candidate in runtime.sessions.list():
        if candidate in names or candidate == name:
            continue
        child = runtime.sessions.read(candidate)
        if child is not None and child.parent_id == name:
            names.append(candidate)
    out = []
    for child_name in dict.fromkeys(names):
        child = runtime.sessions.read(child_name)
        if child is not None:
            out.append(session_meta(child))
    return out
