from __future__ import annotations


STEP_ORDER = ('commands', 'edits', 'reads', 'searches', 'tools')

STEP_FORMS = {
    'commands': ('command', 'commands'),
    'edits': ('edit', 'edits'),
    'reads': ('read', 'reads'),
    'searches': ('search', 'searches'),
    'tools': ('tool', 'tools'),
}

CATEGORY_STEPS = {
    'exec': 'commands',
    'write': 'edits',
    'read': 'reads',
    'search': 'searches',
}

SEPARATOR_CATEGORIES = frozenset({'ask', 'call', 'delegate'})

TOOL_CATEGORIES = {
    'bash': 'exec',
    'ask': 'ask',
    'call': 'call',
    'code_check': 'exec',
    'code_test': 'exec',
    'delegate': 'delegate',
    'exec': 'exec',
    'file_edit': 'write',
    'file_read': 'read',
    'file_write': 'write',
    'git': 'read',
    'git_commit': 'write',
    'glob': 'read',
    'grep': 'read',
    'list_dir': 'read',
    'run_command': 'exec',
    'web_fetch': 'read',
    'web_search': 'search',
}


TOOL_BUCKETS = {
    'plan_write': 'tools',
    'todo': 'tools',
}


def bucket_for_tool(name: str, category: str) -> str:
    tool = str(name or '').strip().lower()
    if tool in TOOL_BUCKETS:
        return TOOL_BUCKETS[tool]
    return bucket_for(category)


def bucket_for(category: str) -> str:
    name = str(category or '').strip().lower()
    if name in SEPARATOR_CATEGORIES:
        return ''
    return CATEGORY_STEPS.get(name, 'tools')


def category_for_part(part: dict) -> str:
    category = str((part or {}).get('category') or '').strip().lower()
    if category:
        return category
    name = str((part or {}).get('name') or '').strip().lower()
    return TOOL_CATEGORIES.get(name, 'tool')


def is_separator(category: str) -> bool:
    return str(category or '').strip().lower() in SEPARATOR_CATEGORIES


def render_steps(counts: dict) -> str:
    parts: list[str] = []
    for key in STEP_ORDER:
        value = int((counts or {}).get(key, 0) or 0)
        if value <= 0:
            continue
        singular, plural = STEP_FORMS[key]
        parts.append(f'{value} {singular if value == 1 else plural}')
    return ', '.join(parts)


class StepCounts:
    def __init__(self) -> None:
        self.counts = {key: 0 for key in STEP_ORDER}

    def add(self, category: str, amount: int = 1, name: str = '') -> None:
        bucket = bucket_for_tool(name, category)
        if not bucket:
            return
        self.counts[bucket] = self.counts.get(bucket, 0) + amount

    def merge(self, other: dict | 'StepCounts') -> None:
        values = other.counts if isinstance(other, StepCounts) else (other or {})
        for key in STEP_ORDER:
            self.counts[key] = self.counts.get(key, 0) + int(
                values.get(key, 0) or 0)

    def render(self) -> str:
        return render_steps(self.counts)

    def to_dict(self) -> dict:
        return {key: value for key, value in self.counts.items() if value}

    def empty(self) -> bool:
        return not any(self.counts.values())

    def reset(self) -> None:
        for key in STEP_ORDER:
            self.counts[key] = 0


def summarize_parts(parts: list[dict] | None) -> dict:
    counts = StepCounts()
    for part in parts or []:
        if part.get('type') != 'tool':
            continue
        category = category_for_part(part)
        if is_separator(category):
            continue
        counts.add(category, name=str(part.get('name') or ''))
    return counts.to_dict()


def turn_step_counts(turn: dict | None) -> dict:
    stored = (turn or {}).get('steps')
    if isinstance(stored, dict) and stored:
        return dict(stored)
    return summarize_parts((turn or {}).get('parts') or [])


def count_tool_calls(calls: list | None) -> dict:
    counts = StepCounts()
    for call in calls or []:
        name = str((call or {}).get('name') or '').strip()
        if not name:
            continue
        category = TOOL_CATEGORIES.get(name.lower(), 'tool')
        counts.add(category, name=name)
    return counts.to_dict()
