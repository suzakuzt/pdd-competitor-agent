"""Read-only display proof for an explicitly published partial collection.

It never changes the original failed job, permits publication, or promotes a
partial scan to a complete run. Image bytes are verified during publication;
polling checks only the committed run and its exact card/image references.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from . import capture_control
from .store import _connect_readonly


def _proof(project, job):
    if (job.get('kind') != 'shop' or job.get('status') not in
            ('partial', 'failed', 'manual_review', 'cancelled', 'interrupted')
            or not re.fullmatch(r'collect_[0-9a-f]{32}', str(job.get('id', '')))
            or not re.fullmatch(r'capture_[0-9a-f]{32}', str(job.get('capture_job_id', '')))):
        return None
    directory = capture_control._job_dir(project, job['capture_job_id'])
    if not (directory / 'partial_publication.json').is_file():
        return None
    from .partial_publication import status
    state = status(project, job['capture_job_id'])
    authority = state.get('partial_publication') or {}
    digest = authority.get('snapshot_sha256')
    count = authority.get('captured_card_count')
    if (state.get('accepted_into_history') is not True or state.get('journal_status') != 'partial'
            or state.get('job_id') != job['capture_job_id'] or state.get('shop_id') != job.get('shop_id')
            or authority.get('local_collection_job_id') != job['id']
            or authority.get('shop_id') != job.get('shop_id')
            or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
            or state.get('run_id') != 'run_' + digest[:24]
            or not re.fullmatch(r'attempt_[0-9a-f]{32}', str(authority.get('publication_attempt_id', '')))
            or type(count) is not int or count <= 0):
        return None
    with closing(_connect_readonly(Path(project) / 'data')) as conn:
        row = conn.execute('SELECT shop_id,status,end_boundary_observed,snapshot_sha256 FROM runs WHERE run_id=?',
                           (state['run_id'],)).fetchone()
        if (not row or row['shop_id'] != job['shop_id'] or row['status'] != 'partial'
                or row['end_boundary_observed'] != 0 or row['snapshot_sha256'] != digest):
            return None
        observed = conn.execute('SELECT count(*) FROM observations WHERE run_id=?', (state['run_id'],)).fetchone()[0]
        if observed != count:
            return None
        saved = conn.execute('''SELECT count(*) FROM observations o
            JOIN image_tasks t ON t.observation_id=o.observation_id AND t.run_id=o.run_id
            JOIN images.source_links l ON l.observation_id=o.observation_id AND l.run_id=o.run_id
            JOIN images.assets a ON a.sha256=l.asset_sha256
            WHERE o.run_id=? AND t.status='saved' AND t.asset_sha256=l.asset_sha256
              AND t.source_url=o.image_url AND l.source_url=o.image_url''', (state['run_id'],)).fetchone()[0]
        if not 0 <= saved <= count:
            return None
    return {'schema_version': 1, 'kind': 'partial_dashboard_publication',
            'local_collection_job_id': job['id'], 'capture_job_id': job['capture_job_id'],
            'shop_id': job['shop_id'], 'run_id': state['run_id'], 'snapshot_sha256': digest,
            'publication_attempt_id': authority.get('publication_attempt_id'),
            'cards': count, 'image_saved': saved, 'image_missing': count - saved}


def public_summary(project, job):
    """A missing, stale or conflicting proof never becomes a saved UI state."""
    try:
        proof = _proof(project, job)
        if proof is None:
            return None
        marker = capture_control._job_dir(project, job['capture_job_id']) / 'dashboard_publication.json'
        capture_control._no_redirect(Path(project).resolve(), marker)
        if not marker.is_file() or marker.stat().st_size > 16384:
            return None
        built = json.loads(marker.read_text(encoding='utf-8'))
        # Image references may increase after an explicitly authorized image fix;
        # the published marker binds the immutable run, not a stale missing count.
        keys = ('schema_version', 'kind', 'local_collection_job_id', 'capture_job_id',
                'shop_id', 'run_id', 'snapshot_sha256', 'publication_attempt_id', 'cards')
        if any(type(built.get(key)) is not type(proof[key]) or built[key] != proof[key] for key in keys):
            return None
        if (built.get('dashboard_built') is not True
                or not re.fullmatch(r'[0-9a-f]{64}', str(built.get('build_snapshot_sha256', '')))):
            return None
        return {'verified': True, 'status': 'partial', 'run_id': proof['run_id'],
                'shop_id': proof['shop_id'], 'cards': proof['cards'],
                'image_saved': proof['image_saved'], 'image_missing': proof['image_missing'],
                'dashboard_built': True}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
        return None


def record_dashboard_publication(project, job, build_snapshot_sha256):
    """Call after the official dashboard builder succeeds for this stored run."""
    project = Path(project).resolve()
    proof = _proof(project, job)
    if proof is None:
        raise ValueError('No committed exact partial publication to display')
    manifest_path = project / 'dashboard/dist/data-app-build.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for field in ('html', 'snapshot'):
        name = manifest[field]['path']
        if not isinstance(name, str) or Path(name).name != name or '/' in name or '\\' in name:
            raise ValueError('Dashboard artifact path escaped the build directory')
    html = project / 'dashboard/dist' / manifest['html']['path']
    if (manifest['snapshot']['sha256'] != build_snapshot_sha256
            or hashlib.sha256(html.read_bytes()).hexdigest() != manifest['html']['sha256']):
        raise ValueError('Dashboard build does not match the supplied completed build')
    # Verify the actual published queries once, never during status polling.
    # A run mentioned only in diagnostics is not a displayed catalogue.
    data_path = project / 'dashboard/dist' / manifest['snapshot']['path']
    content = data_path.read_bytes()
    if hashlib.sha256(content).hexdigest() != build_snapshot_sha256:
        raise ValueError('Dashboard data digest changed after the completed build')
    queries = json.loads(content).get('queries', {})
    matches = [r for r in queries.get('runs', {}).get('rows', []) if r.get('run_id') == proof['run_id']]
    observed = [r for r in queries.get('observations', {}).get('rows', []) if r.get('run_id') == proof['run_id']]
    if (len(matches) != 1 or matches[0].get('shop_id') != proof['shop_id']
            or matches[0].get('status') != 'partial' or matches[0].get('end_boundary_observed') is not False
            or matches[0].get('snapshot_sha256') != proof['snapshot_sha256']
            or len(observed) != proof['cards']):
        raise ValueError('Built dashboard data does not contain the published partial run')
    value = {**proof, 'dashboard_built': True, 'build_snapshot_sha256': build_snapshot_sha256,
             'built_at': datetime.now(timezone.utc).isoformat()}
    path = capture_control._job_dir(project, job['capture_job_id']) / 'dashboard_publication.json'
    if path.exists():
        old = json.loads(path.read_text(encoding='utf-8'))
        if any(old.get(key) != value[key] for key in proof):
            raise ValueError('Existing partial dashboard marker differs; preserve it')
        return old
    from .competitor_registry import write_new_json
    write_new_json(path, value)
    return value
