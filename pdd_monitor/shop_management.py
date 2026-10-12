"""Explicit shop labels and reversible removal, separate from source evidence.

No business database, original target, baseline, or prediction is deleted. Reads
never create files. A resolved share keeps any earlier removal until an explicit
restore, and every write is a compare-and-swap under the project maintenance gate.
"""
from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unicodedata
import uuid

from .protected_state_lock import protected_state_lock as maintenance_lock

SCHEMA_VERSION = 2
CATEGORIES = frozenset(('unclassified', 'old', 'new'))
CATEGORY_LABELS = {'unclassified': '未分类', 'old': '老店', 'new': '新店'}
CATEGORY_ID = re.compile(r'category_[0-9a-f]{24}')
CATEGORY_KEYS = {'id', 'label', 'created_at', 'revision'}
CREATE_EVENT_KEYS = {'revision', 'operation', 'category_id', 'category_name', 'recorded_at'}
RENAME_EVENT_KEYS = CREATE_EVENT_KEYS | {'previous_name'}
MAX_CUSTOM_CATEGORIES = 100
SHOP_ID = re.compile(r'shop_[0-9a-f]{24}')
TARGET_ID = re.compile(r'(?:target_[0-9a-f]{24}|observed_shop_[0-9a-f]{24})')
MANAGEMENT_KEY = re.compile(r'(?:shop_[0-9a-f]{24}|target_[0-9a-f]{24}|observed_shop_[0-9a-f]{24})')
MAX_STATE_BYTES = 4 * 1024 * 1024
ENTRY_KEYS = {'management_key', 'shop_category', 'is_deleted', 'revision',
              'created_at', 'updated_at', 'deletion_timestamp', 'restored_at',
              'schedule_blocked_since'}
EVENT_KEYS = {'revision', 'operation', 'management_key', 'target_id',
              'affected_keys', 'shop_category', 'recorded_at'}
ACTIVE = frozenset(('queued', 'running', 'awaiting_host', 'host_claiming',
                    'awaiting_browser', 'validating'))
TERMINAL = frozenset(('complete', 'failed', 'cancelled', 'missed', 'interrupted',
                     'manual_review', 'needs_login', 'needs_url', 'needs_browser',
                     'partial', 'ready'))


class ShopManagementConflict(ValueError):
    def __init__(self, current_revision):
        super().__init__('店铺管理已被其他操作更新，请刷新后重试。')
        self.current_revision = current_revision


class ShopManagementBusy(ValueError):
    pass


class ShopDeleted(ValueError):
    def __init__(self):
        super().__init__('该店铺已删除；请先在店铺管理中恢复，再进行新的查询或采集。')


def _ordinary(path, directory=False):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise ValueError('店铺管理路径不能是链接或重定向目录')
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise ValueError('店铺管理路径类型无效')
    if not directory and info.st_nlink != 1:
        raise ValueError('店铺管理文件不能有多个硬链接')
    return info


def _path(project, create=False):
    project = Path(os.path.abspath(Path(project).expanduser()))
    for ancestor in reversed((project, *project.parents)):
        _ordinary(ancestor, directory=True)
    current = project
    for part in ('state', 'competitors'):
        current = current / part
        if create:
            current.mkdir(exist_ok=True)
        if os.path.lexists(current):
            _ordinary(current, directory=True)
    path = current / 'shop_management.json'
    if os.path.lexists(path):
        _ordinary(path)
    return path


def _time(value):
    if not isinstance(value, str):
        raise ValueError('店铺管理时间必须带时区')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('店铺管理时间必须带时区')
    return result


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('店铺管理状态不能有重复字段')
        value[key] = item
    return value


def category_name(value):
    if not isinstance(value, str) or any(unicodedata.category(char).startswith('C') for char in value):
        raise ValueError('分类名称不能含控制字符')
    name = ' '.join(unicodedata.normalize('NFKC', value).split())
    if not 1 <= len(name) <= 24:
        raise ValueError('分类名称需为 1–24 个字')
    if name == '全部分类':
        raise ValueError('请换一个分类名称')
    return name


