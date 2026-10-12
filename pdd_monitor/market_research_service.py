"""Small local GET/POST facade; no network collection or model calls."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .market_research import (MAX_REQUEST_BYTES, ResearchUnavailable, RevisionConflict, RecordConflict,
                              import_records, read_research, save_followup)
from .project_maintenance import MaintenanceBusy


class MarketResearchService:
    def __init__(self, project):
        self.project = project

    def data(self):
        try:
            return read_research(self.project)
        except (ResearchUnavailable, OSError):
            return {'status': 'error', 'error': 'database_unavailable',
                    'message': '市场研究数据库暂时无法读取，请刷新或核对本机数据库。'}

    def write(self, payload):
        try:
            if not isinstance(payload, dict):
                raise ValueError('保存请求须为JSON对象。')
            revision = payload.get('expected_revision')
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                raise ValueError('expected_revision必须为非负整数。')
            action = payload.get('action')
            if action == 'upsert':
                if set(payload) != {'action', 'expected_revision', 'record'}:
                    raise ValueError('保存证据请求字段无效。')
                return 200, import_records(self.project, [payload['record']], expected_revision=payload['expected_revision'])
            if action == 'import':
                if set(payload) != {'action', 'expected_revision', 'records'}:
                    raise ValueError('导入证据请求字段无效。')
                return 200, import_records(self.project, payload['records'], expected_revision=payload['expected_revision'])
            if action == 'followup':
                if set(payload) - {'action', 'expected_revision', 'record_id', 'product_notes', 'lead_days', 'followup_state'} or not {'action', 'expected_revision', 'record_id'} <= set(payload):
                    raise ValueError('保存跟进请求字段无效。')
                return 200, save_followup(self.project,
                    {key: value for key, value in payload.items() if key not in ('action', 'expected_revision')},
                    expected_revision=payload['expected_revision'])
            raise ValueError('保存操作无效。')
        except RevisionConflict as exc:
            return 409, {'status': 'error', 'error': 'revision_conflict', 'revision': exc.revision,
                         'message': str(exc)}
        except RecordConflict as exc:
            return 409, {'status': 'error', 'error': 'record_conflict', 'revision': exc.revision,
                         'record_id': exc.record_id, 'message': str(exc)}
        except MaintenanceBusy:
            return 409, {'status': 'error', 'error': 'maintenance_busy',
                         'message': '当前采集或备份正在保存，请稍后刷新后再保存研究记录。'}
        except ValueError as exc:
            return 400, {'status': 'error', 'error': 'validation_error', 'message': str(exc)}
        except (ResearchUnavailable, OSError):
            return 503, {'status': 'error', 'error': 'database_unavailable',
                         'message': '市场研究保存未确认成功，请刷新核对。'}


def allowed_market_research_request(headers, port):
    """Accept only an explicit, bounded JSON request from the local same origin."""
    host = headers.get('Host', '')
    if hasattr(headers, 'get_all') and any(len(headers.get_all(key, [])) != 1
        for key in ('Host', 'Origin', 'Content-Type', 'Content-Length')):
        return False
    if host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
        return False
    if headers.get('Origin') != 'http://' + host:
        return False
    if headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json':
        return False
    if headers.get('Transfer-Encoding') is not None:
        return False
    if headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
        return False
    if headers.get('Referer'):
        try:
            reference = urlsplit(headers['Referer'])
        except ValueError:
            return False
        if reference.scheme + '://' + reference.netloc != 'http://' + host:
            return False
    length = headers.get('Content-Length', '')
    if not isinstance(length, str) or not re.fullmatch(r'[0-9]{1,6}', length):
        return False
    size = int(length)
    return 0 < size <= MAX_REQUEST_BYTES


def decode_market_research_payload(raw):
    """Strict bounded UTF-8 JSON, including rejection of duplicate field names."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_REQUEST_BYTES:
        raise ValueError('研究请求超过大小上限或为空。')
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError('研究请求不能包含重复字段。')
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError('研究请求不能包含非法数值。')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=invalid_constant)
