import json


def sse_format(event: dict) -> bytes:
    lines = []
    seq = event.get('seq')
    if seq is not None:
        lines.append(f'id: {seq}')
    lines.append(f'event: {event.get("type", "message")}')
    payload = json.dumps(event, ensure_ascii=False, separators=(',', ':'))
    lines.append(f'data: {payload}')
    return ('\n'.join(lines) + '\n\n').encode('utf-8')


def sse_heartbeat() -> bytes:
    return b': heartbeat\n\n'