def management_categories(state):
    """Public registry, independent of shop identity and business evidence."""
    return [{'id': key, 'label': label} for key, label in CATEGORY_LABELS.items()] + [
        {'id': row['id'], 'label': row['label']} for row in state.get('categories', [])]


def _validate(value):
    if not isinstance(value, dict) or type(value.get('schema_version')) is not int or value['schema_version'] not in (1, SCHEMA_VERSION):
        raise ValueError('店铺管理状态版本不受支持')
    fields = {'schema_version', 'revision', 'updated_at', 'entries', 'history'}
    if value['schema_version'] == 2:
        fields.add('categories')
    if set(value) != fields:
        raise ValueError('店铺管理状态字段无效；不会自动重置')
    revision = value['revision']
    if type(revision) is not int or revision < 0 or revision > 9007199254740991:
        raise ValueError('店铺管理版本号无效')
    if not isinstance(value['entries'], dict) or not isinstance(value['history'], list):
        raise ValueError('店铺管理记录无效')
    categories = value.get('categories', [])
    if not isinstance(categories, list) or len(categories) > MAX_CUSTOM_CATEGORIES:
        raise ValueError('自定义分类记录无效')
    registered, names = {}, {label.lower() for label in CATEGORY_LABELS.values()}
    for row in categories:
        if (not isinstance(row, dict) or set(row) != CATEGORY_KEYS
                or not isinstance(row['id'], str) or not CATEGORY_ID.fullmatch(row['id'])
                or row['id'] in registered or type(row['revision']) is not int
                or not 1 <= row['revision'] <= revision
                or category_name(row['label']) != row['label'] or row['label'].lower() in names):
            raise ValueError('自定义分类身份或名称无效')
        _time(row['created_at'])
        registered[row['id']] = row
        names.add(row['label'].lower())
    if revision == 0:
        if value['updated_at'] is not None or value['entries'] or value['history'] or categories:
            raise ValueError('店铺管理初始状态无效')
        return value
    latest = _time(value['updated_at'])
    if len(value['history']) != revision:
        raise ValueError('店铺管理操作历史不连续')
    previous, known_categories = None, set(CATEGORIES)
    historical_names = dict(CATEGORY_LABELS)
    for number, event in enumerate(value['history'], 1):
        if not isinstance(event, dict) or type(event.get('revision')) is not int or event['revision'] != number:
            raise ValueError('店铺管理操作历史无效')
        if event.get('operation') == 'category_create':
            record = registered.get(event.get('category_id')) if isinstance(event.get('category_id'), str) else None
            if (set(event) != CREATE_EVENT_KEYS or not record or event['category_id'] in known_categories
                    or record['revision'] != number or category_name(event['category_name']) != event['category_name']
                    or event['category_name'].lower() in {name.lower() for name in historical_names.values()}
                    or record['created_at'] != event['recorded_at']):
                raise ValueError('分类创建历史与登记记录不一致')
            known_categories.add(event['category_id'])
            historical_names[event['category_id']] = event['category_name']
        elif event.get('operation') == 'category_rename':
            cid = event.get('category_id')
            if (set(event) != RENAME_EVENT_KEYS or not isinstance(cid, str) or cid not in registered
                    or cid not in known_categories or event['previous_name'] != historical_names[cid]
                    or category_name(event['category_name']) != event['category_name']
                    or event['category_name'].lower() in {name.lower() for key, name in historical_names.items() if key != cid}):
                raise ValueError('分类改名历史与登记记录不一致')
            historical_names[cid] = event['category_name']
        elif (set(event) != EVENT_KEYS
                or event['operation'] not in ('category', 'delete', 'restore')
                or not isinstance(event['management_key'], str)
                or not MANAGEMENT_KEY.fullmatch(event['management_key'])
                or not isinstance(event['target_id'], str) or not TARGET_ID.fullmatch(event['target_id'])
                or not isinstance(event['shop_category'], str) or event['shop_category'] not in known_categories
                or not isinstance(event['affected_keys'], list) or not event['affected_keys']
                or any(not isinstance(key, str) or not MANAGEMENT_KEY.fullmatch(key)
                       for key in event['affected_keys'])
                or len(event['affected_keys']) != len(set(event['affected_keys']))):
            raise ValueError('店铺管理操作历史无效')
        at = _time(event['recorded_at'])
        if previous is not None and at < previous:
            raise ValueError('店铺管理历史时间顺序无效')
        previous = at
    if previous != latest:
        raise ValueError('店铺管理更新时间不匹配')
    if known_categories != set(CATEGORIES) | set(registered):
        raise ValueError('分类创建历史缺失')
    if any(row['label'] != historical_names[key] for key, row in registered.items()):
        raise ValueError('分类名称与历史不一致')
    for key, entry in value['entries'].items():
        if (not isinstance(key, str) or not MANAGEMENT_KEY.fullmatch(key)
                or not isinstance(entry, dict) or set(entry) != ENTRY_KEYS
                or entry['management_key'] != key or not isinstance(entry['shop_category'], str)
                or entry['shop_category'] not in known_categories
                or type(entry['is_deleted']) is not bool or type(entry['revision']) is not int
                or not 1 <= entry['revision'] <= revision):
            raise ValueError('店铺管理条目身份或字段无效')
        created, updated = _time(entry['created_at']), _time(entry['updated_at'])
        if updated < created or updated > latest:
            raise ValueError('店铺管理条目时间顺序无效')
        deleted = entry['deletion_timestamp']
        if entry['is_deleted'] != (deleted is not None):
            raise ValueError('店铺删除时间与状态不一致')
        for at in (deleted, entry['restored_at']):
            if at is not None and not created <= _time(at) <= updated:
                raise ValueError('店铺管理操作时间无效')
        blocked = entry['schedule_blocked_since']
        if blocked is not None and _time(blocked) > updated:
            raise ValueError('店铺定时暂停时间无效')
        if deleted is not None and (blocked is None or _time(blocked) < _time(deleted)):
            raise ValueError('已删除店铺缺少原定时暂停记录')
    return value


