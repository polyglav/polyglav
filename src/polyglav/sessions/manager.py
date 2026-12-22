from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .. import get_version
from . import private, turns

_BASE36 = '0123456789abcdefghijklmnopqrstuvwxyz'
SESSION_ID_LEN = 6
_SESSION_ID_IN_NAME = re.compile(r'^(?:ses|job|sub)_\d{8}_\d{6}_([0-9a-z]{6})$')


def session_id_hash(*parts, length: int = SESSION_ID_LEN) -> str:
    digest = hashlib.blake2b(digest_size=8)
    for part in parts:
        digest.update(str(part).encode())
        digest.update(b'\n')
    n = int.from_bytes(digest.digest(), 'big')
    if n == 0:
        return '0' * length
    out = ''
    while n and len(out) < length:
        n, rem = divmod(n, 36)
        out = _BASE36[rem] + out
    return out.rjust(length, '0')


def coded_session_name(prefix: str, *parts, sessions_dir: Path | None = None) -> str:
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    while True:
        session_id = session_id_hash(prefix, ts, *parts, uuid4().hex)
        session_name = f'{prefix}_{ts}_{session_id}'
        taken = sessions_dir is not None and \
            (Path(sessions_dir) / f'{session_name}.json').exists()
        if not taken:
            return session_name


def session_id_from_name(session_name: str) -> str:
    match = _SESSION_ID_IN_NAME.match(session_name or '')
    return match.group(1) if match else ''


def _parse_stamp(value: str) -> datetime | None:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


