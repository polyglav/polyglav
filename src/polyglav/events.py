from __future__ import annotations

EVENT_VERSION = '1'

ENVELOPE_FIELDS = (
    'v', 'type', 'seq', 'ts', 'turn_id', 'run_id',
    'role', 'sub', 'session',
)

EVENT_REQUIRED: dict[str, tuple[str, ...]] = {
    'turn.start': ('origin', 'model', 'provider', 'mode'),
    'turn.end': ('status', 'duration', 'usage', 'finish_reason', 'cost'),
    'round.start': (
        'turn', 'round', 'ctx_tokens', 'context_blocks',
        'started_at', 'started_mono',
    ),
    'round.end': (
        'turn', 'round', 'status', 'finish_reason', 'usage',
        'input_tokens', 'cache_read_tokens', 'cache_reported',
        'completion_tokens', 'ctx_tokens',
        'started_at', 'started_mono', 'ended_at', 'ended_mono', 'duration',
        'cost',
    ),
    'attachment': (
        'part', 'attachment_id', 'name', 'mime', 'size', 'path',
    ),
    'thinking.delta': ('text',),
    'text.delta': ('text',),
    'tool.start': (
        'turn', 'round', 'part', 'name', 'category', 'arguments', 'path',
    ),
    'tool.progress': ('name', 'chars'),
    'tool.end': (
        'turn', 'round', 'part', 'name', 'category', 'arguments', 'output',
        'path', 'result_tokens', 'is_error', 'duration',
    ),
    'usage': ('turn', 'round', 'usage', 'cost'),
    'compaction.start': (
        'compaction_index', 'turn', 'round', 'boundary_turn',
        'boundary_part', 'context_before', 'rounds_summarized',
        'tokens_summarized',
    ),
    'compaction': (
        'compaction_index', 'turn', 'round', 'auto', 'reason',
        'context_before', 'context_after',
    ),
    'permission.request': ('request_id', 'name', 'label', 'deadline'),
    'ask.request': (
        'request_id', 'question', 'context', 'options', 'origin', 'deadline',
    ),
    'sub.start': ('role', 'depth', 'run_id', 'task'),
    'sub.end': ('role', 'depth', 'run_id', 'status'),
    'stage.start': ('team', 'stage', 'index'),
    'stage.end': ('team', 'stage', 'index', 'status'),
    'error': ('code', 'message'),
}

EVENT_TYPES = tuple(EVENT_REQUIRED)


def make_event(event_type: str, **fields) -> dict:
    event = {'type': event_type}
    event.update(fields)
    return event


def validate_event(event: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(event, dict):
        return ['event must be a dict']
    event_type = event.get('type')
    if event_type not in EVENT_REQUIRED:
        return [f'unknown event type: {event_type!r}']
    if event.get('v') != EVENT_VERSION:
        errors.append(f'v: expected {EVENT_VERSION!r}, got {event.get("v")!r}')
    for field in ENVELOPE_FIELDS:
        if field not in event:
            errors.append(f'missing envelope field: {field}')
    seq = event.get('seq')
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        errors.append('seq: expected positive integer')
    ts = event.get('ts')
    if not isinstance(ts, str) or not ts:
        errors.append('ts: expected non-empty string')
    for field in EVENT_REQUIRED[event_type]:
        if field not in event:
            errors.append(f'missing field: {field}')
    return errors
