"""daily-release-v1: sealed append-only publication with separate daily backups.

No per-capture database copy, backup, restore or rehearsal is performed here.
prepare writes only a separate immutable release workspace; apply is read-only
unless --execute is explicit. The original attached-database importer owns its
DELETE-journal / FULL-sync transaction, and capture_control owns job completion.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
if __package__:
    from . import release_snapshot as helpers
elif __name__ != '__main__':
    from scripts import release_snapshot as helpers
else:
    import release_snapshot as helpers

PROTOCOL = 'daily-release-v1'
ReleaseError = helpers.ReleaseError
require = helpers.require
fingerprint = helpers.fingerprint
read = helpers.read
write_new = helpers.write_new
copy_exact = helpers.copy_exact
db_hashes = helpers.db_hashes
row_baseline = helpers.row_baseline
public_state = helpers.public_state


def controllers():
    return {'daily': fingerprint(Path(__file__)), 'helpers': fingerprint(Path(helpers.__file__))}


@contextmanager
def maintenance_lock(project):
    # The shared project gate is also used by collection and the nightly backup.
    # It accepts the explicit project and is reentrant within the owning thread.
    sys.path.insert(0, str(project))
    try:
        from pdd_monitor.project_maintenance import maintenance_lock as gate
    finally:
        sys.path.pop(0)
    with gate(project):
        yield


def worker(project, action, payload):
    command = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()),
               '_worker', '--project', str(project), '--action', action]
    completed = subprocess.run(command, input=json.dumps(payload), text=True,
                               encoding='utf-8', capture_output=True, timeout=900)
    require(completed.returncode == 0, 'Daily project operation failed: ' + action + '; stage retained for explicit recovery')
    response = json.loads(completed.stdout)
    require(response.get('ok') is True, 'Daily operation did not confirm success: ' + action)
    return response['result']


def input_payload(source, prepared):
    return helpers.import_payload(source, prepared)


def _path_budget(workspace, project, names):
    if sys.platform != 'win32':
        return {'status': 'not_applicable'}
    # Budget only paths this protocol actually creates, including atomic names.
    planned = [workspace / name for name in ('intent.json', 'prepared.json', 'commit_intent.json', 'committed.json', 'finished.json')]
    planned.extend(workspace / 'attempts' / ('0' * 32) / name for name in ('baseline_rows.json', 'capture_integrity.json', 'plan.json'))
    for name in names:
        planned.append(project / 'sources' / ('release_' + '0' * 24) / name)
        planned.append(workspace / 'inputs' / name)
    expanded = [p.with_name('.' + p.name + '.' + '0' * 32 + '.copy.tmp') for p in planned]
    units = lambda p: len(str(p).encode('utf-16-le')) // 2
    max_file = max(units(p) for p in expanded)
    max_dir = max(units(p.parent) for p in expanded)
    require(max_file <= 259 and max_dir <= 247, 'Daily release Windows path budget exceeded; use a shorter independent workspace')
    return {'status': 'passed', 'max_file_utf16_units': max_file, 'max_directory_utf16_units': max_dir}


def _source(workspace, project, prepared):
    relative = prepared['source_relative']
    require(relative == 'sources/release_' + prepared['snapshot_sha256'][:24], 'Unexpected deterministic source directory')
    helpers.ordinary_directory_path(project / 'sources')
    source = project / relative
    helpers.ordinary_directory_path(source)
    require(source.resolve().is_relative_to(project / 'sources'), 'Published source escaped project')
    return source


def _input_files(prepared):
    require(isinstance(prepared['input_paths'], dict) and set(prepared['input_paths']) == set(prepared['input_hashes']), 'Incomplete input inventory')
    for name, path in prepared['input_paths'].items():
        relative = PurePosixPath(name)
        require(not relative.is_absolute() and '..' not in relative.parts and ':' not in name and '\\' not in name,
                'Unsafe sealed input path')
        helpers.ordinary_directory_path(Path(path).parent)
        helpers.scan_public(Path(path))
        require(fingerprint(Path(path)) == prepared['input_hashes'][name], 'Sealed source changed after preparation')


def prepare(project, snapshot, expected_sha256, shop_id, workspace, *, image_archive=None, image_queue=None, detail_note=None):
    started = time.perf_counter()
    bound_controllers = controllers()
    project = helpers.ordinary_directory_path(Path(project).expanduser()).resolve()
    snapshot = Path(snapshot).expanduser().absolute()
    helpers.ordinary_directory_path(snapshot.parent)
    helpers.regular(snapshot)
    snapshot = snapshot.resolve()
    workspace = helpers.ordinary_directory_path(Path(workspace).expanduser()).resolve()
    helpers.validate_project(project, workspace)
    require(re.fullmatch(r'[0-9a-f]{64}', expected_sha256 or '') and fingerprint(snapshot)['sha256'] == expected_sha256,
            'Sealed snapshot SHA mismatch')
    require(re.fullmatch(r'shop_[0-9a-f]{24}', shop_id or ''), 'Explicit stable shop ID required')
    with maintenance_lock(project), helpers.release_lock(project):
        integrity = worker(project, 'capture_check', {'snapshot': str(snapshot), 'shop_id': shop_id})
        require(integrity.get('ready_for_rehearsal') is True and integrity.get('snapshot_sha256') == expected_sha256,
                'Capture integrity or coverage-drop review has not passed')
        options = {'images.zip': image_archive, 'image_queue.json': image_queue, 'detail_note.json': detail_note}
        inputs = helpers.collect_inputs(snapshot, integrity, options)
        intent = {'protocol': PROTOCOL, 'format_version': 1, 'project': str(project), 'snapshot_path': str(snapshot),
                  'shop_id': shop_id, 'snapshot_sha256': expected_sha256,
                  'input_paths': {name: str(path) for name, path in inputs.items()},
                  'input_hashes': {name: fingerprint(path) for name, path in inputs.items()}}
        require(intent['input_hashes']['snapshot.json']['sha256'] == expected_sha256, 'Snapshot changed after integrity check')
        path_budget = _path_budget(workspace, project, inputs)
        if workspace.exists():
            helpers.regular(workspace, directory=True)
            require(read(workspace / 'intent.json') == intent, 'Workspace belongs to another input')
            if (workspace / 'prepared.json').exists():
                return check(workspace)
        else:
            workspace.mkdir(parents=True)
            write_new(workspace / 'intent.json', intent)
        attempt = workspace / 'attempts' / uuid.uuid4().hex
        attempt.mkdir(parents=True)
        timings, stage = {}, time.perf_counter()
        baseline_db, baseline_state, baseline_code = db_hashes(project), public_state(project), helpers.code_inventory(project)
        before = row_baseline(project)
        require(db_hashes(project) == baseline_db, 'Business databases changed while reading the daily baseline')
        write_new(attempt / 'baseline_rows.json', before)
        timings['baseline_seconds'] = round(time.perf_counter() - stage, 3)
        stage = time.perf_counter()
        # Independent copies of this capture's inputs only. No historical DB or
        # sources copy is made, and no importer runs during preparation.
        for name, path in inputs.items():
            copy_exact(path, workspace / 'inputs' / name)
        local = workspace / 'inputs'
        plan = worker(project, 'bundle_check', {**input_payload(local, intent), 'baseline_path': str(attempt / 'baseline_rows.json')})
        require(plan['run_id'] == 'run_' + expected_sha256[:24] and plan['snapshot_sha256'] == expected_sha256,
                'Input plan does not identify this sealed run')
        require(worker(project, 'find_run', {'run_id': plan['run_id']}) is False, 'Input already belongs to history; do not adopt unrelated writes')
        _input_files(intent)
        require(all(fingerprint(local / name) == digest for name, digest in intent['input_hashes'].items()), 'Prepared local input differs from sealed capture')
        require(db_hashes(project) == baseline_db and public_state(project) == baseline_state and
                helpers.code_inventory(project) == baseline_code and controllers() == bound_controllers,
                'Daily baseline or code changed during preparation')
        write_new(attempt / 'capture_integrity.json', integrity)
        write_new(attempt / 'plan.json', plan)
        timings['input_validation_seconds'] = round(time.perf_counter() - stage, 3)
        timings['total_seconds'] = round(time.perf_counter() - started, 3)
        prepared = {**intent, 'status': 'prepared', 'attempt': attempt.relative_to(workspace).as_posix(),
                    'baseline_rows': fingerprint(attempt / 'baseline_rows.json'),
                    'capture_integrity': fingerprint(attempt / 'capture_integrity.json'),
                    'input_plan': fingerprint(attempt / 'plan.json'), 'baseline_database': baseline_db,
                    'protected_public_state': baseline_state, 'protected_code': baseline_code,
                    'release_controllers': bound_controllers, 'run_id': plan['run_id'],
                    'source_relative': 'sources/release_' + expected_sha256[:24],
                    'snapshot_status': plan['new_run']['status'], 'source_files_public_only': True,
                    'backup_strategy': 'separate_daily_backup', 'per_capture_backup_created': False,
                    'rehearsal_performed': False, 'windows_path_budget': path_budget, 'timings': timings,
                    'business_databases_written': False, 'tracking_changed': False, 'dashboard_built': False}
        write_new(workspace / 'prepared.json', prepared)
        return prepared


def read_prepared(workspace):
    workspace = helpers.ordinary_directory_path(Path(workspace).expanduser()).resolve()
    prepared = read(workspace / 'prepared.json')
    require(prepared.get('protocol') == PROTOCOL and prepared.get('format_version') == 1, 'Not a daily-release-v1 receipt')
    project = helpers.ordinary_directory_path(Path(prepared['project'])).resolve()
    helpers.validate_project(project, workspace)
    intent = read(workspace / 'intent.json')
    require(intent.get('protocol') == PROTOCOL and all(prepared.get(k) == v for k, v in intent.items()), 'Daily prepared receipt differs from input intent')
    require(prepared['run_id'] == 'run_' + prepared['snapshot_sha256'][:24] and
            prepared['release_controllers'] == controllers(), 'Daily release controller changed or run binding failed')
    attempt = workspace / prepared['attempt']
    helpers.ordinary_directory_path(attempt)
    require(attempt.resolve().is_relative_to(workspace / 'attempts'), 'Prepared attempt escapes workspace')
    for key, name in (('baseline_rows', 'baseline_rows.json'), ('capture_integrity', 'capture_integrity.json'), ('input_plan', 'plan.json')):
        require(fingerprint(attempt / name) == prepared[key], 'Daily baseline, gate or plan receipt changed')
    require(public_state(project) == prepared['protected_public_state'] and helpers.code_inventory(project) == prepared['protected_code'],
            'Protected business state, schema or importer changed')
    _input_files(prepared)
    for name, expected in prepared['input_hashes'].items():
        require(fingerprint(workspace / 'inputs' / name) == expected, 'Prepared input copy changed')
    _source(workspace, project, prepared)
    return workspace, project, attempt, prepared


def _check_plan(project, source, attempt, prepared):
    plan = worker(project, 'bundle_check', {**input_payload(source, prepared), 'baseline_path': str(attempt / 'baseline_rows.json')})
    require(plan == read(attempt / 'plan.json'), 'Current sealed inputs differ from the independently computed import plan')
    return plan


def _job_matches(project, job_id, prepared):
    # Reuse the original sealed target / attempt / journal checks with this
    # protocol's worker; neither caller nor this controller reads owner tokens.
    status = worker(project, 'job_status', {'job_id': job_id})
    snapshot = read(Path(prepared['snapshot_path']))
    session = status.get('session') or {}
    require(status['shop_id'] == prepared['shop_id'] and status['attempt_id'] == snapshot['collectionEvidence'].get('attemptId'),
            'Job is not this sealed shop/attempt')
    require((session.get('snapshot') or {}).get('sha256') == prepared['snapshot_sha256'] and
            session.get('importReady') is True and session.get('phase') in ('complete', 'partial'), 'Job is not sealed to these bytes')
    require(status['journal_status'] == 'running' or (status.get('accepted_into_history') is True and status.get('run_id') == prepared['run_id']),
            'Job is not running or already finished with this exact run')
    return status


def verify_committed(project, attempt, prepared, *, same_validation=None):
    before, plan = read(attempt / 'baseline_rows.json'), read(attempt / 'plan.json')
    proof = same_validation.get('same_process_validation') if isinstance(same_validation, dict) else None
    if proof is not None:
        binding = proof.get('binding') or {}
        require(proof.get('format_version') == 1 and binding.get('project') == str(project) and
                binding.get('run_id') == prepared['run_id'] and binding.get('shop_id') == prepared['shop_id'] and
                binding.get('snapshot_sha256') == prepared['snapshot_sha256'] and
                binding.get('protected_code') == prepared['protected_code'] and
                binding.get('protected_public_state') == prepared['protected_public_state'] and
                binding.get('release_controllers') == prepared['release_controllers'] == controllers() and
                binding.get('database') == db_hashes(project), 'Same-call daily import validation binding changed')
        after = proof.get('row_baseline')
        require(isinstance(after, dict) and set(after) == set(helpers.TABLES), 'Incomplete same-call old-row audit')
        result = {k: v for k, v in same_validation.items() if k != 'same_process_validation'}
    else:
        result = worker(project, 'validate_run', {'run_id': prepared['run_id'], 'snapshot': prepared['snapshot_path'], 'shop_id': prepared['shop_id']})
        after = row_baseline(project)
    require((result.get('run_validation') or {}).get('ok') is True and (result.get('global_validation') or {}).get('ok') is True,
            'Run/global complete validation did not pass')
    require({k: v for k, v in result['new_run'].items() if k != 'observation_ids'} == plan['new_run'],
            'Committed cards, images or raw evidence differ from sealed input plan')
    require(all(helpers.preserved(before, after).values()) and
            {table: item['count'] for table, item in after.items()} == plan['new_counts'],
            'Old rows/images changed or unexpected records were added; retain stage for review')
    require(public_state(project) == prepared['protected_public_state'] and helpers.code_inventory(project) == prepared['protected_code'] and
            controllers() == prepared['release_controllers'], 'Protected state, schema or code changed during daily import')
    return result


def check(workspace):
    workspace, project, attempt, prepared = read_prepared(workspace)
    exists = worker(project, 'find_run', {'run_id': prepared['run_id']})
    if exists:
        require((workspace / 'commit_intent.json').is_file(), 'Run appeared without this release intent')
        verify_committed(project, attempt, prepared)
    else:
        require(db_hashes(project) == prepared['baseline_database'], 'Business databases changed after daily preparation')
    _check_plan(project, workspace / 'inputs', attempt, prepared)
    return {'status': 'preflight_passed', 'protocol': PROTOCOL, 'run_id': prepared['run_id'], 'shop_id': prepared['shop_id'],
            'snapshot_status': prepared['snapshot_status'], 'workspace': str(workspace), 'production_writes': False,
            'per_capture_backup_created': False, 'rehearsal_performed': False, 'dashboard_built': False}


def apply(workspace, job_id, *, execute=False):
    started, timings = time.perf_counter(), {}
    workspace, project, attempt, prepared = read_prepared(workspace)
    require(isinstance(job_id, str) and re.fullmatch(r'capture_[0-9a-f]{32}', job_id), 'Explicit capture-control job ID required')
    status = _job_matches(project, job_id, prepared)
    if (workspace / 'finished.json').exists():
        finished = read(workspace / 'finished.json')
        require(finished.get('protocol') == PROTOCOL and finished['job_id'] == job_id and
                status.get('run_id') == prepared['run_id'] and status.get('accepted_into_history') is True,
                'Finish receipt no longer matches the public journal')
        _check_plan(project, workspace / 'inputs', attempt, prepared)
        verify_committed(project, attempt, prepared)
        return {**finished, 'status': 'already_finished', 'production_writes': False}
    intent_path = workspace / 'commit_intent.json'
    exists = worker(project, 'find_run', {'run_id': prepared['run_id']})
    require(not exists or intent_path.is_file(), 'Run appeared without this daily release intent')
    if exists:
        verify_committed(project, attempt, prepared)
    else:
        require(db_hashes(project) == prepared['baseline_database'], 'Business databases changed after daily preparation')
    if not execute:
        _check_plan(project, workspace / 'inputs', attempt, prepared)
        return {'status': 'preflight_passed', 'protocol': PROTOCOL, 'next_action': 'finish_existing_import' if exists else 'import_then_finish',
                'run_id': prepared['run_id'], 'shop_id': prepared['shop_id'], 'production_writes': False}
    with maintenance_lock(project), helpers.release_lock(project):
        stage = time.perf_counter()
        _, _, _, checked = read_prepared(workspace)
        require(checked == prepared, 'Daily receipt changed while acquiring the publication locks')
        status = _job_matches(project, job_id, prepared)
        exists = worker(project, 'find_run', {'run_id': prepared['run_id']})
        require(not exists or intent_path.is_file(), 'Run appeared without this daily release intent')
        if not exists:
            require(db_hashes(project) == prepared['baseline_database'], 'Business databases changed while waiting for publication lock')
        intent = {'protocol': PROTOCOL, 'job_id': job_id, 'run_id': prepared['run_id'], 'snapshot_sha256': prepared['snapshot_sha256'],
                  'prepared_file': fingerprint(workspace / 'prepared.json')}
        if intent_path.exists():
            require(read(intent_path) == intent, 'Daily commit intent belongs to another job or prepared receipt')
        else:
            write_new(intent_path, intent)
        timings['locked_preflight_seconds'] = round(time.perf_counter() - stage, 3)
        stage = time.perf_counter()
        source = _source(workspace, project, prepared)
        for name in prepared['input_hashes']:
            copy_exact(workspace / 'inputs' / name, source / name)
        _check_plan(project, source, attempt, prepared)
        _, _, _, checked = read_prepared(workspace)
        require(checked == prepared and all(fingerprint(source / name) == digest for name, digest in prepared['input_hashes'].items()),
                'Published inputs or daily receipt changed at final import boundary')
        _job_matches(project, job_id, prepared)
        if not exists:
            require(db_hashes(project) == prepared['baseline_database'], 'Business databases changed at final import boundary')
        timings['input_copy_and_validation_seconds'] = round(time.perf_counter() - stage, 3)
        stage = time.perf_counter()
        imported = None
        if not exists:
            imported = worker(project, 'import_validate', {**input_payload(source, prepared), 'audit': True})
            require(imported['import']['run_id'] == prepared['run_id'] and imported['import']['status'] == 'imported', 'Unexpected daily import result')
        result = verify_committed(project, attempt, prepared, same_validation=imported)
        timings['import_and_full_validation_seconds'] = round(time.perf_counter() - stage, 3)
        if not (workspace / 'committed.json').exists():
            write_new(workspace / 'committed.json', {'protocol': PROTOCOL, 'status': 'imported_pending_finish', 'at': helpers.now(),
                      'job_id': job_id, 'run_id': prepared['run_id'], 'validation': result, 'database_hashes': db_hashes(project)})
        before_finish = db_hashes(project)
        status = _job_matches(project, job_id, prepared)
        if not status.get('accepted_into_history'):
            status = worker(project, 'finish', {'job_id': job_id, 'run_id': prepared['run_id']})
        require(status.get('accepted_into_history') is True and status.get('run_id') == prepared['run_id'], 'Job finish did not confirm the exact daily run')
        require(db_hashes(project) == before_finish and public_state(project) == prepared['protected_public_state'] and
                helpers.code_inventory(project) == prepared['protected_code'] and controllers() == prepared['release_controllers'],
                'Finishing changed business databases, protected state or code')
        finished = {'protocol': PROTOCOL, 'status': 'finished', 'ok': True, 'at': helpers.now(), 'job_id': job_id,
                    'run_id': prepared['run_id'], 'shop_id': prepared['shop_id'], 'snapshot_sha256': prepared['snapshot_sha256'],
                    'snapshot_status': prepared['snapshot_status'], 'source_directory': str(source), 'new_run': result['new_run'],
                    'journal': status, 'old_rows_and_images_preserved': True, 'fixed_baselines_and_settings_preserved': True,
                    'timings': {**timings, 'apply_seconds': round(time.perf_counter() - started, 3)},
                    'per_capture_backup_created': False, 'rehearsal_performed': False, 'dashboard_built': False,
                    'production_writes': True, 'private_credentials_read_by_this_script': False}
        write_new(workspace / 'finished.json', finished)
        return finished


def bundle_plan(project, payload):
    from pdd_monitor.store import _read_json, _prepare_snapshot, shop_identity_evidence, _load_archive, _load_queue, _load_detail
    snapshot, raw, _ = _read_json(payload['snapshot'])
    sha = helpers.hashlib.sha256(raw).hexdigest()
    rows, _, _ = _prepare_snapshot(snapshot)
    require(shop_identity_evidence(snapshot)['shop_id'] == payload['shop_id'], 'Image/card bundle belongs to another shop')
    assets, _ = _load_archive(payload.get('image_archive'), rows, snapshot_sha=sha)
    _load_queue(payload.get('image_queue'), snapshot, rows)
    _load_detail(payload.get('detail_note'), rows)
    baseline = read(payload['baseline_path'])
    require(set(baseline) == set(helpers.TABLES), 'Incomplete old-row baseline')
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['normalized_title'] or f"[untitled card {row['view_order']}]"] .append(row)
    groups = [members for members in grouped.values() if any(row['sales']['eligible_gt10'] for row in members)]
    known_assets = {json.loads(key)[0] for key in baseline['images.assets']['rows']}
    known_shops = {json.loads(key)[0] for key in baseline['shops']['rows']}
    increments = {'shops': int(payload['shop_id'] not in known_shops), 'runs': 1, 'observations': len(rows),
                  'candidate_groups': len(groups), 'group_members': sum(len(members) for members in groups),
                  'image_tasks': len(rows), 'validation_runs': 1,
                  'images.assets': len({asset['sha256'] for asset in assets} - known_assets), 'images.source_links': len(assets)}
    evidence = {'cards': len(rows), 'eligible_gt10': sum(int(row['sales']['eligible_gt10']) for row in rows),
                'image_refs': len(assets), 'status': snapshot['status'], 'end_boundary_observed': snapshot.get('endBoundaryObserved') is True,
                'observed_from': snapshot['observedFrom'], 'observed_to': snapshot['observedTo'], 'all_card_json_preserved': True}
    return {'protocol': PROTOCOL, 'run_id': 'run_' + sha[:24], 'snapshot_sha256': sha,
            'new_counts': {table: baseline[table]['count'] + increments[table] for table in helpers.TABLES}, 'new_run': evidence}


def worker_main(project, action, payload):
    project = Path(project).resolve()
    sys.path.insert(0, str(project))
    from pdd_monitor import store
    require(Path(store.__file__).resolve().is_relative_to(project), 'Unexpected daily importer module')
    if action == 'bundle_check':
        return bundle_plan(project, payload)
    if action != 'import_validate':
        return helpers.worker_main(project, action, payload)
    imported = store.import_snapshot(project / 'data', payload['snapshot'], payload.get('image_archive'),
                                     payload.get('image_queue'), payload.get('detail_note'))
    binding = {'project': str(project), 'run_id': imported['run_id'], 'shop_id': payload['shop_id'],
               'snapshot_sha256': fingerprint(payload['snapshot'])['sha256'], 'database': db_hashes(project),
               'protected_code': helpers.code_inventory(project), 'protected_public_state': public_state(project),
               'release_controllers': controllers()}
    # Original full validation verifies every historical image BLOB and all
    # structural links. Its result can be reused only in this same worker call.
    from pdd_monitor.validation import validate_store_scopes
    one, all_rows = validate_store_scopes(project / 'data', imported['run_id'])
    require(one.get('ok') is True and all_rows.get('ok') is True, 'Daily run/global validation failed')
    result = {'import': imported, 'run_validation': one, 'global_validation': all_rows,
              'new_run': helpers.imported_evidence(project, imported['run_id'], payload['snapshot'], payload['shop_id'])}
    baseline = row_baseline(project)
    require(db_hashes(project) == binding['database'] and fingerprint(payload['snapshot'])['sha256'] == binding['snapshot_sha256'] and
            helpers.code_inventory(project) == binding['protected_code'] and public_state(project) == binding['protected_public_state'] and
            controllers() == binding['release_controllers'], 'Daily evidence changed during full validation')
    if payload.get('audit') is True:
        result['same_process_validation'] = {'format_version': 1, 'binding': binding, 'row_baseline': baseline}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    for name in ('project', 'snapshot', 'workspace'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--expected-sha256', required=True)
    p.add_argument('--shop-id', required=True)
    for name in ('image-archive', 'image-queue', 'detail-note'):
        p.add_argument('--' + name, type=Path)
    for name in ('check', 'apply'):
        p = sub.add_parser(name)
        p.add_argument('--workspace', type=Path, required=True)
        if name == 'apply':
            p.add_argument('--job-id', required=True)
            p.add_argument('--execute', action='store_true')
    p = sub.add_parser('_worker', help=argparse.SUPPRESS)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--action', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == '_worker':
            result = {'ok': True, 'result': worker_main(args.project, args.action, json.load(sys.stdin))}
        elif args.command == 'prepare':
            result = prepare(args.project, args.snapshot, args.expected_sha256, args.shop_id, args.workspace,
                             image_archive=args.image_archive, image_queue=args.image_queue, detail_note=args.detail_note)
        elif args.command == 'check':
            result = check(args.workspace)
        else:
            result = apply(args.workspace, args.job_id, execute=args.execute)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps({'ok': False, 'error_type': type(error).__name__,
                          'message': str(error) if isinstance(error, ReleaseError) else
                          'Daily operation failed; stage retained; no automatic rollback or blind retry'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