def load_shop_management(project):
    """Return (validated state, fingerprints) without creating any files."""
    path = _path(project)
    if not path.exists():
        return {'schema_version': SCHEMA_VERSION, 'revision': 0, 'updated_at': None,
                'entries': {}, 'history': [], 'categories': []}, {}
    info = _ordinary(path)
    if not 0 < info.st_size <= MAX_STATE_BYTES:
        raise ValueError('店铺管理状态大小无效')
    raw = path.read_bytes()
    if len(raw) != info.st_size:
        raise ValueError('店铺管理状态读取期间已变化')
    value = _validate(json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs,
                                 parse_constant=lambda item: (_ for _ in ()).throw(ValueError('非法数值'))))
    if path.read_bytes() != raw:
        raise ValueError('店铺管理状态读取期间已变化')
    # Validate v1 exactly before upgrading in memory. A read never rewrites it.
    if value['schema_version'] == 1:
        value = {**value, 'schema_version': SCHEMA_VERSION, 'categories': []}
    return value, {str(path): hashlib.sha256(raw).hexdigest()}


def management_key(target):
    if not isinstance(target, dict):
        raise ValueError('店铺目录条目无效')
    target_id = target.get('target_id')
    if not isinstance(target_id, str) or not TARGET_ID.fullmatch(target_id):
        raise ValueError('店铺目录需要准确目标编号')
    shop = target.get('shop_id')
    if shop is not None and (not isinstance(shop, str) or not SHOP_ID.fullmatch(shop)):
        raise ValueError('店铺目录的稳定身份无效')
    known = (shop is not None and not target.get('identity_conflict')
             and target.get('status') != 'needs_identity'
             and target.get('identity_status') in ('stable_url', 'observed_source'))
    if target_id.startswith('observed_') and shop is not None and target_id != 'observed_' + shop:
        raise ValueError('历史店铺目标与稳定身份不一致')
    return shop if known else target_id


