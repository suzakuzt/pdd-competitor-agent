"""Validated project-local backup policy; reading it never starts a backup."""
from datetime import datetime, timezone
import json
from pathlib import Path, PureWindowsPath


def validate_backup_policy(value):
    if not isinstance(value, dict):
        raise ValueError('Invalid project backup policy; no backup mode selected')
    schema = value.get('schema')
    if schema == 'pdd-backup-policy-v1' and value.get('mode') in ('full', 'incremental'):
        return dict(value)
    if schema != 'pdd-backup-policy-v2' or value.get('mode') != 'daily':
        raise ValueError('Invalid project backup policy; no backup mode selected')
    fields = {'schema', 'mode', 'time', 'timezone', 'destination', 'activated_at'}
    if set(value) - fields or value.get('time') != '23:00' or value.get('timezone') != 'Asia/Shanghai':
        raise ValueError('Daily backup must use 23:00 Asia/Shanghai')
    destination = value.get('destination')
    if (not isinstance(destination, str) or not destination.strip()
            or any(c in destination for c in '\x00\r\n"')
            or destination.startswith(('\\\\', '//'))
            or not (Path(destination).is_absolute() or PureWindowsPath(destination).is_absolute())):
        raise ValueError('Daily backup destination must be an absolute local directory')
    if 'activated_at' in value:
        activated_at = value['activated_at']
        try:
            if not isinstance(activated_at, str) or 'T' not in activated_at:
                raise ValueError('Missing UTC timestamp')
            parsed = datetime.fromisoformat(activated_at.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
                raise ValueError('Timestamp is not UTC')
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError('Daily backup activated_at must be a UTC ISO8601 timestamp') from exc
    return dict(value)


def read_backup_policy(project):
    path = Path(project) / 'state/backup_policy.json'
    if not path.exists():
        return {'schema': 'pdd-backup-policy-v1', 'mode': 'full'}
    return validate_backup_policy(json.loads(path.read_text(encoding='utf-8')))


def incremental_backup_enabled(project):
    value = read_backup_policy(project)
    return value['schema'] == 'pdd-backup-policy-v1' and value['mode'] == 'incremental'


def shop_release_daily_enabled(project):
    value = read_backup_policy(project)
    return value['schema'] == 'pdd-backup-policy-v2' and value['mode'] == 'daily'