class Session:
    def __init__(self, session_name: str, turns_list: list | None = None,
                 errors: list | None = None,
                 permissions: list | None = None,
                 created_at: str | None = None,
                 updated_at: str | None = None,
                 parent_id: str = '',
                 sub_sessions: list | None = None,
                 role: str = '',
                 team: str = '',
                 session_id: str = '',
                 version: str = '',
                 mode: str = '',
                 plan: str = ''):
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        self.session_name = session_name
        self.session_id = session_id or ''
        self.version = version or ''
        self.turns = turns_list or []
        self.errors = errors or []
        self.permissions = permissions or []
        self.created_at = created_at or now
        self.updated_at = updated_at or now
        self.parent_id = parent_id or ''
        self.sub_sessions = sub_sessions or []
        self.role = role or ''
        self.team = team or ''
        self.mode = mode or ''
        self.plan = plan or ''
        self._open: dict | None = None
        self._dirty = True
        self._saved_turns = 0
        self._saved_meta = ''

    def _touch(self):
        self.updated_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
        self._dirty = True

    def open_turn(self) -> dict | None:
        return self._open

    def start_turn(self, model: str = '', provider: str = '',
                   mode: str = '', reasoning=None,
                   turn_id: str = '') -> dict:
        if self._open is not None and self._open.get('status') == 'running':
            self.end_turn('ok')
        turn = turns.new_turn(len(self.turns) + 1, model=model, provider=provider,
                              mode=mode, reasoning=reasoning, turn_id=turn_id)
        self.turns.append(turn)
        self._open = turn
        self._touch()
        return turn

    def end_turn(self, status: str = 'ok', ended_at: str | None = None,
                 usage: dict | None = None,
                 context_tokens: int | None = None,
                 finish_reason: str = ''):
        if self._open is not None:
            turns.finish_turn(self._open, status, ended_at,
                              usage=usage, context_tokens=context_tokens,
                              finish_reason=finish_reason)
            self._open = None
            self._touch()

    def add_part(self, part: dict) -> dict:
        current = self._open
        if current is None:
            self.start_turn()
            current = self._open
        if current is not None:
            turns.add_part(current, part)
        self._touch()
        return part

    def add_user(self, text: str, timestamp: str | None = None,
                 origin: str = '', **meta) -> dict:
        self.start_turn(**meta)
        return self.add_part(turns.user_part(text, timestamp, origin))

    def add_system(self, text: str, timestamp: str | None = None) -> dict:
        return self.add_part(turns.system_part(text, timestamp))

    def add_thinking(self, text: str | None, timestamp: str | None = None):
        if not text:
            return None
        return self.add_part(turns.thinking_part(text, timestamp))

    def add_text(self, text: str, timestamp: str | None = None,
                 citations: list[dict] | None = None) -> dict:
        return self.add_part(turns.text_part(text, timestamp, citations))

    def add_tool(self, name: str, input=None, **kwargs) -> dict:
        return self.add_part(turns.tool_part(name, input, **kwargs))

    def add_command(self, command: str, summary: str = '', compact_from=None,
                    timestamp: str | None = None,
                    compact_from_part=None, **extra) -> dict:
        turn = turns.new_turn(len(self.turns) + 1)
        self.turns.append(turn)
        part = turns.command_part(command, summary, compact_from, timestamp,
                                  compact_from_part, **extra)
        turns.add_part(turn, part)
        turns.finish_turn(turn, 'ok')
        self._touch()
        return part

    def last_command_part(self) -> dict | None:
        for turn in reversed(self.turns):
            for part in reversed(turn.get('parts') or []):
                if part.get('type') == 'command':
                    return part
        return None

    def set_compaction(self, summary: str, compact_from: int,
                       compact_from_part: int = 0, **extra) -> dict:
        part = self.last_command_part()
        if part is None or part.get('summary'):
            part = self.add_command('/compact')
        part['summary'] = summary
        part['compact_from'] = compact_from
        if compact_from_part:
            part['compact_from_part'] = compact_from_part
        else:
            part.pop('compact_from_part', None)
        for key, value in extra.items():
            if value is None:
                part.pop(key, None)
            else:
                part[key] = value
        self._touch()
        return part

    def set_summary(self, summary: str, **extra) -> dict:
        part = self.last_command_part()
        if part is None or part.get('summary'):
            part = self.add_command('/summary')
        part['summary'] = summary
        part.pop('compact_from', None)
        part.pop('compact_from_part', None)
        for key, value in extra.items():
            if value is None:
                part.pop(key, None)
            else:
                part[key] = value
        self._touch()
        return part

    def add_error(self, code, message: str, timestamp: str | None = None):
        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec='seconds')
        self.errors.append({'code': code, 'message': message, 'timestamp': ts})
        self._touch()

    def add_permission(self, tool: str, action: str, decision: str,
                       path: str | None = None, timestamp: str | None = None,
                       **extra):
        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec='seconds')
        entry = {'tool': tool, 'action': action, 'decision': decision,
                 'timestamp': ts}
        if path is not None:
            entry['path'] = path
        entry.update(extra)
        self.permissions.append(entry)
        self._touch()

    def derived_title(self) -> str:
        for turn in self.turns:
            for part in turn.get('parts') or []:
                if part.get('type') != 'user':
                    continue
                text = ' '.join(str(part.get('text') or '').split())
                if text:
                    return text[:60]
        return ''

    def derived_outcome(self) -> str:
        for turn in self.turns:
            if turn.get('status') == 'error':
                return 'error'
        return 'ok'

    def derived_idle_at(self) -> str:
        for turn in reversed(self.turns):
            ended = turn.get('ended_at')
            if ended:
                return ended
        return self.updated_at

    def to_dict(self):
        out_turns = []
        for turn in self.turns:
            serialized = {k: v for k, v in turn.items() if k != 'parts'}
            parts = []
            for part in turn.get('parts') or []:
                p = dict(part)
                if p.get('type') == 'tool' and p.get('ref') and p.get('summary'):
                    p['output'] = p['summary']
                parts.append(p)
            serialized['parts'] = parts
            out_turns.append(serialized)
        return {
            'session_name': self.session_name,
            'session_id': self.session_id,
            'turns': out_turns,
            'errors': self.errors,
            'permissions': self.permissions,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
            'parent_id': self.parent_id,
            'sub_sessions': self.sub_sessions,
            'role': self.role,
            'team': self.team,
            'mode': self.mode,
            'plan': self.plan,
            'version': self.version,
        }

    @classmethod
    def from_dict(cls, data):
        if 'turns' not in data:
            raise ValueError('legacy session format (no turns)')
        return cls(
            data['session_name'],
            turns_list=data.get('turns', []),
            errors=data.get('errors', []),
            permissions=data.get('permissions', []),
            created_at=data.get('created_at'),
            updated_at=data.get('updated_at'),
            parent_id=data.get('parent_id', ''),
            sub_sessions=data.get('sub_sessions', []),
            role=data.get('role', ''),
            team=data.get('team', ''),
            session_id=data.get('session_id', ''),
            version=data.get('version', ''),
            mode=data.get('mode', ''),
            plan=data.get('plan', ''),
        )