def _groups(targets):
    if callable(targets):
        targets = targets()
    if not isinstance(targets, list):
        raise ValueError('店铺管理需要完整实时目录')
    by_target, groups = {}, {}
    for row in targets:
        key = management_key(row)
        target_id = row['target_id']
        if target_id in by_target:
            raise ValueError('店铺目录有重复目标身份')
        by_target[target_id] = (row, key)
        groups.setdefault(key, set()).update((key, target_id))
    return targets, by_target, groups


def _fields(state, key, keys):
    own = [state['entries'][alias] for alias in keys if alias in state['entries']]
    latest = max(own, key=lambda row: row['revision'], default=None)
    deleted = [entry for entry in own if entry['is_deleted']]
    return {'management_key': key, 'management_revision': state['revision'],
            'shop_category': latest['shop_category'] if latest else 'unclassified',
            'is_deleted': bool(deleted),
            'deletion_timestamp': max((entry['deletion_timestamp'] for entry in deleted), default=None),
            'schedule_blocked_since': max((entry['schedule_blocked_since'] for entry in own
                                           if entry['schedule_blocked_since'] is not None), default=None),
            'can_manage': True, 'can_delete': True, 'management_block_reason': None}


def apply_shop_management(project, targets):
    """Keep every original row and annotate it; callers choose visible views."""
    state, _ = load_shop_management(project)
    rows, _, groups = _groups(targets)
    result = []
    for row in rows:
        key = management_key(row)
        projected = deepcopy(row)
        projected.update(_fields(state, key, groups[key]))
        result.append(projected)
    return result


def _default_active_check(project, keys, shop_id):
    """Fail closed for saved active jobs or any unreleased collection lease."""
    path = _local_path(project, 'state/local_collection/settings.json')
    if os.path.lexists(path):
        _ordinary(path)
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ShopManagementBusy('采集状态过大，无法确认店铺空闲。')
        value = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_pairs)
        if not isinstance(value, dict) or type(value.get('version')) is not int or value.get('version') != 1:
            raise ShopManagementBusy('采集状态无法核实，暂不能删除店铺。')
        for name in ('jobs', 'onboardings'):
            rows = value.get(name, [])
            if not isinstance(rows, list):
                raise ShopManagementBusy('采集状态无法核实，暂不能删除店铺。')
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get('status'), str):
                    raise ShopManagementBusy('采集任务状态未知，暂不能删除店铺。')
                own = (row.get('target_id') in keys or row.get('resolved_target_id') in keys
                       or shop_id is not None and row.get('shop_id') == shop_id)
                unknown_scope = not row.get('target_id') and not row.get('shop_id')
                if ((own or unknown_scope) and
                        (row['status'] in ACTIVE or row.get('host_status_unavailable') is True
                         or row.get('host_attempt_open') is True or row['status'] not in TERMINAL)):
                    raise ShopManagementBusy('该店铺仍有采集或身份核验任务，请等待完成或先取消任务。')
    journal = _local_path(project, 'state/collection_attempts/journal.sqlite3')
    if os.path.lexists(journal):
        _ordinary(journal)
        # Read just the lease; always close even when corrupt SQLite fails during
        # its very first PRAGMA. Never initialize or repair an unknown journal.
        with closing(sqlite3.connect(journal.absolute().as_uri() + '?mode=ro',
                                     uri=True, timeout=3)) as connection:
            connection.execute('PRAGMA query_only=ON')
            if connection.execute('PRAGMA user_version').fetchone()[0] not in (1, 2):
                raise ShopManagementBusy('采集日志版本未知，暂不能删除店铺。')
            if connection.execute('SELECT attempt_id FROM active_lock LIMIT 1').fetchone() is not None:
                raise ShopManagementBusy('采集独占仍未释放，不能删除店铺；不会跳过未知或过期锁。')


def _local_path(project, relative):
    current = Path(project)
    parts = Path(relative).parts
    for number, part in enumerate(parts):
        current = current / part
        if os.path.lexists(current):
            _ordinary(current, directory=number < len(parts) - 1)
    return current


