"""Fixed local numerical cross-check, using the already verified analysis env.

The normal application imports only the standard library.  The isolated worker
receives reviewed, bounded rows on stdin and runs fixed DuckDB queries and a
deterministic exploratory title grouping.  It has no collection or write tool.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys


EXPECTED_VERSIONS = {'duckdb': '1.5.6', 'scikit-learn': '1.9.1'}
MAX_BYTES = 32 * 1024 * 1024
MAX_RECORDS = 100_000
MAX_SHOPS = 300
MAX_CLUSTER_RECORDS = 20_000
TIMEOUT_SECONDS = 30
REQUIRED_KEYS = {'shop_id', 'observation_id', 'ip', 'form', 'style',
                 'price_basis', 'price_band', 'price_value',
                 'sales_label', 'sales_value', 'title'}
PRICE_BASES = ('plain_display', 'coupon_display', 'range_or_mixed', 'unknown')
PRICE_BANDS = ('le10', '10to30', 'gt30', 'unknown')


def _unavailable(reason, status='unavailable'):
    return {'status': status, 'reason': reason,
            'message': '独立算法核验暂不可用；原始证据统计仍保留。' if status == 'unavailable'
                       else '独立核验未通过，本轮算法增强结果已停用。',
            'title_clusters': {'status': 'unavailable', 'clusters': []},
            'prediction_generated': False}


def _key(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9_:-]{1,160}', value) is not None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _validate_rows(records):
    if type(records) is not list or len(records) > MAX_RECORDS:
        raise ValueError('row_budget_or_shape')
    seen = set()
    stores = set()
    dimensions = defaultdict(set)
    for row in records:
        if type(row) is not dict or set(row) != REQUIRED_KEYS:
            raise ValueError('row_fields')
        if not _key(row['shop_id']) or type(row['observation_id']) is not int or row['observation_id'] < 1:
            raise ValueError('record_identity')
        identity = row['shop_id'], row['observation_id']
        if identity in seen:
            raise ValueError('duplicate_original_record')
        seen.add(identity)
        stores.add(row['shop_id'])
        if len(stores) > MAX_SHOPS:
            raise ValueError('store_budget')
        for field in ('ip', 'form'):
            if not _key(row[field]) or len(row[field]) > 64:
                raise ValueError('dimension_key')
            dimensions[field].add(row[field])
        if type(row['style']) is not list or len(row['style']) > 16 or len(set(row['style'])) != len(row['style']):
            raise ValueError('style_shape')
        for value in row['style']:
            if not _key(value) or len(value) > 64:
                raise ValueError('style_key')
            dimensions['style'].add(value)
        if len(dimensions['ip']) > 256 or len(dimensions['form']) > 64 or len(dimensions['style']) > 64:
            raise ValueError('dimension_budget')
        if row['price_basis'] not in PRICE_BASES or row['price_band'] not in PRICE_BANDS:
            raise ValueError('price_basis')
        price = row['price_value']
        if price is not None and (not _number(price) or price > 1_000_000_000):
            raise ValueError('price_value')
        if row['price_basis'] in ('range_or_mixed', 'unknown') and price is not None:
            raise ValueError('unresolved_price_value')
        expected_band = 'unknown' if price is None else 'le10' if price <= 10 else '10to30' if price <= 30 else 'gt30'
        if row['price_band'] != expected_band:
            raise ValueError('price_band_mismatch')
        sales = row['sales_value']
        if sales is not None and (not _number(sales) or sales > 1_000_000_000_000):
            raise ValueError('sales_value')
        if row['sales_label'] is not None and (type(row['sales_label']) is not str or len(row['sales_label']) > 24):
            raise ValueError('sales_label')
        if type(row['title']) is not str or len(row['title']) > 600 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', row['title']):
            raise ValueError('title_shape')
    return records


def _runtime_paths(project):
    root = Path(project).resolve(strict=True)
    python = root / 'reports' / 'market_intelligence_20261011' / 'validation_env' / 'Scripts' / 'python.exe'
    worker = root / 'pdd_monitor' / 'agent_market_validate.py'
    for path in (python, worker):
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        if not resolved.is_file():
            raise FileNotFoundError(path.name)
    return root, python, worker


def _worker_environment():
    # Do not forward API keys, tokens, proxies, arbitrary Python paths or other
    # parent process credentials.  Windows needs only its standard OS location.
    environment = {'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1',
                   'PYTHONNOUSERSITE': '1', 'OMP_NUM_THREADS': '1',
                   'OPENBLAS_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1',
                   'NUMEXPR_NUM_THREADS': '1'}
    for key in ('SystemRoot', 'WINDIR'):
        value = os.environ.get(key)
        if value:
            environment[key] = value
    return environment


def _execute_fixed(command, *, input, stdout, stderr, timeout, check, cwd, env, shell, creationflags):
    """Keep the Windows venv launcher and its Python child in one timeout.

    The Windows venv executable is a launcher. Killing that launcher alone can
    leave its child holding our output pipes, so terminate only this exact
    worker's descendant tree before closing pipes. No unrelated service is used.
    """
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stdout,
                               stderr=stderr, cwd=cwd, env=env, shell=shell,
                               creationflags=creationflags)
    try:
        try:
            output, errors = process.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == 'nt' and process.poll() is None:
                system_root = env.get('SystemRoot') or env.get('WINDIR')
                if system_root:
                    # pid belongs to the just-created Popen while still alive;
                    # command and flags are fixed, with no shell interpretation.
                    try:
                        subprocess.run([str(Path(system_root) / 'System32' / 'taskkill.exe'),
                                        '/PID', str(process.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=5, check=False, shell=False, env=env,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
            if process.poll() is None:
                process.kill()
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise
        return subprocess.CompletedProcess(command, process.returncode, output, errors)
    finally:
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()


def _run_worker(root, python, worker, packet, mode, record_count):
    """Each fixed phase has its own bounded child process and receipt."""
    try:
        completed = _execute_fixed([str(python), '-I', '-B', '-X', 'utf8', str(worker), '--worker', mode],
                                   input=packet, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   timeout=TIMEOUT_SECONDS, check=False, cwd=str(root),
                                   env=_worker_environment(), shell=False,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if completed.returncode != 0:
            return _unavailable('worker_exit')
        if len(completed.stdout) > MAX_BYTES:
            return _unavailable('response_budget')
        result = json.loads(completed.stdout.decode('utf-8'))
        if type(result) is not dict or result.get('status') not in ('verified', 'failed', 'unavailable'):
            return _unavailable('worker_response_invalid')
        if result.get('status') == 'verified':
            validation = result.get('validation')
            if ((mode == '--statistics' and type(validation) is not dict)
                    or type(result.get('title_clusters')) is not dict
                    or result.get('versions') != EXPECTED_VERSIONS
                    or (validation.get('record_count') if mode == '--statistics'
                        else result.get('record_count')) != record_count):
                return _unavailable('worker_response_invalid')
        return result
    except subprocess.TimeoutExpired:
        return _unavailable('worker_timeout')
    except (OSError, UnicodeError, ValueError, TypeError):
        return _unavailable('worker_unavailable')


def verify_market_rows(project, records):
    """Return independently checked statistics; never fail the whole report.

    ``verified`` covers fixed aggregation arithmetic, not market prediction,
    true IP classification, product identity, or consumer preferences.
    """
    try:
        _validate_rows(records)
        packet = json.dumps({'version': 1, 'records': records}, ensure_ascii=False,
                            allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(packet) > MAX_BYTES:
            return _unavailable('payload_budget')
        root, python, worker = _runtime_paths(project)
    except (OSError, TypeError, ValueError, OverflowError):
        return _unavailable('invalid_records_or_environment')
    result = _run_worker(root, python, worker, packet, '--statistics', len(records))
    if result.get('status') != 'verified':
        return result
    # A cold optional sklearn import or expensive title grouping cannot discard
    # already verified independent DuckDB statistics.  No fitting is a forecast.
    if len(records) <= MAX_CLUSTER_RECORDS and len(records) >= 4:
        exploratory = _run_worker(root, python, worker, packet, '--clusters', len(records))
        result['title_clusters'] = exploratory.get('title_clusters', {'status': 'unavailable', 'clusters': []})
        result['title_clusters']['worker_status'] = exploratory.get('status', 'unavailable')
        if exploratory.get('status') != 'verified':
            result['title_clusters']['reason'] = exploratory.get('reason', 'worker_unavailable')
    elif len(records) > MAX_CLUSTER_RECORDS:
        result['title_clusters'] = {'status': 'skipped_budget', 'clusters': [],
                                    'record_count': len(records), 'max_records': MAX_CLUSTER_RECORDS}
    else:
        result['title_clusters'] = {'status': 'insufficient_text', 'clusters': [], 'record_count': len(records)}
    return result


def _python_reference(records):
    counts = {field: Counter(row[field] for row in records)
              for field in ('ip', 'form', 'price_band', 'price_basis', 'shop_id')}
    counts['style'] = Counter(style for row in records for style in row['style'])
    counts['intersection'] = Counter((row['ip'], row['form'], row['price_basis'], row['price_band'])
                                     for row in records)
    prices = {}
    for basis in ('plain_display', 'coupon_display'):
        values = [row['price_value'] for row in records
                  if row['price_basis'] == basis and row['price_value'] is not None]
        prices[basis] = {'count': len(values), 'mean': math.fsum(values) / len(values) if values else None,
                         'median': median(values) if values else None}
    return counts, prices


def _same_number(actual, expected):
    return actual is None if expected is None else type(actual) in (int, float) and math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8)


def _fixed_aggregation(records, duckdb):
    reference_counts, reference_prices = _python_reference(records)
    db = duckdb.connect(':memory:', config={'enable_external_access': 'false',
                        'autoinstall_known_extensions': 'false', 'autoload_known_extensions': 'false',
                        'threads': '1', 'memory_limit': '256MB'})
    try:
        db.execute('CREATE TABLE reviewed_rows(shop_id VARCHAR, observation_id BIGINT, ip VARCHAR, form VARCHAR, price_basis VARCHAR, price_band VARCHAR, price_value DOUBLE)')
        if records:
            db.executemany('INSERT INTO reviewed_rows VALUES (?, ?, ?, ?, ?, ?, ?)',
                           [(row['shop_id'], row['observation_id'], row['ip'], row['form'],
                             row['price_basis'], row['price_band'], row['price_value']) for row in records])
        # All SQL is authored here.  Neither the model nor input rows can choose
        # an expression, path, extension, table, or column name.
        queries = {
            'ip': 'SELECT ip, COUNT(*) FROM reviewed_rows GROUP BY ip ORDER BY ip',
            'form': 'SELECT form, COUNT(*) FROM reviewed_rows GROUP BY form ORDER BY form',
            'price_band': 'SELECT price_band, COUNT(*) FROM reviewed_rows GROUP BY price_band ORDER BY price_band',
            'price_basis': 'SELECT price_basis, COUNT(*) FROM reviewed_rows GROUP BY price_basis ORDER BY price_basis',
            'shop_id': 'SELECT shop_id, COUNT(*) FROM reviewed_rows GROUP BY shop_id ORDER BY shop_id',
            'intersection': 'SELECT ip, form, price_basis, price_band, COUNT(*) FROM reviewed_rows GROUP BY ip, form, price_basis, price_band ORDER BY ip, form, price_basis, price_band',
        }
        outputs = {}
        for field, sql in queries.items():
            rows = db.execute(sql).fetchall()
            actual = {tuple(row[:-1]) if field == 'intersection' else row[0]: row[-1] for row in rows}
            if actual != dict(reference_counts[field]):
                raise ValueError('aggregation_mismatch')
            outputs[field] = rows
        db.execute('CREATE TABLE reviewed_styles(style VARCHAR)')
        styles = [(value,) for row in records for value in row['style']]
        if styles:
            db.executemany('INSERT INTO reviewed_styles VALUES (?)', styles)
        style_rows = db.execute('SELECT style, COUNT(*) FROM reviewed_styles GROUP BY style ORDER BY style').fetchall()
        if dict(style_rows) != dict(reference_counts['style']):
            raise ValueError('style_count_mismatch')
        outputs['style'] = style_rows
        price_rows = db.execute("SELECT price_basis, COUNT(price_value), AVG(price_value), MEDIAN(price_value) FROM reviewed_rows WHERE price_basis IN ('plain_display','coupon_display') GROUP BY price_basis ORDER BY price_basis").fetchall()
        price_stats = {basis: {'count': 0, 'mean': None, 'median': None} for basis in reference_prices}
        for basis, count, average, middle in price_rows:
            expected = reference_prices[basis]
            if count != expected['count'] or not _same_number(average, expected['mean']) or not _same_number(middle, expected['median']):
                raise ValueError('price_statistics_mismatch')
            price_stats[basis] = {'count': count, 'mean': average, 'median': middle}
        record_count = db.execute('SELECT COUNT(*) FROM reviewed_rows').fetchone()[0]
        if record_count != len(records):
            raise ValueError('record_count_mismatch')
        return {'record_count': record_count,
                'shop_counts': [{'shop_id': row[0], 'count': row[1]} for row in outputs.pop('shop_id')],
                'group_counts': {key: [{'key': row[0], 'count': row[1]} for row in values]
                                 for key, values in outputs.items() if key != 'intersection'},
                'intersection_counts': [{'ip': row[0], 'form': row[1], 'price_basis': row[2],
                                         'price_band': row[3], 'count': row[4]}
                                        for row in outputs['intersection']],
                'price_stats': price_stats, 'cross_check': 'duckdb_fixed_sql_vs_independent_python',
                'all_records_computed': True, 'sales_counters_summed': False}
    finally:
        db.close()


def _title_clusters(records):
    # Imports are confined to the separately launched, pinned local environment.
    from sklearn.cluster import MiniBatchKMeans
    from sklearn.feature_extraction.text import TfidfVectorizer

    common = {'method': 'character_tfidf_minibatch_kmeans', 'seed': 42,
              'basis': 'title_text_similarity_only', 'all_records_computed': True,
              'classification_accuracy_validated': False, 'customer_preference_validated': False,
              'visual_style_recognized': False, 'clusters': []}
    if len(records) > MAX_CLUSTER_RECORDS:
        return dict(common, status='skipped_budget', all_records_computed=False,
                    record_count=len(records), max_records=MAX_CLUSTER_RECORDS)
    ordered = sorted(records, key=lambda row: (row['shop_id'], row['observation_id']))
    titles = [row['title'] for row in ordered]
    if len(ordered) < 4 or len(set(titles)) < 2:
        return dict(common, status='insufficient_text', record_count=len(records))
    try:
        vectorizer = TfidfVectorizer(analyzer='char', ngram_range=(2, 3), min_df=2,
                                     max_features=6000, dtype='float64', lowercase=True)
        matrix = vectorizer.fit_transform(titles)
    except ValueError:
        return dict(common, status='insufficient_text', record_count=len(records))
    # Blank/unmatchable titles must not be assigned an invented similarity.
    active = [index for index, count in enumerate(matrix.getnnz(axis=1)) if count > 0]
    if len(active) < 4:
        return dict(common, status='insufficient_text', record_count=len(records))
    fit_matrix = matrix[active]
    distinct_vectors = len(set(titles[index].casefold() for index in active))
    n_clusters = min(12, distinct_vectors, max(2, int(math.sqrt(len(active) / 2))))
    model = MiniBatchKMeans(n_clusters=n_clusters, random_state=42, n_init=3,
                           max_iter=100, batch_size=min(512, len(active)),
                           reassignment_ratio=0.0).fit(fit_matrix)
    terms = vectorizer.get_feature_names_out()
    groups = defaultdict(list)
    for index, label in zip(active, model.labels_):
        groups[int(label)].append(ordered[index])
    output = []
    for label, members in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        centroid = model.cluster_centers_[label]
        # Deterministic ties by token; terms describe text overlap, not inferred
        # anime works, consumer segments or visual product styles.
        weights = sorted(range(len(terms)), key=lambda index: (-centroid[index], str(terms[index])))
        top_terms = [str(terms[index]) for index in weights[:6] if centroid[index] > 0]
        output.append({'id': f'title_cluster_{len(output) + 1}', 'count': len(members),
                       'shop_count': len({row['shop_id'] for row in members}),
                       'top_terms': top_terms,
                       'examples': [{'shop_id': row['shop_id'], 'observation_id': row['observation_id'],
                                     'title': row['title']} for row in members[:3]]})
    return dict(common, status='completed', record_count=len(records),
                eligible_record_count=len(active), ungrouped_record_count=len(records) - len(active),
                feature_count=matrix.shape[1], clusters=output,
                limitation='标题词群只表示文本相似，不能证明真实IP、同款、视觉风格、用户偏好或需求。')


def _worker(packet, mode):
    from importlib.metadata import version

    if type(packet) is not dict or set(packet) != {'version', 'records'} or packet['version'] != 1:
        return _unavailable('packet_shape')
    records = _validate_rows(packet['records'])
    versions = {name: version(name) for name in EXPECTED_VERSIONS}
    if versions != EXPECTED_VERSIONS:
        return _unavailable('version_mismatch')
    if mode == '--clusters':
        try:
            clusters = _title_clusters(records)
        except Exception:
            clusters = {'status': 'unavailable', 'clusters': [], 'basis': 'title_text_similarity_only'}
        return {'status': 'verified', 'versions': versions, 'record_count': len(records),
                'title_clusters': clusters, 'prediction_generated': False}
    import duckdb
    try:
        checked = _fixed_aggregation(records, duckdb)
    except ValueError:
        return _unavailable('independent_statistics_mismatch', status='failed')
    return {'status': 'verified', 'versions': versions, 'validation': checked,
            'title_clusters': {'status': 'not_run', 'clusters': []}, 'prediction_generated': False,
            'engine': 'pinned_local_analysis_worker',
            'limitations': ['核验是统计计算交叉检查，不是预测准确率验证。',
                            '标题词群不是消费者偏好或视觉风格识别。',
                            '原始累计展示数没有跨卡相加为市场销量。']}


def _main():
    if len(sys.argv) != 3 or sys.argv[1] != '--worker' or sys.argv[2] not in ('--statistics', '--clusters'):
        return 2
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            result = _unavailable('payload_budget')
        else:
            result = _worker(json.loads(raw.decode('utf-8')), sys.argv[2])
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(encoded) > MAX_BYTES:
            encoded = json.dumps(_unavailable('response_budget'), ensure_ascii=False).encode('utf-8')
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception:
        sys.stdout.buffer.write(json.dumps(_unavailable('worker_failed'), ensure_ascii=False).encode('utf-8'))
        return 0


if __name__ == '__main__':
    raise SystemExit(_main())
