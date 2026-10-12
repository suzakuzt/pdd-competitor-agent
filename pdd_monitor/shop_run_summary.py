"""Small read-only run catalog; never load dashboard data or image BLOBs."""
from contextlib import closing
from pathlib import Path

from .capture_control import _no_redirect
from .store import _connect_readonly


def read_run_summaries(project):
    project = Path(project).resolve()
    paths = [project / 'data' / name for name in ('monitor.sqlite3', 'images.sqlite3')]
    for path in paths:
        _no_redirect(project, path)
    present = [path.is_file() for path in paths]
    if not any(present):
        if any(path.exists() for path in paths):
            raise ValueError('Invalid paired store paths')
        return []
    if not all(present):
        raise ValueError('Both paired stores must exist before reading run summaries')
    with closing(_connect_readonly(project / 'data')) as connection:
        connection.execute('PRAGMA busy_timeout = 3000')
        connection.execute('BEGIN')
        rows = connection.execute('''
            SELECT r.run_id, r.shop_id, r.source_url, r.status,
                   r.observed_from, r.observed_to, r.observed_to_epoch,
                   r.end_boundary_observed,
                   COALESCE(json_extract(r.snapshot_json, '$.shopName'), s.shop_name) AS shop_name,
                   json_extract(r.snapshot_json, '$.sourceUrl') AS snapshot_source,
                   json_extract(r.snapshot_json, '$.shopId') AS snapshot_shop_id,
                   json_extract(r.snapshot_json, '$.mallId') AS snapshot_mall_id,
                   (SELECT count(*) FROM observations o WHERE o.run_id = r.run_id) AS card_count
            FROM runs r JOIN shops s ON s.shop_id = r.shop_id
        ''')
        runs = []
        for item in rows:
            run = dict(item)
            run['snapshot_metadata'] = {
                key: value for key, value in (
                    ('sourceUrl', run.pop('snapshot_source') or run['source_url']),
                    ('shopId', run.pop('snapshot_shop_id')),
                    ('mallId', run.pop('snapshot_mall_id'))) if value is not None
            }
            runs.append(run)
        return runs