def _atomic(path, value):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n', dir=path.parent,
                                         suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
            if stream.tell() > MAX_STATE_BYTES:
                raise ValueError('店铺管理状态超过允许大小，原记录保留。')
            stream.flush()
            os.fsync(stream.fileno())
        _path(path.parents[2])
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def create_shop_category(project, payload, *, now=None):
    """Create only registry metadata with the same revision gate as shop edits."""
    if (not isinstance(payload, dict) or set(payload) != {'operation', 'category_name', 'expected_revision'}
            or payload['operation'] != 'category_create'):
        raise ValueError('新增分类请求字段无效')
    name, expected = category_name(payload['category_name']), payload['expected_revision']
    if type(expected) is not int or not 0 <= expected <= 9007199254740991:
        raise ValueError('expected_revision 必须为安全非负整数')
    with maintenance_lock(project, blocking=False):
        state, _ = load_shop_management(project)
        if state['revision'] != expected:
            raise ShopManagementConflict(state['revision'])
        existing = next((row for row in management_categories(state) if row['label'].lower() == name.lower()), None)
        unchanged = existing is not None
        if not unchanged:
            if len(state['categories']) >= MAX_CUSTOM_CATEGORIES:
                raise ValueError('最多可保存 100 个自定义分类')
            at = now or datetime.now(timezone.utc)
            if not isinstance(at, datetime) or at.tzinfo is None:
                raise ValueError('分类写入时间必须带时区')
            if state['updated_at'] is not None and at < _time(state['updated_at']):
                raise ValueError('店铺管理时间不能倒退')
            stamp = at.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
            state = deepcopy(state)
            revision, category_id = state['revision'] + 1, 'category_' + uuid.uuid4().hex[:24]
            existing = {'id': category_id, 'label': name}
            state['categories'].append({**existing, 'created_at': stamp, 'revision': revision})
            state['history'].append({'revision': revision, 'operation': 'category_create',
                                     'category_id': category_id, 'category_name': name, 'recorded_at': stamp})
            state.update(revision=revision, updated_at=stamp)
            _validate(state)
            _atomic(_path(project, create=True), state)
        return {'status': 'unchanged' if unchanged else 'saved', 'operation': 'category_create',
                'category_id': existing['id'], 'category_name': existing['label'],
                'management_revision': state['revision'], 'history_deleted': False,
                'website_collection_performed': False, 'baseline_changed': False,
                'prediction_ledger_changed': False}


