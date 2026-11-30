"""Local, append-only chat sessions, independent of media upload/cleanup."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path


class ChatArchive:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.RLock()
        self._active: dict[str, dict] = {}
        self._seen: dict[str, OrderedDict] = {}
        # A previous process cannot still own these listening sessions.
        for path in root.glob('*.json'):
            try:
                meta = self._load(path.stem)
                if meta.get('state') == 'recording':
                    messages = self._path(path.stem, '.jsonl')
                    count = 0
                    if messages.exists():
                        with messages.open(encoding='utf-8', errors='replace') as stream:
                            for line in stream:
                                try:
                                    count += int(isinstance(json.loads(line), dict))
                                except ValueError:
                                    continue
                    meta.update(state='interrupted', count=count,
                                ended_at=messages.stat().st_mtime if messages.exists() else path.stat().st_mtime,
                                note='应用重启，上一会话已结束；断线期间消息无法补回')
                    self._save(meta)
            except (OSError, ValueError, TypeError):
                continue

    def _path(self, identity: str, suffix: str) -> Path:
        if not re.fullmatch(r'[0-9a-f]{32}', str(identity)):
            raise ValueError('弹幕场次不存在')
        path = self.root / f'{identity}{suffix}'
        if path.is_symlink():
            raise ValueError('弹幕文件不能是符号链接')
        return path

    def _load(self, identity: str) -> dict:
        meta = json.loads(self._path(identity, '.json').read_text(encoding='utf-8'))
        if not isinstance(meta, dict) or meta.get('id') != identity:
            raise ValueError('弹幕场次元数据损坏')
        return meta

    def _save(self, meta: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self._path(meta['id'], '.json')
        temporary = self._path(meta['id'], '.tmp')
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(meta, stream, ensure_ascii=False)
        os.replace(temporary, target)

    def begin(self, anchor: dict, source: str, recording_path: str = '') -> str:
        if source not in {'recording', 'manual'}:
            raise ValueError('无效的弹幕归档来源')
        anchor_id = str(anchor.get('id') or '')
        if not anchor_id:
            raise ValueError('缺少主播身份，未开始保存弹幕')
        with self._lock:
            # Manual listening reuses the recording archive when both exist.
            for identity, meta in self._active.items():
                if meta['anchor_id'] == anchor_id and (meta['source'] == 'recording' or source == 'manual'):
                    return identity
            if source == 'recording':
                self.end(anchor_id, 'manual')
            now = time.time()
            identity = uuid.uuid4().hex
            meta = dict(id=identity, anchor_id=anchor_id, anchor=str(anchor.get('name') or '主播')[:200],
                        source=source, started_at=now, ended_at=None, state='recording', count=0,
                        recording_file=Path(recording_path).name if recording_path else '',
                        note='仅保存监听期间收到的文字弹幕，不保证断线补齐')
            self._save(meta)
            self._active[identity] = meta
            self._seen[identity] = OrderedDict()
            return identity

    def record(self, identity: str, event: dict) -> None:
        with self._lock:
            meta = self._active.get(identity)
            if not meta or meta.get('state') != 'recording':
                return
            if event.get('type') == 'error':
                meta['last_error'] = str(event.get('message') or '')[:500]
                self._save(meta)
                return
            if event.get('type') != 'chat' or not str(event.get('content') or '').strip():
                return
            message_id = str(event.get('message_id') or '')[:200]
            seen = self._seen[identity]
            if message_id and message_id in seen:
                return
            now = time.time()
            user = event.get('user') if isinstance(event.get('user'), dict) else {}
            row = dict(time=now, elapsed=round(max(0, now - meta['started_at']), 3),
                       nickname=str(user.get('nickname') or '匿名观众')[:100],
                       content=str(event['content'])[:4000])
            # Persist before counting or deduplicating. A failed write can be retried.
            with self._path(identity, '.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            meta['count'] += 1
            if message_id:
                seen[message_id] = True
                if len(seen) > 5000:
                    seen.popitem(last=False)

    def end(self, anchor_id: str = '', source: str = '', state: str = 'completed') -> None:
        with self._lock:
            for identity, meta in list(self._active.items()):
                if anchor_id and meta['anchor_id'] != anchor_id or source and meta['source'] != source:
                    continue
                meta.update(ended_at=time.time(), state=state)
                try:
                    self._save(meta)
                finally:
                    self._active.pop(identity, None)
                    self._seen.pop(identity, None)

    def sessions(self) -> dict:
        with self._lock:
            result = []
            for path in self.root.glob('*.json'):
                try:
                    meta = dict(self._active.get(path.stem) or self._load(path.stem))
                    messages = self._path(meta['id'], '.jsonl')
                    meta['bytes'] = messages.stat().st_size if messages.exists() else 0
                    result.append(meta)
                except (OSError, ValueError, TypeError):
                    continue
            result.sort(key=lambda item: item.get('started_at', 0), reverse=True)
            return {'sessions': result, 'total_bytes': sum(item['bytes'] for item in result)}

    def messages(self, identity: str, query: str = '', cursor: int = 0, limit: int = 100) -> dict:
        with self._lock:
            meta = dict(self._active.get(identity) or self._load(identity))
            path = self._path(identity, '.jsonl')
        cursor, limit = max(0, int(cursor)), max(1, min(200, int(limit)))
        rows, next_cursor, more = [], cursor, False
        if path.exists():
            with path.open('r', encoding='utf-8', errors='replace') as stream:
                for index, line in enumerate(stream):
                    if index < cursor:
                        continue
                    if len(rows) >= limit:
                        more = True
                        break
                    next_cursor = index + 1
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and (not query or query.casefold() in (str(row.get('nickname', '')) + ' ' + str(row.get('content', ''))).casefold()):
                            rows.append(row)
                    except (ValueError, TypeError):
                        continue
        return {'session': meta, 'messages': rows, 'next_cursor': next_cursor, 'has_more': more}
