"""Evidence-backed market calendar, stored separately from shop and image data.

This module never makes network requests. Evidence and follow-up notes have
separate, append-only histories; the current view is only a set of pointers.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from urllib.parse import urlsplit

from .protected_state_lock import protected_state_lock as maintenance_lock


BEIJING = timezone(timedelta(hours=8))
SCHEMA_VERSION = 1
MAX_RECORDS = 5000
MAX_IMPORT_RECORDS = 100
MAX_VERSIONS_PER_RECORD = 200
MAX_TOTAL_VERSIONS = 100000
MAX_DATABASE_BYTES = 256 * 1024 * 1024
MAX_REQUEST_BYTES = 512 * 1024
QUERY_IDS = ('market_research_records', 'market_research_summary')
CAVEAT = ('公开活动、联名与角色生日只作为产品筹备时间线索；来源核实不代表完整市场覆盖、'
          '角色热度排名或商用授权。热度说明保留文字依据，不生成销量或热度分数。')
EVIDENCE_FIELDS = ('record_id', 'kind', 'title', 'ip_name', 'ip_category', 'character_name',
                   'brand_name', 'market', 'start_date', 'end_date', 'birthday_month_day',
                   'date_precision', 'verification', 'source_url', 'source_name',
                   'source_published_at', 'checked_at', 'evidence_summary', 'heat_note')
FOLLOWUP_FIELDS = ('product_notes', 'lead_days', 'followup_state')
KINDS = ('activity', 'collab', 'birthday')


class ResearchUnavailable(RuntimeError):
    """The existing research database cannot be safely read or written."""


class RevisionConflict(ValueError):
    def __init__(self, revision):
        self.revision = revision
        super().__init__('研究记录已更新，请先刷新后重新保存。')


class RecordConflict(ValueError):
    def __init__(self, record_id, revision):
        self.record_id, self.revision = record_id, revision
        super().__init__('同一研究对象已有来源记录，请先刷新核对；修订须明确指定已有record_id，原证据已保留。')


def _now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False)


def _sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _text(value, field, maximum, *, nullable=False, required=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f'{field}必须为不超过{maximum}字的文字。')
    value = value.strip()
    if any(ord(c) < 32 and c not in '\n\t' for c in value) or '\x7f' in value:
        raise ValueError(f'{field}含不允许的控制字符。')
    if required and not value:
        raise ValueError(f'{field}不能为空。')
    return value or (None if nullable else '')


def _enum(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f'{field}取值无效。')
    return value


def _timestamp(value, field, *, nullable=False, allow_date=False):
    if value is None and nullable:
        return None
    value = _text(value, field, 40, required=True)
    try:
        if allow_date and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value).isoformat()
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value):
            raise ValueError()
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        raise ValueError(f'{field}必须是有效ISO日期时间并包含时区。') from None


def _url(value):
    value = _text(value, 'source_url', 2048, required=True)
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value) or '\\' in value:
        raise ValueError('来源链接不安全。')
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            raise ValueError()
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError()
        if '%' in parsed.netloc or not parsed.netloc:
            raise ValueError()
    except ValueError:
        raise ValueError('来源链接须为不含账号密码的HTTP或HTTPS链接。') from None
    return value


def _event_date(value, precision, field):
    if value is None:
        return None
    value = _text(value, field, 10, required=True)
    try:
        if precision == 'day' and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value).isoformat()
        if precision == 'month' and re.fullmatch(r'\d{4}-\d{2}', value):
            date.fromisoformat(value + '-01')
            return value
    except ValueError:
        pass
    raise ValueError(f'{field}与日期精度不符或日期无效。')


def _birthday(value):
    if value is None:
        return None
    value = _text(value, 'birthday_month_day', 5, required=True)
    if not re.fullmatch(r'\d{2}-\d{2}', value):
        raise ValueError('生日只保存MM-DD，不猜测年份或农历。')
    try:
        date.fromisoformat('2000-' + value)
    except ValueError:
        raise ValueError('生日月日无效。') from None
    return value


def _revision(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError('expected_revision必须为非负整数。')
    return value


def _followup(payload):
    notes = _text(payload.get('product_notes', ''), 'product_notes', 4000)
    lead = payload.get('lead_days', 21)
    if isinstance(lead, bool) or not isinstance(lead, int) or not 0 <= lead <= 365:
        raise ValueError('lead_days必须为0至365的整数。')
    state = _enum(payload.get('followup_state', 'watching'), 'followup_state',
                  ('watching', 'planning', 'done', 'dismissed'))
    return {'product_notes': notes, 'lead_days': lead, 'followup_state': state}


def normalize_record(payload):
    """Validate source fields and return an immutable evidence/follow-up pair."""
    if not isinstance(payload, dict) or set(payload) - set(EVIDENCE_FIELDS + FOLLOWUP_FIELDS):
        raise ValueError('研究记录包含未知字段或格式无效。')
    result = {'kind': _enum(payload.get('kind'), 'kind', KINDS),
              'title': _text(payload.get('title'), 'title', 240, required=True),
              'ip_name': _text(payload.get('ip_name'), 'ip_name', 120, required=True),
              'ip_category': _enum(payload.get('ip_category'), 'ip_category', ('game', 'anime', 'donghua', 'other')),
              'character_name': _text(payload.get('character_name'), 'character_name', 120, nullable=True),
              'brand_name': _text(payload.get('brand_name'), 'brand_name', 120, nullable=True),
              'market': _text(payload.get('market'), 'market', 120, required=True),
              'birthday_month_day': _birthday(payload.get('birthday_month_day')),
              'verification': _enum(payload.get('verification'), 'verification', ('verified', 'pending', 'conflicting')),
              'source_url': _url(payload.get('source_url')),
              'source_name': _text(payload.get('source_name'), 'source_name', 180, required=True),
              'source_published_at': _timestamp(payload.get('source_published_at'), 'source_published_at', nullable=True, allow_date=True),
              'checked_at': _timestamp(payload.get('checked_at'), 'checked_at', nullable=True),
              'evidence_summary': _text(payload.get('evidence_summary'), 'evidence_summary', 6000, required=True),
              'heat_note': _text(payload.get('heat_note', ''), 'heat_note', 2000)}
    default_precision = 'day' if result['birthday_month_day'] else 'unknown'
    precision = _enum(payload.get('date_precision', default_precision), 'date_precision', ('day', 'month', 'unknown'))
    result['date_precision'] = precision
    if result['verification'] != 'pending' and result['checked_at'] is None:
        raise ValueError('已核实或存在冲突的记录须填写实际来源检查时间。')
    result['start_date'] = _event_date(payload.get('start_date'), precision, 'start_date')
    result['end_date'] = _event_date(payload.get('end_date'), precision, 'end_date')
    if result['kind'] == 'birthday':
        if not result['character_name'] or result['start_date'] or result['end_date']:
            raise ValueError('角色生日须填写角色名，活动日期保持为空。')
        if (result['birthday_month_day'] and precision != 'day') or (not result['birthday_month_day'] and precision != 'unknown'):
            raise ValueError('生日有月日时精度为day，月日未知时精度为unknown。')
    elif result['birthday_month_day']:
        raise ValueError('非生日记录不能填写生日月日。')
    if result['start_date'] and result['end_date'] and result['start_date'] > result['end_date']:
        raise ValueError('结束日期不能早于开始日期。')
    identity = ([result[k] for k in ('kind', 'ip_name', 'character_name')]
                if result['kind'] == 'birthday' else
                [result[k] for k in ('kind', 'ip_name', 'title', 'brand_name', 'market', 'source_url')])
    generated_id = result['kind'] + '_' + _sha(_canonical(identity))[:32]
    record_id = payload.get('record_id', generated_id)
    if not isinstance(record_id, str) or not re.fullmatch(result['kind'] + r'_[0-9a-f]{32}', record_id):
        raise ValueError('record_id格式无效。')
    result['record_id'] = record_id
    return result, _followup(payload), generated_id


def _ordinary(path, *, directory=False):
    attributes = path.lstat()
    if path.is_symlink() or getattr(attributes, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
        raise ResearchUnavailable('研究数据库路径不能使用链接或重解析点。')
    if not (stat.S_ISDIR(attributes.st_mode) if directory else stat.S_ISREG(attributes.st_mode)):
        raise ResearchUnavailable('研究数据库路径类型无效。')
    if not directory and attributes.st_nlink != 1:
        raise ResearchUnavailable('研究数据库必须是独立普通文件。')


def database_path(project, *, create=False):
    project = Path(os.path.abspath(Path(project).expanduser()))
    for ancestor in reversed((project, *project.parents)):
        _ordinary(ancestor, directory=True)
    current = project
    for name in ('state', 'market_research'):
        current = current / name
        if create:
            current.mkdir(exist_ok=True)
        if os.path.lexists(current):
            _ordinary(current, directory=True)
    path = current / 'research.sqlite3'
    if os.path.lexists(path):
        _ordinary(path)
        if path.stat().st_size > MAX_DATABASE_BYTES:
            raise ResearchUnavailable('研究数据库超过本机读取上限。')
    for suffix in ('-wal', '-shm'):
        if os.path.lexists(str(path) + suffix):
            raise ResearchUnavailable('研究数据库出现WAL旁文件，需要人工复核。')
    return path


SCHEMA = (
    'CREATE TABLE research_meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1), schema_version INTEGER NOT NULL, revision INTEGER NOT NULL CHECK(revision>=0))',
    'CREATE TABLE research_records (record_id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL)',
    'CREATE TABLE research_versions (record_id TEXT NOT NULL REFERENCES research_records(record_id), version INTEGER NOT NULL CHECK(version>0), content_sha256 TEXT NOT NULL, evidence_json TEXT NOT NULL, saved_at TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(record_id,version))',
    'CREATE TABLE research_current (record_id TEXT PRIMARY KEY, version INTEGER NOT NULL, FOREIGN KEY(record_id,version) REFERENCES research_versions(record_id,version))',
    'CREATE TABLE research_followup_versions (record_id TEXT NOT NULL REFERENCES research_records(record_id), version INTEGER NOT NULL CHECK(version>0), followup_json TEXT NOT NULL, saved_at TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(record_id,version))',
    'CREATE TABLE research_followup_current (record_id TEXT PRIMARY KEY, version INTEGER NOT NULL, FOREIGN KEY(record_id,version) REFERENCES research_followup_versions(record_id,version))',
)
CURRENT_SQL = '''SELECT e.evidence_json, e.version, e.content_sha256, e.saved_at,
 f.followup_json, f.version, f.saved_at, r.created_at
 FROM research_current c
 JOIN research_records r ON r.record_id=c.record_id
 JOIN research_versions e ON e.record_id=c.record_id AND e.version=c.version
 JOIN research_followup_current fc ON fc.record_id=c.record_id
 JOIN research_followup_versions f ON f.record_id=fc.record_id AND f.version=fc.version
 ORDER BY c.record_id'''


def _configure(connection, *, writable=False):
    connection.execute('PRAGMA foreign_keys=ON')
    if connection.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'delete':
        raise ResearchUnavailable('研究数据库必须保持DELETE journal模式。')
    if writable:
        connection.execute('PRAGMA synchronous=FULL')
    else:
        connection.execute('PRAGMA query_only=ON')


def _schema(connection):
    if connection.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
        raise ResearchUnavailable('研究数据库版本不受支持。')
    meta = connection.execute('SELECT schema_version, revision FROM research_meta WHERE singleton=1').fetchone()
    if meta is None or meta[0] != SCHEMA_VERSION or not isinstance(meta[1], int) or meta[1] < 0:
        raise ResearchUnavailable('研究数据库元信息无效。')
    return meta[1]


def _as_of(value=None):
    if value is None:
        return datetime.now(BEIJING).date()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError('as_of_date日期时间须带时区。')
        return value.astimezone(BEIJING).date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('as_of_date须为YYYY-MM-DD。')
    return date.fromisoformat(value)


def _calendar(record, as_of):
    next_date, preparation_anchor, state = None, None, 'unknown'
    if record['kind'] == 'birthday' and record['birthday_month_day']:
        month, day = map(int, record['birthday_month_day'].split('-'))
        # A leap birthday recurs on an actual February 29, never an invented day.
        for year in range(as_of.year, min(as_of.year + 9, 10000)):
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if candidate >= as_of:
                next_date = candidate
                preparation_anchor = candidate
                state = 'today' if candidate == as_of else 'upcoming'
                break
    elif record['date_precision'] == 'month':
        state = 'month_only'
    elif record['date_precision'] == 'day':
        start = date.fromisoformat(record['start_date']) if record['start_date'] else None
        end = date.fromisoformat(record['end_date']) if record['end_date'] else None
        # An activity's preparation date remains tied to its known start date,
        # even while its displayed next date advances through an ongoing event.
        preparation_anchor = start
        if start and start > as_of:
            next_date, state = start, 'upcoming'
        elif start == as_of:
            next_date, state = start, 'today'
        elif start and end and start < as_of <= end:
            next_date, state = as_of, 'ongoing'
        elif end and end < as_of:
            state = 'past'
        elif start and start < as_of and not end:
            state = 'end_unknown'
    days = (next_date - as_of).days if next_date else None
    preparation = preparation_anchor - timedelta(days=record['lead_days']) if preparation_anchor and preparation_anchor.toordinal() > record['lead_days'] else None
    reminder = ('closed' if record['followup_state'] in ('done', 'dismissed') else
                'unknown' if days is None else 'prepare_now' if days <= record['lead_days'] else 'later')
    return {'next_date': next_date.isoformat() if next_date else None, 'days_until': days,
            'preparation_date': preparation.isoformat() if preparation else None,
            'date_status': state, 'reminder_state': reminder}


def _snapshot(project, as_of_date=None):
    as_of = _as_of(as_of_date)
    path = database_path(project)
    if not path.exists():
        records, revision, evidence_count, followup_count = [], 0, 0, 0
        database_status = 'not_created'
    else:
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.3)) as connection:
                _configure(connection)
                connection.execute('BEGIN')
                revision = _schema(connection)
                count = connection.execute('SELECT count(*) FROM research_records').fetchone()[0]
                if count > MAX_RECORDS:
                    raise ResearchUnavailable('研究记录数超过读取上限。')
                raw_rows = connection.execute(CURRENT_SQL).fetchmany(MAX_RECORDS + 1)
                if len(raw_rows) != count:
                    raise ResearchUnavailable('研究当前版本指针不完整。')
                evidence_count = connection.execute('SELECT count(*) FROM research_versions').fetchone()[0]
                followup_count = connection.execute('SELECT count(*) FROM research_followup_versions').fetchone()[0]
                if max(evidence_count, followup_count) > MAX_TOTAL_VERSIONS:
                    raise ResearchUnavailable('研究历史版本超过读取上限。')
                records = []
                for raw in raw_rows:
                    if len(raw[0]) > 40000 or len(raw[4]) > 12000:
                        raise ResearchUnavailable('研究记录内容超过读取上限。')
                    evidence, followup = json.loads(raw[0]), json.loads(raw[4])
                    normalized, normalized_followup, _ = normalize_record({**evidence, **followup})
                    if normalized != evidence or normalized_followup != followup or _sha(_canonical(evidence)) != raw[2]:
                        raise ResearchUnavailable('研究记录证据校验失败。')
                    row = {**evidence, **followup, 'version': raw[1], 'evidence_sha256': raw[2],
                           'evidence_saved_at': raw[3], 'followup_version': raw[5],
                           'followup_saved_at': raw[6], 'created_at': raw[7]}
                    row.update(_calendar(row, as_of))
                    records.append(row)
                connection.rollback()
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as exc:
            raise ResearchUnavailable('研究数据库暂时无法读取，请刷新或核对本机数据库。') from exc
        database_status = 'ready'
    counts = {key: sum(r['kind'] == key for r in records) for key in KINDS}
    counts.update({key: sum(r['verification'] == key for r in records) for key in ('verified', 'pending', 'conflicting')})
    upcoming = [r for r in records if r['verification'] == 'verified' and r['followup_state'] not in ('done', 'dismissed') and r['days_until'] is not None]
    counts.update(total=len(records), upcoming_30_days=sum(r['days_until'] <= 30 for r in upcoming))
    cutoff = as_of - timedelta(days=30)
    summary = {'database_status': database_status, 'revision': revision, 'as_of_date': as_of.isoformat(),
               'record_count': len(records), 'history_version_count': evidence_count,
               'followup_version_count': followup_count,
               'upcoming_birthdays_90': sum(r['kind'] == 'birthday' and r['days_until'] <= 90 for r in upcoming),
               'recent_activities_30': sum(r['kind'] != 'birthday' and r['checked_at'] is not None and cutoff <= datetime.fromisoformat(r['checked_at'].replace('Z', '+00:00')).astimezone(BEIJING).date() <= as_of for r in records),
               'pending': counts['pending'], 'conflicting': counts['conflicting'],
               'checked_latest_at': max((r['checked_at'] for r in records if r['checked_at'] is not None),
                                        key=lambda value: datetime.fromisoformat(value.replace('Z', '+00:00')), default=None), 'caveat': CAVEAT}
    return {'status': 'ok', 'revision': revision, 'as_of_date': as_of.isoformat(),
            'records': records, 'counts': counts, 'summary': summary,
            'snapshot_sha256': _sha(_canonical({'revision': revision, 'records': records, 'summary': summary})),
            'database_path': str(path)}


def read_research(project, as_of_date=None):
    """Return a bounded consistent read; missing storage creates no files."""
    result = _snapshot(project, as_of_date)
    result.pop('database_path')
    return result


def build_research_queries(project, as_of_date=None):
    """Two global queries with source fields, logical snapshot hash and methods."""
    snapshot = _snapshot(project, as_of_date)
    source = {'provider': '本机市场与IP研究台账（公开来源人工核验）',
              'files': [snapshot['database_path']] if snapshot['summary']['database_status'] == 'ready' else [],
              'tables': ['research_records', 'research_versions', 'research_current',
                         'research_followup_versions', 'research_followup_current', 'research_meta'],
              'sql': CURRENT_SQL, 'classification': 'derived', 'executedAt': _now(),
              'revision': snapshot['revision'], 'snapshot_sha256': snapshot['snapshot_sha256'],
              'snapshot_hash_meaning': '同一只读事务的当前证据、跟进版本和日期派生规范JSON SHA-256；不是SQLite文件字节哈希',
              'as_of_date': snapshot['as_of_date'], 'timezone': 'Asia/Shanghai',
              'filters': ['独立市场研究范围；不按当前店铺筛选，不读取商品或图片业务库', '全部已留存当前记录，最多5000条；超出上限明确失败，不截断'],
              'links': [{'label': r['source_name'], 'url': r['source_url']} for r in snapshot['records']],
              'caveats': [CAVEAT, '月精度和未知日期不补成具体日；角色生日仅保存月日，2月29日取下一真实闰年。', '数据来自已保存核验记录；普通GET不会联网更新，checked_at是本地核验时间。'],
              'metricDefinitions': [
                  {'id': 'upcoming_30_days', 'label': '未来30天筹备线索', 'description': '来源已核实、尚未完成或放弃、日期明确且距北京时间参考日0—30天的记录数。'},
                  {'id': 'recent_activities_30', 'label': '近30天核验活动', 'description': 'activity/collab当前版本的checked_at北京时间日期在参考日及过去30日内；不是市场热度指标。'},
                  {'id': 'heat_note', 'label': '热度依据', 'description': '来源支持的文字说明，不生成排名、分数或推断爆款。'}]}
    methods = [{'language': 'python', 'code': 'from pdd_monitor.market_research import build_research_queries\nqueries = build_research_queries(project, as_of_date=' + repr(snapshot['as_of_date']) + ')'}]
    queries = {}
    for key, rows, grain in ((QUERY_IDS[0], snapshot['records'], 'one current evidence version plus independent current follow-up per record_id'),
                             (QUERY_IDS[1], [snapshot['summary']], 'one local calendar summary per as_of_date and global revision')):
        queries[key] = {'rows': rows, 'source': {**deepcopy(source), 'grain': grain}, 'methods': deepcopy(methods)}
    return queries


def _open_write(path):
    # mode=rw forbids substituting a missing existing database with a blank one.
    return sqlite3.connect(path.as_uri() + ('?mode=rw' if path.exists() else '?mode=rwc'),
                           uri=True, timeout=0.3)


def _initialize(connection):
    for statement in SCHEMA:
        connection.execute(statement)
    connection.execute('INSERT INTO research_meta VALUES(1,?,0)', (SCHEMA_VERSION,))
    connection.execute('PRAGMA user_version=1')


def _start_write(connection, existed, expected_revision):
    _configure(connection, writable=True)
    connection.execute('BEGIN IMMEDIATE')
    if not existed:
        _initialize(connection)
    revision = _schema(connection)
    if expected_revision is not None and revision != expected_revision:
        raise RevisionConflict(revision)
    return revision


def import_records(project, records, *, expected_revision=None):
    """Explicit bounded import. Exact current content is idempotent.

    A new source version does not overwrite separately saved product notes.
    Callers revising an existing record must retain its original record_id.
    """
    if expected_revision is not None:
        _revision(expected_revision)
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_IMPORT_RECORDS:
        raise ValueError('每次须导入1至100条记录。')
    if len(_canonical(records).encode('utf-8')) > MAX_REQUEST_BYTES:
        raise ValueError('本次研究记录超过请求大小上限。')
    prepared = [normalize_record(record) for record in records]
    identifiers = [evidence['record_id'] for evidence, _, _ in prepared]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError('同次导入不能重复或冲突地填写相同record_id。')
    with maintenance_lock(project, blocking=False):
        path = database_path(project, create=False)
        existed = path.exists()
        if not existed and expected_revision not in (None, 0):
            raise RevisionConflict(0)
        path = database_path(project, create=True)
        try:
            with closing(_open_write(path)) as connection:
                try:
                    revision = _start_write(connection, existed, expected_revision)
                    count = connection.execute('SELECT count(*) FROM research_records').fetchone()[0]
                    evidence_count = connection.execute('SELECT count(*) FROM research_versions').fetchone()[0]
                    followup_count = connection.execute('SELECT count(*) FROM research_followup_versions').fetchone()[0]
                    saved_at = _now()
                    inserted, revised, unchanged = 0, 0, 0
                    for original, (evidence, followup, generated_id) in zip(records, prepared):
                        record_id = evidence['record_id']
                        current = connection.execute('SELECT e.version,e.content_sha256,r.kind FROM research_current c JOIN research_versions e ON e.record_id=c.record_id AND e.version=c.version JOIN research_records r ON r.record_id=c.record_id WHERE c.record_id=?', (record_id,)).fetchone()
                        digest = _sha(_canonical(evidence))
                        if current is not None:
                            if current[2] != evidence['kind']:
                                raise ValueError('既有记录类型不能被改写。')
                            if current[1] == digest:
                                unchanged += 1
                                continue
                            if 'record_id' not in original:
                                raise RecordConflict(record_id, revision)
                            version = current[0] + 1
                            revised += 1
                        else:
                            if record_id != generated_id:
                                raise ValueError('新增记录编号须由原始身份字段生成。')
                            count += 1
                            if count > MAX_RECORDS:
                                raise ValueError('研究记录已达5000条上限，请先整理研究范围。')
                            connection.execute('INSERT INTO research_records VALUES(?,?,?)', (record_id, evidence['kind'], saved_at))
                            connection.execute('INSERT INTO research_followup_versions VALUES(?,1,?,?,?)', (record_id, _canonical(followup), saved_at, revision + 1))
                            connection.execute('INSERT INTO research_followup_current VALUES(?,1)', (record_id,))
                            followup_count += 1
                            version = 1
                            inserted += 1
                        evidence_count += 1
                        if version > MAX_VERSIONS_PER_RECORD or max(evidence_count, followup_count) > MAX_TOTAL_VERSIONS:
                            raise ValueError('研究历史版本已达保存上限；旧证据保持不变。')
                        connection.execute('INSERT INTO research_versions VALUES(?,?,?,?,?,?)', (record_id, version, digest, _canonical(evidence), saved_at, revision + 1))
                        connection.execute('INSERT INTO research_current VALUES(?,?) ON CONFLICT(record_id) DO UPDATE SET version=excluded.version', (record_id, version))
                    if inserted or revised:
                        connection.execute('UPDATE research_meta SET revision=? WHERE singleton=1 AND revision=?', (revision + 1, revision))
                        revision += 1
                    if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                        raise ResearchUnavailable('研究版本引用校验失败，保存已回滚。')
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
        except (sqlite3.Error, OSError) as exc:
            raise ResearchUnavailable('研究数据库暂时无法保存；本次未确认成功，请刷新核对。') from exc
    return {'status': 'saved' if inserted or revised else 'duplicate', 'revision': revision,
            'record_ids': identifiers, 'inserted': inserted, 'revised': revised, 'unchanged': unchanged,
            'as_of_date': _as_of().isoformat()}


def save_followup(project, payload, *, expected_revision):
    """Append only a note/follow-up version, preserving all source evidence."""
    _revision(expected_revision)
    if not isinstance(payload, dict) or set(payload) - {'record_id', *FOLLOWUP_FIELDS}:
        raise ValueError('跟进备注格式或字段无效。')
    record_id = payload.get('record_id')
    if not isinstance(record_id, str) or not re.fullmatch(r'(?:activity|collab|birthday)_[0-9a-f]{32}', record_id):
        raise ValueError('record_id格式无效。')
    _followup(payload)
    with maintenance_lock(project, blocking=False):
        path = database_path(project)
        if not path.exists():
            if expected_revision != 0:
                raise RevisionConflict(0)
            raise ValueError('该研究记录尚未保存。')
        try:
            with closing(_open_write(path)) as connection:
                try:
                    revision = _start_write(connection, True, expected_revision)
                    current = connection.execute('SELECT f.version,f.followup_json FROM research_followup_current c JOIN research_followup_versions f ON f.record_id=c.record_id AND f.version=c.version WHERE c.record_id=?', (record_id,)).fetchone()
                    if current is None:
                        raise ValueError('未找到该研究记录。')
                    followup = _followup({**json.loads(current[1]),
                        **{key: value for key, value in payload.items() if key in FOLLOWUP_FIELDS}})
                    status = 'duplicate'
                    if current[1] != _canonical(followup):
                        version = current[0] + 1
                        count = connection.execute('SELECT count(*) FROM research_followup_versions').fetchone()[0]
                        if version > MAX_VERSIONS_PER_RECORD or count >= MAX_TOTAL_VERSIONS:
                            raise ValueError('跟进历史已达保存上限；旧备注保持不变。')
                        connection.execute('INSERT INTO research_followup_versions VALUES(?,?,?,?,?)', (record_id, version, _canonical(followup), _now(), revision + 1))
                        connection.execute('UPDATE research_followup_current SET version=? WHERE record_id=?', (version, record_id))
                        connection.execute('UPDATE research_meta SET revision=? WHERE singleton=1 AND revision=?', (revision + 1, revision))
                        revision += 1
                        status = 'saved'
                    if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                        raise ResearchUnavailable('研究跟进引用校验失败，保存已回滚。')
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
        except (sqlite3.Error, OSError) as exc:
            raise ResearchUnavailable('研究备注暂时无法保存；本次未确认成功，请刷新核对。') from exc
    return {'status': status, 'revision': revision, 'record_id': record_id,
            'as_of_date': _as_of().isoformat()}