def set_shop_management(project, targets, payload, *, active_check=None, now=None):
    """Persist explicit category/delete/restore against one exact catalog row.

    Supply a callable catalog to refresh it inside the gate. If also taking a
    CollectionService lock, the caller must acquire maintenance before that lock.
    The optional active callback returns literal False only when safely idle.
    """
    base = {'operation', 'management_key', 'target_id', 'expected_revision'}
    if not isinstance(payload, dict) or set(payload) not in (base, base | {'shop_category'}):
        raise ValueError('店铺管理请求字段无效')
    operation, key, target_id = payload['operation'], payload['management_key'], payload['target_id']
    expected = payload['expected_revision']
    if operation not in ('category', 'delete', 'restore'):
        raise ValueError('店铺管理操作无效')
    if (not isinstance(key, str) or not MANAGEMENT_KEY.fullmatch(key)
            or not isinstance(target_id, str) or not TARGET_ID.fullmatch(target_id)):
        raise ValueError('店铺管理必须指定准确店铺和目标编号')
    if type(expected) is not int or not 0 <= expected <= 9007199254740991:
        raise ValueError('expected_revision 必须为安全非负整数')
    if (operation == 'category') != ('shop_category' in payload):
        raise ValueError('仅分类操作需要 shop_category')
    if operation == 'category' and not isinstance(payload['shop_category'], str):
        raise ValueError('请选择已保存的店铺分类')
    if active_check is not None and not callable(active_check):
        raise ValueError('店铺忙碌检查必须是函数')
    with maintenance_lock(project, blocking=False):
        rows, by_target, groups = _groups(targets)
        if target_id not in by_target:
            raise ValueError('该店铺目标不存在，请刷新店铺目录。')
        target, canonical = by_target[target_id]
        if canonical != key:
            raise ValueError('店铺身份已变化，请刷新后按准确店铺重试。')
        state, _ = load_shop_management(project)
        if state['revision'] != expected:
            raise ShopManagementConflict(state['revision'])
        if operation == 'category' and payload['shop_category'] not in {row['id'] for row in management_categories(state)}:
            raise ValueError('该分类尚未保存，请刷新分类列表')
        current = _fields(state, key, groups[key])
        if operation == 'delete':
            if active_check is not None:
                active = active_check(target, frozenset(groups[key]))
                if active is not False:
                    raise ShopManagementBusy('该店铺任务仍活跃或无法确认空闲，暂不能删除。')
            try:
                _default_active_check(project, groups[key], target.get('shop_id'))
            except ShopManagementBusy:
                raise
            except (OSError, ValueError, sqlite3.Error) as error:
                raise ShopManagementBusy('采集状态或独占锁无法核实，暂不能删除店铺。') from error
        category = payload.get('shop_category', current['shop_category'])
        unchanged = ((operation == 'category' and category == current['shop_category'])
                     or (operation == 'delete' and current['is_deleted'])
                     or (operation == 'restore' and not current['is_deleted']))
        if not unchanged:
            at = now or datetime.now(timezone.utc)
            if not isinstance(at, datetime) or at.tzinfo is None:
                raise ValueError('店铺管理写入时间必须带时区')
            if state['updated_at'] is not None and at < _time(state['updated_at']):
                raise ValueError('店铺管理时间不能倒退')
            stamp = at.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
            state = deepcopy(state)
            revision = state['revision'] + 1
            affected = ({key} | ({alias for alias in groups[key] if alias in state['entries']}
                                if operation == 'restore' else set()))
            for alias in sorted(affected):
                previous = state['entries'].get(alias)
                entry = deepcopy(previous) if previous else {
                    'management_key': alias, 'shop_category': current['shop_category'], 'is_deleted': False,
                    'revision': revision, 'created_at': stamp, 'updated_at': stamp,
                    'deletion_timestamp': None, 'restored_at': None,
                    'schedule_blocked_since': current['schedule_blocked_since']}
                entry.update(revision=revision, updated_at=stamp, shop_category=category)
                if operation == 'delete':
                    entry.update(is_deleted=True, deletion_timestamp=stamp, schedule_blocked_since=stamp)
                elif operation == 'restore':
                    entry.update(is_deleted=False, deletion_timestamp=None, restored_at=stamp)
                state['entries'][alias] = entry
            state.update(revision=revision, updated_at=stamp)
            state['history'].append({'revision': revision, 'operation': operation,
                                     'management_key': key, 'target_id': target_id,
                                     'affected_keys': sorted(affected), 'shop_category': category,
                                     'recorded_at': stamp})
            _validate(state)
            _atomic(_path(project, create=True), state)
        result = _fields(state, key, groups[key])
        return {'status': 'unchanged' if unchanged else 'saved', 'operation': operation,
                'target_id': target_id, 'shop_id': target.get('shop_id'), **result,
                'history_deleted': False, 'website_collection_performed': False,
                'baseline_changed': False, 'prediction_ledger_changed': False}


def rename_shop_category(project, payload, *, now=None):
    """Rename a custom label without changing its ID or any shop membership."""
    if (type(payload) is not dict or set(payload) != {'operation', 'category_id', 'category_name', 'expected_revision'}
            or payload['operation'] != 'category_rename'):
        raise ValueError('分类改名请求字段无效')
    cid, expected = payload['category_id'], payload['expected_revision']
    name = category_name(payload['category_name'])
    if type(cid) is not str or not CATEGORY_ID.fullmatch(cid):
        raise ValueError('请选择已保存的自定义分类；系统分类不能改名。')
    if type(expected) is not int or not 0 <= expected <= 9007199254740991:
        raise ValueError('分类版本无效')
    with maintenance_lock(project, blocking=False):
        state, _ = load_shop_management(project)
        if state['revision'] != expected:
            raise ShopManagementConflict(state['revision'])
        record = next((row for row in state['categories'] if row['id'] == cid), None)
        if record is None:
            raise ValueError('分类已不存在，请重新核对。')
        if any(row['id'] != cid and row['label'].lower() == name.lower() for row in management_categories(state)):
            raise ValueError('已有同名分类，请选择其他名称。')
        old_name = record['label']
        if old_name != name:
            stamp = _write_stamp(state, now)
            state = deepcopy(state)
            next(row for row in state['categories'] if row['id'] == cid)['label'] = name
            revision = state['revision'] + 1
            state['history'].append(dict(revision=revision, operation='category_rename', category_id=cid,
                                         category_name=name, previous_name=old_name, recorded_at=stamp))
            state.update(revision=revision, updated_at=stamp)
            _validate(state)
            _atomic(_path(project, create=True), state)
        return dict(status='saved' if old_name != name else 'unchanged', operation='category_rename',
                    category_id=cid, category_name=name, previous_name=old_name,
                    management_revision=state['revision'], website_collection_performed=False,
                    history_deleted=False)