def session_from_document(data: dict) -> Session:
    if not isinstance(data, dict):
        raise ValueError('not a session document')
    if 'info' not in data:
        try:
            return Session.from_dict(data)
        except (KeyError, TypeError):
            raise ValueError('not a session document') from None
    info = data.get('info')
    turns_list = data.get('turns')
    if not isinstance(info, dict) or not isinstance(turns_list, list):
        raise ValueError('not a session document')
    flat = dict(info)
    flat['turns'] = turns_list
    flat.setdefault('session_name', '')
    flat.setdefault('errors', data.get('errors', []))
    flat.setdefault('permissions', data.get('permissions', []))
    return Session.from_dict(flat)


TreeNodes = list[tuple[int, Session]]


class SessionManager:
    def __init__(self, sessions_dir: Path, storage: str = 'json',
                 store=None):
        self.sessions_dir = sessions_dir
        self.storage = str(storage or 'json').strip().lower()
        self.store = store
        self._write_lock = threading.RLock()
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        private.chmod(self.sessions_dir, private.DIR_MODE)
        self.current: Session | None = None

    def create(self, session_name: str | None = None, role: str = '',
               team: str = '') -> Session:
        if not session_name:
            session_name = coded_session_name('ses', role, sessions_dir=self.sessions_dir)
        self.current = Session(
            session_name, session_id=session_id_from_name(session_name), role=role,
            team=team, version=get_version())
        return self.current

    def import_document(self, data: dict, name: str = '',
                        force: bool = False) -> Session:
        session = session_from_document(data)
        target = (name or session.session_name or '').strip()
        if target and (self.sessions_dir / f'{target}.json').exists():
            if not force:
                if name:
                    raise ValueError(f'Session exists: {target}')
                target = ''
        if not target:
            target = coded_session_name('ses', session.role,
                                        sessions_dir=self.sessions_dir)
        session.session_name = target
        session.session_id = session_id_from_name(target)
        self.save(session)
        return session

    def find_by_session_id(self, session_id: str) -> Session | None:
        session_id = (session_id or '').strip().lower()
        if not session_id:
            return None
        paths = sorted(self.sessions_dir.glob(f'*_{session_id}.json'))
        paths += sorted(self.sessions_dir.glob(f'*_{session_id}.jsonl'))
        for path in paths:
            session = self.read(path.stem)
            if session is not None:
                return session
        return None

    def load(self, session_name: str) -> Session | None:
        s = self.read(session_name)
        if s is not None:
            self.current = s
        return s

    def read(self, session_name: str) -> Session | None:
        if self.store is not None:
            return self.store.read(session_name)
        jsonl = self.sessions_dir / f'{session_name}.jsonl'
        if jsonl.exists():
            return self._read_jsonl(session_name, jsonl)
        path = self.sessions_dir / f'{session_name}.json'
        if not path.exists():
            return None
        try:
            with open(path) as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            self._log_io('read', session_name, e)
            return None
        try:
            session = Session.from_dict(data)
        except (ValueError, KeyError, TypeError):
            return None
        self._restore_open(session)
        return session

    def _read_jsonl(self, session_name: str, path: Path) -> Session | None:
        meta: dict = {}
        turns_by_index: dict[int, dict] = {}
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    event = json.loads(line)
                    if event.get('type') == 'meta':
                        meta = dict(event.get('meta') or {})
                    elif event.get('type') == 'turn':
                        turn = event.get('turn') or {}
                        index = int(turn.get('index') or 0)
                        if index:
                            turns_by_index[index] = turn
        except (json.JSONDecodeError, OSError, ValueError) as e:
            self._log_io('read', session_name, e)
            return None
        data = dict(meta)
        data['turns'] = [turns_by_index[i]
                         for i in sorted(turns_by_index)]
        try:
            session = Session.from_dict(data)
        except (ValueError, KeyError, TypeError):
            return None
        session._saved_turns = len(session.turns)
        session._saved_meta = json.dumps(meta, sort_keys=True)
        session._dirty = False
        self._restore_open(session)
        return session

    @staticmethod
    def _restore_open(session: Session) -> None:
        last = session.turns[-1] if session.turns else None
        if last is not None and last.get('status') in ('running', 'paused'):
            session._open = last

    def _save_jsonl(self, session: Session) -> None:
        path = self.sessions_dir / f'{session.session_name}.jsonl'
        data = session.to_dict()
        meta = {k: v for k, v in data.items() if k != 'turns'}
        meta_key = json.dumps(meta, sort_keys=True)
        turns_list = data.get('turns') or []
        start = session._saved_turns
        if 0 < start <= len(turns_list):
            start -= 1
        events = []
        if meta_key != session._saved_meta:
            events.append({'type': 'meta', 'meta': meta})
        for turn in turns_list[start:]:
            events.append({'type': 'turn', 'turn': turn})
        if not events and path.exists():
            session._dirty = False
            return
        text = ''.join(json.dumps(event, separators=(',', ':')) + '\n'
                       for event in events)
        try:
            private.append_text(path, text)
            session._saved_meta = meta_key
            session._saved_turns = len(turns_list)
            session._dirty = False
        except OSError as e:
            self._log_io('save', session.session_name, e)

    def materialize(self, session: Session | None = None) -> Path | None:
        s = session or self.current
        if s is None:
            return None
        if self.store is not None:
            return self.store.materialize(s)
        if self.storage != 'jsonl':
            return None
        path = self.sessions_dir / f'{s.session_name}.json'
        tmp = path.with_suffix('.json.tmp')
        try:
            private.write_text(tmp, json.dumps(s.to_dict(), separators=(',', ':')))
            tmp.replace(path)
        except OSError as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            self._log_io('materialize', s.session_name, e)
            return None
        return path

    def summary_path(self, session_name: str) -> Path:
        return self.sessions_dir.parent / 'summaries' / f'{session_name}.md'

    def write_summary(self, session_name: str, text: str) -> Path:
        path = self.summary_path(session_name)
        private.mkdir(path.parent)
        private.write_text(path, text if text.endswith('\n') else text + '\n')
        return path

    def _log_io(self, action: str, name: str, detail) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec='seconds')
        line = f'{ts}\t{action}\t{name}\t{detail}\n'
        try:
            private.append_text(self.sessions_dir / 'errors.log', line)
        except OSError:
            pass

    @staticmethod
    def valid_session_name(name: str) -> bool:
        text = str(name or '')
        if not text or text != text.strip():
            return False
        if text in ('.', '..') or '/' in text or '\\' in text:
            return False
        if '\x00' in text or text.startswith('.'):
            return False
        return True

    def rename(self, old_name: str, new_name: str) -> bool:
        old = str(old_name or '').strip()
        new = str(new_name or '').strip()
        if not old or not new:
            raise ValueError('session name is required')
        if not self.valid_session_name(new):
            raise ValueError(f'Invalid session name: {new}')
        if old == new:
            return self.read(old) is not None
        session = self.read(old)
        if session is None:
            return False
        if self.read(new) is not None or any(
                (self.sessions_dir / f'{new}{suffix}').exists()
                for suffix in ('.json', '.jsonl')):
            raise ValueError(f'Session exists: {new}')
        session.session_name = new
        session.session_id = session_id_from_name(new)
        with self._write_lock:
            self._write_renamed(old, session)
            for suffix in ('.tools.log',):
                src = self.sessions_dir / f'{old}{suffix}'
                if src.exists():
                    src.replace(self.sessions_dir / f'{new}{suffix}')
            old_summary = self.summary_path(old)
            if old_summary.exists():
                new_summary = self.summary_path(new)
                private.mkdir(new_summary.parent)
                old_summary.replace(new_summary)
        if self.current is not None and self.current.session_name == old:
            self.current.session_name = new
            self.current.session_id = session.session_id
        for name in self.list():
            if name == new:
                continue
            other = self.read(name)
            if other is None:
                continue
            changed = False
            if old in (other.sub_sessions or []):
                other.sub_sessions = [new if item == old else item
                                      for item in other.sub_sessions]
                changed = True
            if other.parent_id == old:
                other.parent_id = new
                changed = True
            if changed:
                self.save(other)
        return True

    def _write_renamed(self, old: str, session: Session) -> None:
        if self.store is not None:
            self.store.save(session)
            self.store.delete(old)
            return
        data = session.to_dict()
        jsonl = self.sessions_dir / f'{old}.jsonl'
        if jsonl.exists() or self.storage == 'jsonl':
            meta = {k: v for k, v in data.items() if k != 'turns'}
            lines = [json.dumps({'type': 'meta', 'meta': meta},
                                separators=(',', ':')) + '\n']
            for turn in data.get('turns') or []:
                lines.append(json.dumps({'type': 'turn', 'turn': turn},
                                        separators=(',', ':')) + '\n')
            private.write_text(
                self.sessions_dir / f'{session.session_name}.jsonl',
                ''.join(lines))
            try:
                jsonl.unlink()
            except OSError:
                pass
            return
        private.write_text(
            self.sessions_dir / f'{session.session_name}.json',
            json.dumps(data, separators=(',', ':')))
        old_path = self.sessions_dir / f'{old}.json'
        try:
            old_path.unlink()
        except OSError:
            pass

    def save(self, session: Session | None = None):
        s = session or self.current
        if s is None:
            return
        if not getattr(s, '_dirty', True):
            return
        with self._write_lock:
            if self.store is not None:
                self.store.save(s)
                s._dirty = False
                return
            if self.storage == 'jsonl':
                self._save_jsonl(s)
                return
            path = self.sessions_dir / f'{s.session_name}.json'
            tmp = path.with_suffix('.json.tmp')
            try:
                private.write_text(
                    tmp, json.dumps(s.to_dict(), separators=(',', ':')))
                tmp.replace(path)
                s._dirty = False
            except OSError as e:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                self._log_io('save', s.session_name, e)

    def list(self) -> list[str]:
        if self.store is not None:
            return self.store.list()
        names = {p.stem for p in self.sessions_dir.glob('*.json')}
        names.update(p.stem for p in self.sessions_dir.glob('*.jsonl'))
        return sorted(names)

    def tree(self, session_name: str) -> TreeNodes:
        root = self.read(session_name)
        if root is None:
            return []
        out: list[tuple[int, Session]] = []
        seen: set[str] = set()
        names = self.list()

        def walk(session: Session, depth: int):
            if session.session_name in seen:
                return
            seen.add(session.session_name)
            out.append((depth, session))
            children = list(session.sub_sessions or [])
            for name in names:
                if name in children or name in seen:
                    continue
                child = self.read(name)
                if child is not None and child.parent_id == session.session_name:
                    children.append(name)
            for name in children:
                child = self.read(name)
                if child is not None:
                    walk(child, depth + 1)

        walk(root, 0)
        return out

    def prune(self, older_than_days: int, dry_run: bool = False,
              keep: str | None = None) -> dict:
        try:
            days = max(0, int(older_than_days))
        except (TypeError, ValueError):
            raise ValueError('older_than_days must be an integer')
        now = datetime.now(timezone.utc)
        keep_name = keep or (self.current.session_name if self.current else '')
        removed: list[str] = []
        freed = 0
        for name in self.list():
            if name == keep_name:
                continue
            session = self.read(name)
            if session is None:
                continue
            stamp = _parse_stamp(session.updated_at or session.created_at)
            if stamp is None:
                continue
            if (now - stamp).total_seconds() < days * 86400:
                continue
            paths = [self.sessions_dir / f'{name}{suffix}'
                     for suffix in ('.json', '.jsonl', '.tools.log')]
            paths.append(self.summary_path(name))
            freed += sum(p.stat().st_size for p in paths if p.exists())
            removed.append(name)
            if not dry_run:
                self.delete(name)
        return {'removed': len(removed), 'bytes': freed, 'sessions': removed,
                'dry_run': dry_run, 'older_than_days': days}

    def delete(self, session_name: str) -> bool:
        found = bool(self.store.delete(session_name)) if self.store else False
        for suffix in ('.json', '.jsonl'):
            path = self.sessions_dir / f'{session_name}{suffix}'
            if path.exists():
                path.unlink()
                found = True
        if found:
            try:
                (self.sessions_dir / f'{session_name}.tools.log').unlink()
            except OSError:
                pass
            try:
                self.summary_path(session_name).unlink()
            except OSError:
                pass
            return True
        return False
