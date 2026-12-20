from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import uuid
from pathlib import Path

from .sessions import private

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
_SAFE_NAME = re.compile(r'[^A-Za-z0-9._-]+')


def safe_name(name: str) -> str:
    base = Path(str(name or 'file')).name
    cleaned = _SAFE_NAME.sub('_', base).strip('._')
    return (cleaned or 'file')[:120]


def max_bytes_from_config(config) -> int:
    try:
        value = int(config.get('attachment_max_bytes', DEFAULT_MAX_BYTES)
                    or DEFAULT_MAX_BYTES)
    except (TypeError, ValueError):
        value = DEFAULT_MAX_BYTES
    return max(1, value)


def decode_attachments(entries, max_bytes: int | None = None) -> list[dict]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError('attachments must be a list')
    limit = int(max_bytes or DEFAULT_MAX_BYTES)
    out: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('each attachment must be an object')
        if entry.get('url'):
            raise ValueError('url attachments are not supported; send data_base64')
        name = entry.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('attachment "name" is required')
        mime = entry.get('mime')
        if mime is not None and not isinstance(mime, str):
            raise ValueError('attachment "mime" must be a string')
        mime = (mime or 'application/octet-stream').strip() or \
            'application/octet-stream'
        encoded = entry.get('data_base64')
        if not isinstance(encoded, str):
            raise ValueError(
                f'attachment "{name}" needs data_base64')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError(
                f'invalid base64 for attachment "{name}"') from None
        if len(raw) > limit:
            raise ValueError(
                f'attachment "{name}" is larger than {limit} bytes')
        out.append({'name': safe_name(name), 'mime': mime, 'data': raw})
    return out


def store_attachments(worktree: Path, session_name: str,
                      entries: list[dict]) -> list[dict]:
    if not entries:
        return []
    root = Path(worktree)
    stored: list[dict] = []
    for entry in entries:
        attachment_id = uuid.uuid4().hex[:12]
        directory = (root / '.polyglav' / 'attachments' / session_name
                     / attachment_id)
        private.mkdir(directory)
        payload = bytes(entry.get('data') or b'')
        path = directory / safe_name(entry.get('name', 'file'))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     private.FILE_MODE)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
        private.chmod(path, private.FILE_MODE)
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError:
            relative = str(path)
        stored.append({
            'id': attachment_id,
            'name': entry.get('name', 'file'),
            'mime': entry.get('mime', 'application/octet-stream'),
            'size': len(payload),
            'path': relative,
            'sha256': hashlib.sha256(payload).hexdigest(),
        })
    return stored