def _write_stamp(state, now=None):
    at = now or datetime.now(timezone.utc)
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise ValueError('店铺管理写入时间必须带时区')
    if state['updated_at'] is not None and at < _time(state['updated_at']):
        raise ValueError('店铺管理时间不能倒退')
    return at.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def set_shop_categories(project, targets, payload, *, evidence_check=None, now=None):
    """Validate the complete proposal, then save all classifications atomically.

    One compare-and-swap and one file replacement preserve the existing per-shop
    history format. Its revision advances once per changed shop, not per write.
    Evidence validation, when supplied, runs inside the maintenance gate before
    any state mutation. The caller retains the separate confirmation boundary.
    """
    if (type(payload) is not dict or set(payload) != {'operation', 'expected_revision', 'changes'}
            or payload['operation'] != 'category_batch'):
        raise ValueError('批量分类请求字段无效')
    expected, changes = payload['expected_revision'], payload['changes']
    if type(expected) is not int or not 0 <= expected <= 9007199254740991:
        raise ValueError('分类版本无效')
    fields = {'management_key', 'target_id', 'shop_id', 'shop_category', 'expected_category', 'evidence_ids'}
    if (type(changes) is not list or not 1 <= len(changes) <= 100
            or any(type(row) is not dict or set(row) != fields for row in changes)):
        raise ValueError('请选择需要保存分类的具体店铺。')
    if evidence_check is not None and not callable(evidence_check):
        raise ValueError('分类证据核验器无效')
    seen = set()
    for change in changes:
        sid = change['shop_id']
        if (type(sid) is not str or not SHOP_ID.fullmatch(sid) or sid in seen
                or change['management_key'] != sid
                or type(change['target_id']) is not str or not TARGET_ID.fullmatch(change['target_id'])
                or type(change['shop_category']) is not str or type(change['expected_category']) is not str
                or type(change['evidence_ids']) is not list or len(change['evidence_ids']) > 50
                or any(type(oid) is not int or not 1 <= oid <= 9007199254740991 for oid in change['evidence_ids'])
                or len(set(change['evidence_ids'])) != len(change['evidence_ids'])):
            raise ValueError('批量分类的店铺身份或证据无效')
        seen.add(sid)
    with maintenance_lock(project, blocking=False):
        _, by_target, groups = _groups(targets)
        state, _ = load_shop_management(project)
        if state['revision'] != expected:
            raise ShopManagementConflict(state['revision'])
        categories = {row['id'] for row in management_categories(state)}
        checked = []
        for change in changes:
            item = by_target.get(change['target_id'])
            if item is None or item[1] != change['shop_id'] or item[0].get('shop_id') != change['shop_id']:
                raise ValueError('店铺身份已变化，请重新审查分类。')
            current = _fields(state, change['shop_id'], groups[change['shop_id']])
            if current['is_deleted']:
                raise ShopDeleted()
            if current['shop_category'] != change['expected_category'] or change['shop_category'] not in categories:
                raise ValueError('分类或店铺归属已变化，请重新审查。')
            checked.append((change, current))
        if evidence_check is not None and evidence_check(deepcopy(changes)) is not True:
            raise ValueError('分类证据已变化，请重新审查。')
        actual = [(change, current) for change, current in checked if current['shop_category'] != change['shop_category']]
        if actual:
            stamp = _write_stamp(state, now)
            state = deepcopy(state)
            for change, current in actual:
                key, revision = change['shop_id'], state['revision'] + 1
                entry = deepcopy(state['entries'].get(key)) or dict(management_key=key, shop_category=current['shop_category'],
                    is_deleted=False, revision=revision, created_at=stamp, updated_at=stamp,
                    deletion_timestamp=None, restored_at=None, schedule_blocked_since=current['schedule_blocked_since'])
                entry.update(shop_category=change['shop_category'], revision=revision, updated_at=stamp)
                state['entries'][key] = entry
                state['history'].append(dict(revision=revision, operation='category', management_key=key,
                    target_id=change['target_id'], affected_keys=[key], shop_category=change['shop_category'], recorded_at=stamp))
                state.update(revision=revision, updated_at=stamp)
            _validate(state)
            _atomic(_path(project, create=True), state)
        return dict(status='saved' if actual else 'unchanged', operation='category_batch',
                    management_revision=state['revision'], changed_count=len(actual),
                    changes=[dict(shop_id=change['shop_id'], before=current['shop_category'], after=change['shop_category'])
                             for change, current in checked], website_collection_performed=False, history_deleted=False)


