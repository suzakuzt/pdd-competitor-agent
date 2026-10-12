"""Bounded local task context; persisted memory never restores action authority.

Only server-owned context is accepted. Confirmation tokens, execution requests,
credentials and prepared payloads are never serialized. Product references must
carry the reviewed snapshot and must be revalidated by the caller on restoration.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading


VERSION = 1
TTL = timedelta(days=7)
MAX_BYTES = 512 * 1024
MAX_FILES = 60
CID = re.compile(r'[0-9a-f]{48}')
SHOP = re.compile(r'shop_[0-9a-f]{24}')
SHA = re.compile(r'[0-9a-f]{64}')
BLOCKED_KEY = re.compile(
    r'token|password|passwd|secret|credential|cookie|authorization|api.?key|access.?key|'
    r'headers|environment|server_payload|workspace_proposal|operation_request|request_id|'
    r'dialogue_context|confirmation|owner_lease|raw_text|image_url|image_bytes|base64|'
    r'source_url|goods_url|file_path|stable_identifier|execute|submission', re.I)
SECRET_VALUE = re.compile(
    r'\b(?:sk|sk-proj)-[A-Za-z0-9_-]{8,}|\bBearer\s+\S+|'
    r'(?<![a-z0-9])[0-9a-f]{48}(?![a-z0-9])|'
    r'(?:(?:api[ _-]?key|password|passwd|secret|cookie|密钥|密码)\s*(?:[:=：]|是|为)\s*)[^\s，。;；]+', re.I)
WORKSPACE_KEYS = {'last_products', 'last_result_shop', 'last_results', 'stage', 'last_proposal', 'category_evidence'}


def _text(value, limit=3500):
    if type(value) is not str:
        return ''
    value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
    return SECRET_VALUE.sub('[已隐藏]', value)[:limit]


def _clean(value, depth=0):
    if depth > 18:
        return None
    if type(value) is dict:
        return {key: _clean(child, depth + 1) for key, child in list(value.items())[:150]
                if type(key) is str and len(key) <= 100 and not BLOCKED_KEY.search(key)}
    if type(value) is list:
        return [_clean(child, depth + 1) for child in value[:150]]
    if type(value) is str:
        return _text(value)
    if value is None or type(value) is bool:
        return value
    if type(value) is int and abs(value) <= 2 ** 53 - 1:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    return None


def _snapshot(value):
    if type(value) is not dict or type(value.get('sha256')) is not str or not SHA.fullmatch(value['sha256']):
        return None
    return {'id': _text(value.get('id'), 200), 'generated_at': _text(value.get('generated_at'), 80),
            'sha256': value['sha256']}


def _unbound(value):
    """Remove loose product references; a self-contained fact packet keeps its proof."""
    if type(value) is dict:
        if _snapshot(value.get('snapshot')) is not None:
            return value
        return {key: _unbound(child) for key, child in value.items()
                if key not in ('observation_id', 'observation_ids', 'evidence_ids', 'products', 'candidates')}
    if type(value) is list:
        return [_unbound(child) for child in value]
    return value


def _state(source):
    if type(source) is not dict:
        raise ValueError('任务记忆格式无效。')
    result = {'goal': _text(source.get('goal'), 2000), 'history': []}
    for key in ('shop_id', 'query_shop_id', 'last_query_shop'):
        value = source.get(key)
        if key in source and (value is None or type(value) is str and SHOP.fullmatch(value)):
            result[key] = value
    history = source.get('history')
    if type(history) is list:
        result['history'] = [{'role': row['role'], 'text': _text(row['text'], 2000)}
                             for row in history[-12:] if type(row) is dict
                             and row.get('role') in ('user', 'assistant') and type(row.get('text')) is str]
    workspace = source.get('workspace_state')
    workspace = {key: _clean(value) for key, value in workspace.items() if key in WORKSPACE_KEYS} if type(workspace) is dict else {}
    if type(workspace.get('last_results')) is list:
        workspace['last_results'] = workspace['last_results'][-2:]
    if type(workspace.get('last_proposal')) is dict:
        proposal = workspace['last_proposal']
        workspace['last_proposal'] = {key: proposal[key] for key in ('tool', 'changes') if key in proposal}
        workspace['last_proposal']['status'] = 'needs_confirmation'
    else:
        workspace.pop('last_proposal', None)
    if workspace.get('stage') in ('working', 'running', 'awaiting_confirmation', 'starting', 'executing'):
        workspace['stage'] = 'needs_review'
    insight = source.get('last_insight')
    reference = _snapshot(source.get('snapshot_reference'))
    if reference is None and type(insight) is dict and insight.get('shop_id') == result.get('last_query_shop'):
        reference = _snapshot(insight.get('snapshot'))
    if reference is not None:
        result['snapshot_reference'] = reference
        ids = source.get('last_observation_ids')
        if (type(ids) is list and len(ids) <= 20
                and all(type(oid) is int and 0 < oid <= 2 ** 53 - 1 for oid in ids)
                and len(set(ids)) == len(ids)):
            result['last_observation_ids'] = ids[:]
        if type(insight) is dict and _snapshot(insight.get('snapshot')) == reference:
            result['last_insight'] = _clean(insight)
        products = workspace.get('last_products')
        allowed = set(result.get('last_observation_ids', []))
        if type(products) is list:
            workspace['last_products'] = [row for row in products[:20] if type(row) is dict
                                          and type(row.get('observation_id')) is int and row['observation_id'] in allowed]
        result_shop = workspace.get('last_result_shop')
        if type(result_shop) is not dict or result_shop.get('shop_id') != result.get('last_query_shop'):
            workspace.pop('last_result_shop', None)
            workspace.pop('last_products', None)
    else:
        workspace.pop('last_products', None)
        workspace.pop('last_result_shop', None)
        # Directory/plan conclusions remain useful without a product snapshot.
        # Remove loose card references from their generic result projections.
        workspace = _unbound(workspace)
    evidence = workspace.get('category_evidence')
    if (type(evidence) is not dict or evidence.get('tool') != 'shop_evidence'
            or _snapshot(evidence.get('snapshot')) is None):
        workspace.pop('category_evidence', None)
    result['workspace_state'] = workspace
    return result


def _ordinary(path, *, directory=False):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise ValueError('任务记忆路径不能是链接或重定向。')
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise ValueError('任务记忆路径类型无效。')
    if not directory and info.st_nlink != 1:
        raise ValueError('任务记忆文件不能具有硬链接。')
    return info


def _time(value):
    if type(value) is not str:
        raise ValueError('任务记忆时间无效。')
    point = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if point.tzinfo is None:
        raise ValueError('任务记忆时间必须带时区。')
    return point.astimezone(timezone.utc)


def _object(pairs):
    value = {}
    for key, child in pairs:
        if key in value:
            raise ValueError('任务记忆字段重复。')
        value[key] = child
    return value


class WorkspaceMemory:
    def __init__(self, project, *, clock=None):
        self.project = Path(project).absolute() if project is not None else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()

    def _cid(self, cid):
        if type(cid) is not str or not CID.fullmatch(cid):
            raise ValueError('任务记忆编号无效。')
        return cid

    def _directory(self, create=False):
        if self.project is None:
            return None
        for path in reversed((self.project, *self.project.parents)):
            _ordinary(path, directory=True)
        directory = self.project
        for name in ('state', 'agent_workspace_memory'):
            directory = directory / name
            if not directory.exists():
                if not create:
                    return None
                directory.mkdir(mode=0o700)
            _ordinary(directory, directory=True)
        if directory.resolve() != self.project.resolve() / 'state' / 'agent_workspace_memory':
            raise ValueError('任务记忆路径超出本项目。')
        return directory

    def _read(self, path, cid):
        info = _ordinary(path)
        if info.st_size > MAX_BYTES:
            raise ValueError('任务记忆文件过大。')
        with path.open('r', encoding='utf-8') as stream:
            envelope = json.load(stream, object_pairs_hook=_object,
                                 parse_constant=lambda value: (_ for _ in ()).throw(ValueError('任务记忆数值无效。')))
        if (type(envelope) is not dict or set(envelope) != {'version', 'conversation_id', 'saved_at', 'expires_at', 'state'}
                or type(envelope['version']) is not int or envelope['version'] != VERSION
                or envelope['conversation_id'] != cid):
            raise ValueError('任务记忆包络无效。')
        saved, expires = _time(envelope['saved_at']), _time(envelope['expires_at'])
        now = self.clock()
        if saved > now + timedelta(minutes=1) or not saved < expires <= saved + TTL:
            raise ValueError('任务记忆有效期限无效。')
        return saved, None if expires <= now else _state(envelope['state'])

    def load(self, cid):
        self._cid(cid)
        with self.lock:
            directory = self._directory()
            if directory is None:
                return None
            path = directory / (cid + '.json')
            try:
                return self._read(path, cid)[1]
            except (FileNotFoundError, UnicodeError, json.JSONDecodeError, ValueError):
                # Damaged/expired context cannot grant execution permission.
                return None

    def save(self, cid, state):
        self._cid(cid)
        if self.project is None:
            return False
        clean = _state(state)
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError('任务记忆时间必须带时区。')
        envelope = {'version': VERSION, 'conversation_id': cid, 'saved_at': now.isoformat(),
                    'expires_at': (now + TTL).isoformat(), 'state': clean}
        raw = json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > MAX_BYTES:
            # The full fact packet can be reread. Preserve the user's goal,
            # dialogue and snapshot-bound product references first.
            clean['workspace_state'].pop('category_evidence', None)
            clean['workspace_state'].pop('last_results', None)
            clean.pop('last_insight', None)
            raw = json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > MAX_BYTES:
            raise ValueError('任务记忆摘要过大，请先缩小任务范围。')
        with self.lock:
            directory = self._directory(create=True)
            path = directory / (cid + '.json')
            if path.exists() or path.is_symlink():
                _ordinary(path)
            temporary = directory / ('.' + cid + '.' + secrets.token_hex(8) + '.tmp')
            try:
                with temporary.open('xb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if temporary.exists():
                    temporary.unlink()
            self._prune(directory, cid)
        return True

    def _prune(self, directory, current):
        existing = []
        for path in directory.iterdir():
            cid = path.stem
            if path.suffix != '.json' or not CID.fullmatch(cid) or cid == current:
                continue
            try:
                saved, state = self._read(path, cid)
                if state is None:
                    path.unlink()
                else:
                    existing.append((saved, path))
            except (OSError, UnicodeError, ValueError):
                continue  # Do not erase unrelated, linked, or malformed files.
        for _, path in sorted(existing, key=lambda item: (item[0], item[1].name))[:max(0, len(existing) + 1 - MAX_FILES)]:
            _ordinary(path)
            path.unlink()

    def forget(self, cid):
        self._cid(cid)
        with self.lock:
            directory = self._directory()
            if directory is None:
                return False
            path = directory / (cid + '.json')
            try:
                _ordinary(path)
            except FileNotFoundError:
                return False
            path.unlink()
            return True