def management_fields_for_shop(project, shop_id, *, targets=None):
    """Resolve effective metadata for a known scope using only small state.

    In particular, a pending share's previous deletion/restore must still block
    its old schedule when that share later resolves to an existing stable shop.
    """
    if not isinstance(shop_id, str) or not shop_id:
        raise ValueError('店铺编号无效')
    state, _ = load_shop_management(project)
    keys = {shop_id, 'observed_' + shop_id}
    if targets is not None or any(not SHOP_ID.fullmatch(key) for key in state['entries']):
        if targets is None:
            from .competitor_registry import build_targets
            targets, _ = build_targets(project, [])
        _, _, groups = _groups(targets)
        keys.update(groups.get(shop_id, ()))
    return _fields(state, shop_id, keys)


def require_active_shop(project, shop_id, *, targets=None):
    """Light read-only new-operation gate; original identity validation remains."""
    if not isinstance(shop_id, str) or not shop_id:
        raise ValueError('店铺编号无效')
    state, _ = load_shop_management(project)
    canonical = state['entries'].get(shop_id)
    observed = state['entries'].get('observed_' + shop_id)
    if (canonical and canonical['is_deleted']) or (observed and observed['is_deleted']):
        raise ShopDeleted()
    if not any(entry['is_deleted'] and not SHOP_ID.fullmatch(key)
               for key, entry in state['entries'].items()):
        return
    if management_fields_for_shop(project, shop_id, targets=targets)['is_deleted']:
        raise ShopDeleted()


def require_active_target(project, target_id, targets=None, *, allow_unknown=False):
    """Block removed shares/aliases; unknown targets need explicit preflight use.

    Only registration prechecks pass allow_unknown=True: their newly derived
    candidate ID does not exist yet. This does not restore a known removed
    target, nor permit a known verified alias of a removed shop. Execution and
    existing task guards keep the strict default requiring a registered target.
    """
    if type(allow_unknown) is not bool:
        raise ValueError('allow_unknown 必须为布尔值')
    if not isinstance(target_id, str) or not TARGET_ID.fullmatch(target_id):
        raise ValueError('目标编号无效')
    state, _ = load_shop_management(project)
    own = state['entries'].get(target_id)
    if own and own['is_deleted']:
        raise ShopDeleted()
    if allow_unknown and not any(entry['is_deleted'] for entry in state['entries'].values()):
        return
    if targets is None:
        from .competitor_registry import build_targets
        targets, _ = build_targets(project, [])
    _, by_target, groups = _groups(targets)
    if target_id not in by_target:
        if allow_unknown:
            return
        raise ValueError('该店铺目标不存在，请刷新店铺目录。')
    _, key = by_target[target_id]
    if _fields(state, key, groups[key])['is_deleted']:
        raise ShopDeleted()
