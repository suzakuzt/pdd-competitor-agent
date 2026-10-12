"""Separate, frozen two-date baseline and next-date display-rate verification.

Business sources and the original EWMA/seven-day protocols remain read-only.
Only the explicit publication hook persists prospective forecasts. Replays are
derived at a past availability cutoff and never enter prospective metrics.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .history import SHANGHAI, _complete, _run_time, _time_evidence
from .trend_decisions import CARD_FIELDS, _timestamp
from .trend_signals import _point_valid
from .warehouse_focus import _day, _pairs, _yipin


VERSION = 1
ALGORITHM_VERSION = 'two_day_rate24_seed_v1'
PROTOCOL = {'version': ALGORITHM_VERSION, 'minimum_intervals': 1,
            'minimum_interval_hours': 6, 'maximum_interval_hours': 48,
            'horizon_dates': 1, 'sales_metric': 'exact_yipin_or_yiqiang_items',
            'rate_method': 'display_delta_divided_by_actual_hours_times_24',
            'outcome_policy': 'first_available_complete_target_snapshot_v1',
            'cohort_selection_policy': 'first_eligible_publication_latest_available_complete_v1',
            'error_method': 'actual_rate24_minus_frozen_predicted_rate24'}
LIMITATIONS = [
    '前两日只有一段可比区间，作为第三日恒速初步基线；这是24小时折算展示增量，不是全天订单或爆款概率。',
    '同店相邻北京时间日期、完整轮、精确已拼/已抢、核验主图和6—48小时明确读取时刻才可比较；缺失、部分、负差和身份冲突不补零。',
    '首次合格标准发布只用当时本店最新可用完整轮整池冻结，不借日内早轮凑合格；同日重采不改旧预测，第三日首个可用完整轮验证冻结值，不筛掉后来未出现的原卡。',
    '可靠商品ID与唯一同标题原图线索分开；线索不确认商品或同SKU。精确零增量可计算，累计零销量不进入预测池。',
    '没有提前冻结的历史只作historical_replay回放，输入限当时可得前两日证据；不得计入前瞻误差或声称已真实预测成功。',
    '图片有明确可用时间时按输入或验证截止筛选；缺少该字段的历史回放图片仅证明当前保存，不证明第二日已可用。',
    '仅报告实际与预测的数值误差和可比覆盖；未知仍保留，不提供命中概率、置信区间或收益预测。',
]
REASONS = {'estimated': '前两日速度延续的第三日初步基线',
           'not_positive_exact_sales': '等待精确已拼/已抢正销量',
           'image_unverified': '原卡主图未核验', 'missing_baseline': '等待前一日完整可用采集',
           'identity_unverified': '原卡缺乏唯一对应或身份冲突',
           'invalid_sales': '销量缺失或口径不符', 'negative_display_anomaly': '展示销量下降待核对',
           'time_unverified': '读取时间不足或间隔不在6—48小时',
           'incomplete_snapshot': '等待完整采集', 'source_unavailable': '缺少已导入可用时间',
           'target_not_observed': '目标日未出现或身份未匹配',
           'waiting_target': '等待第三日完整采集', 'target_unavailable': '第三日完整采集尚不可用',
           'not_prospective': '第三日数据已读取，不能倒填前瞻预测'}
RUN_FIELDS = ('run_id', 'shop_id', 'status', 'end_boundary_observed',
              'observed_from', 'observed_to', 'imported_at', 'snapshot_sha256')
IMAGE_FIELDS = ('asset_sha256', 'image_content_status', 'image_content_kind', 'image_variant_provenance')


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _now(value):
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError('Next-date time must include a timezone')
    return value


def _card(row):
    result = {key: deepcopy(row.get(key)) for key in CARD_FIELDS}
    if 'image_available_at' in row:
        result['image_available_at'] = row['image_available_at']
    return result


def _run(row):
    return {key: deepcopy(row.get(key)) for key in RUN_FIELDS}


def _original_equal(original, frozen):
    # image_tasks can legitimately be supplemented later. Keep the frozen
    # image proof intact while checking the immutable original card fields.
    return all(original.get(key) == frozen.get(key) for key in CARD_FIELDS if key not in IMAGE_FIELDS)


def _sources(queries):
    runs, originals, by_run = {}, {}, defaultdict(list)
    for row in queries.get('runs', {}).get('rows', []):
        rid = row['run_id']
        if rid in runs or not isinstance(row.get('shop_id'), str) or not row['shop_id']:
            raise ValueError('Duplicate or invalid next-date source run')
        _run_time(row)
        if not isinstance(row.get('snapshot_sha256'), str) or not row['snapshot_sha256']:
            raise ValueError('Next-date source lacks its original snapshot SHA')
        runs[rid] = row
    for row in queries.get('observations', {}).get('rows', []):
        oid, rid = row['observation_id'], row['run_id']
        if oid in originals or rid not in runs:
            raise ValueError('Duplicate or orphan next-date original observation')
        if row.get('shop_id') not in (None, runs[rid]['shop_id']):
            raise ValueError('Next-date original observation has conflicting shop')
        originals[oid] = row
        by_run[rid].append(row)
    return runs, originals, by_run


def _usable(run, cutoff):
    observed, imported = _timestamp(run.get('observed_to')), _timestamp(run.get('imported_at'))
    return bool(_complete(run) and observed and imported and observed <= cutoff and imported <= cutoff)


def _daily(runs, cutoff):
    grouped = defaultdict(list)
    for run in runs.values():
        if _usable(run, cutoff):
            grouped[run['shop_id'], _day(run).isoformat()].append(run)
    return {key: max(values, key=lambda row: (_run_time(row)[1], _run_time(row)[0], row['run_id']))
            for key, values in grouped.items()}


def _image(row, cutoff=None):
    saved = (row.get('image_content_status') == 'verified_local'
             and re.fullmatch(r'[0-9a-f]{64}', str(row.get('asset_sha256', ''))) is not None)
    if cutoff is not None and 'image_available_at' in row:
        available = _timestamp(row.get('image_available_at'))
        return bool(saved and available is not None and available <= cutoff)
    return saved


def _point(row, run):
    timing = _time_evidence(row, run)
    return {'is_complete': _complete(run), 'time_valid': timing['valid'],
            'point_status': 'matched', 'observation_id': row['observation_id'],
            'sales_label': row.get('sales_label'), 'sales_unit': row.get('sales_unit'),
            'cumulative_yipin': _yipin(row), 'observed_at_precision': timing['precision'],
            'time_lower_epoch': timing['lower'], 'time_upper_epoch': timing['upper']}


def _rate(old, new, old_run, new_run, *, protocol=None):
    protocol = protocol or PROTOCOL
    before, after = _point(old, old_run), _point(new, new_run)
    if not (_point_valid(before) and _point_valid(after)):
        return None, 'invalid_sales'
    delta = after['cumulative_yipin'] - before['cumulative_yipin']
    if delta < 0:
        return None, 'negative_display_anomaly'
    exact = all(point['observed_at_precision'] in ('card_read', 'batch_read')
                and point['time_lower_epoch'] == point['time_upper_epoch'] for point in (before, after))
    hours = (after['time_lower_epoch'] - before['time_upper_epoch']) / 3600
    if not exact or not protocol['minimum_interval_hours'] <= hours <= protocol['maximum_interval_hours']:
        return None, 'time_unverified'
    return {'display_delta': delta, 'interval_hours': hours,
            'rate24': delta * 24 / hours, 'from_time': old.get('observed_at'),
            'to_time': new.get('observed_at')}, None


def _seed_rows(origin, baseline, by_run, *, cutoff):
    rows = []
    pool = by_run[origin['run_id']]
    baseline_pool = by_run[baseline['run_id']] if baseline else []
    pairs = _pairs(pool, baseline_pool)
    for card in pool:
        oid = card['observation_id']
        old, basis, _ = pairs[oid]
        pid = 'nextday_' + _hash([origin['shop_id'], _day(origin).isoformat(), oid, ALGORITHM_VERSION])[:24]
        row = dict(prediction_id=pid, shop_id=origin['shop_id'],
            origin_date=_day(origin).isoformat(), target_date=(_day(origin) + timedelta(days=1)).isoformat(),
            origin_run_id=origin['run_id'], origin_observation_id=oid,
            origin_snapshot_sha256=origin['snapshot_sha256'], observation_id=oid,
            baseline_run_id=baseline['run_id'] if baseline else None,
            baseline_observation_id=old['observation_id'] if old else None,
            baseline_snapshot_sha256=baseline.get('snapshot_sha256') if baseline else None,
            title=card.get('title'), view_order=card.get('view_order'), image_url=card.get('image_url'),
            asset_sha256=card.get('asset_sha256'), image_content_status=card.get('image_content_status'),
            image_available_at=card.get('image_available_at'),
            sales_raw=card.get('sales_raw'), yipin_value=_yipin(card),
            algorithm_version=ALGORITHM_VERSION, algorithm_parameters=deepcopy(PROTOCOL),
            evidence_channel='confirmed' if basis == 'confirmed_goods_id' else 'provisional' if basis else None,
            prediction_evidence_channel='confirmed' if basis == 'confirmed_goods_id' else 'provisional' if basis else None,
            match_basis=basis, identity_confirmed=basis == 'confirmed_goods_id', same_sku_verified=False,
            prediction_state='insufficient_data', reason='missing_baseline', predicted_rate24=None,
            forecast_increment_1d=None, input_cutoff=cutoff.isoformat(), frozen_at=None,
            mode='prospective', forecast_validated=False, training_interval=None,
            protocol_version=PROTOCOL['version'], freeze_event='not_recorded',
            frozen_at_semantics='actual_analysis_record_time_not_browser_publication_time',
            image_availability_at_origin=('proven_at_or_before_cutoff' if 'image_available_at' in card
                and _image(card, cutoff) else 'recorded_at_analysis' if _image(card, cutoff) else 'unverified'),
            evidence_dates=[_day(baseline).isoformat(), _day(origin).isoformat()] if old else [_day(origin).isoformat()],
            evidence_observation_ids=[old['observation_id'], oid] if old else [oid],
            evidence_run_ids=[baseline['run_id'], origin['run_id']] if old else [origin['run_id']],
            evidence_snapshot_sha256=[baseline['snapshot_sha256'], origin['snapshot_sha256']] if old else [origin['snapshot_sha256']])
        if _yipin(card) is None or _yipin(card) <= 0:
            row.update(prediction_state='excluded', reason='not_positive_exact_sales')
        elif not _complete(origin):
            row['reason'] = 'incomplete_snapshot'
        elif not _usable(origin, cutoff):
            row['reason'] = 'source_unavailable'
        elif not _image(card, cutoff) or (old is not None and not _image(old, cutoff)):
            row.update(prediction_state='excluded', reason='image_unverified')
        elif baseline is None:
            pass
        elif old is None:
            row['reason'] = 'identity_unverified'
        else:
            training, reason = _rate(old, card, baseline, origin)
            if reason:
                row['reason'] = reason
            else:
                row.update(prediction_state='pending_freeze', reason='estimated', training_interval=training,
                    predicted_rate24=training['rate24'], forecast_increment_1d=training['rate24'])
                if not all('image_available_at' in original and _image(original, cutoff)
                           for original in (old, card)):
                    row['image_availability_at_origin'] = 'recorded_at_analysis'
        row['reason_label'] = REASONS[row['reason']]
        rows.append(row)
    return rows


def ledger_path(project):
    return Path(project) / 'state/trend_decisions/nextday_forecasts.json'


def read_ledger(project):
    path = ledger_path(project)
    if not path.exists():
        return {'version': VERSION, 'revision': 0, 'forecasts': []}
    raw = path.read_bytes()
    if len(raw) > 100_000_000:
        raise ValueError('Next-date ledger exceeds supported size')
    ledger = json.loads(raw)
    _structure(ledger)
    return ledger


def _structure(ledger):
    if (type(ledger) is not dict or ledger.get('version') != VERSION
            or type(ledger.get('revision')) is not int or ledger['revision'] < 0
            or type(ledger.get('forecasts')) is not list):
        raise ValueError('Invalid next-date ledger; existing history was not replaced')
    found = set()
    for cohort in ledger['forecasts']:
        key = cohort.get('shop_id'), cohort.get('origin_date')
        if (key in found or cohort.get('protocol') != PROTOCOL or cohort.get('mode') != 'prospective'
                or type(cohort.get('predictions')) is not list or not cohort['predictions']
                or type(cohort.get('evaluations')) is not dict):
            raise ValueError('Invalid or duplicate frozen next-date cohort')
        found.add(key)
        immutable = {key: value for key, value in cohort.items() if key not in ('evaluations', 'immutable_sha256')}
        if cohort.get('immutable_sha256') != _hash(immutable):
            raise ValueError('Frozen next-date numbers, inputs or protocol were changed')


def _validate(ledger, sources, now):
    _structure(ledger)
    runs, originals, _ = sources
    for cohort in ledger['forecasts']:
        frozen = _timestamp(cohort.get('frozen_at'))
        origin_date = date.fromisoformat(cohort['origin_date'])
        if (frozen is None or frozen > now or frozen.astimezone(SHANGHAI).date() != origin_date
                or date.fromisoformat(cohort['target_date']) != origin_date + timedelta(days=1)):
            raise ValueError('Future or inconsistent frozen next-date time')
        for name in ('origin', 'baseline'):
            frozen_run = cohort[name + '_source']
            source = runs.get(frozen_run['run_id'])
            if (source is None or source['shop_id'] != cohort['shop_id']
                    or _run(source) != frozen_run or not _usable(source, frozen)):
                raise ValueError('Frozen next-date source is missing, changed or unavailable')
            expected_day = origin_date if name == 'origin' else origin_date - timedelta(days=1)
            if _day(source) != expected_day:
                raise ValueError('Frozen next-date source date mismatch')
            for card in cohort[name + '_candidates']:
                original = originals.get(card['observation_id'])
                if original is None or original['run_id'] != source['run_id'] or not _original_equal(original, card):
                    raise ValueError('Frozen next-date original card was changed')
                timing = _time_evidence(original, source)
                used_ids = {row[name + '_observation_id'] for row in cohort['predictions']}
                if card['observation_id'] in used_ids and (not timing['valid'] or timing['upper'] > frozen.timestamp()):
                    raise ValueError('Frozen next-date card contains future or invalid time')
        predictions = {row['prediction_id']: row for row in cohort['predictions']}
        if len(predictions) != len(cohort['predictions']):
            raise ValueError('Duplicate frozen next-date prediction')
        for pid, outcome in cohort['evaluations'].items():
            if pid not in predictions:
                raise ValueError('Next-date evaluation is outside its frozen pool')
            if outcome.get('evaluation_state') != 'evaluated':
                continue
            immutable_outcome = {key: value for key, value in outcome.items() if key != 'evaluation_sha256'}
            if outcome.get('evaluation_sha256') != _hash(immutable_outcome):
                raise ValueError('Frozen next-date outcome was changed')
            available = _timestamp(outcome.get('outcome_available_at'))
            source = runs.get(outcome.get('actual_run_id'))
            original = originals.get(outcome.get('actual_observation_id'))
            if (available is None or available > now or available <= frozen or source is None
                    or not _usable(source, available) or source['shop_id'] != cohort['shop_id']
                    or _day(source).isoformat() != cohort['target_date']
                    or source.get('snapshot_sha256') != outcome.get('actual_snapshot_sha256')
                    or original is None or original['run_id'] != source['run_id']):
                raise ValueError('Frozen next-date outcome has invalid source or availability')
            if not _original_equal(original, outcome.get('actual_card', {})):
                raise ValueError('Frozen next-date actual card was changed')
            observed = _timestamp(original.get('observed_at'))
            imported = _timestamp(source.get('imported_at'))
            if observed is None or observed <= frozen or observed > available or imported <= frozen:
                raise ValueError('Next-date actual was observed before the forecast or after evaluation')


def _unknown(prediction, reason, state='unknown'):
    return dict(prediction_id=prediction['prediction_id'], evaluation_state=state, reason=reason,
                reason_label=REASONS[reason], actual_rate24=None, error_rate24=None,
                absolute_error_rate24=None, actual_run_id=None, actual_observation_id=None,
                actual_snapshot_sha256=None, evidence_channel=prediction['evidence_channel'],
                outcome_available_at=None, forecast_validated=False)


def _evaluate(cohort, sources, now, *, prospective=True, recorded=False):
    runs, _, by_run = sources
    def unknown(prediction, reason, state='unknown'):
        result = _unknown(prediction, reason, state)
        result.update(comparison_as_of=now.isoformat(), validation_recorded=recorded,
                      evaluation_event='analysis_recorded' if recorded else 'readonly_comparison')
        return result
    target_date = date.fromisoformat(cohort['target_date'])
    if now.astimezone(SHANGHAI).date() < target_date:
        return {row['prediction_id']: unknown(row, 'waiting_target', 'waiting') for row in cohort['predictions']}
    available = [run for run in runs.values() if run['shop_id'] == cohort['shop_id']
                 and _day(run) == target_date and _usable(run, now)]
    if not available:
        state = 'waiting' if now.astimezone(SHANGHAI).date() == target_date else 'unknown'
        return {row['prediction_id']: unknown(row, 'target_unavailable', state) for row in cohort['predictions']}
    # Choose one whole actual snapshot, rather than cherry-pick a later matching
    # survivor independently for each frozen card.
    actual_run = min(available, key=lambda row: (_timestamp(row['imported_at']), _run_time(row)[1], row['run_id']))
    pool = by_run[actual_run['run_id']]
    anchor = cohort['origin_candidates']
    pairs = _pairs(anchor, pool)
    reverse = _pairs(pool, anchor)
    frozen = _timestamp(cohort.get('frozen_at')) if prospective else None
    results = {}
    for prediction in cohort['predictions']:
        oid, pid = prediction['origin_observation_id'], prediction['prediction_id']
        original = next(row for row in anchor if row['observation_id'] == oid)
        actual, basis, _ = pairs[oid]
        if actual is None or reverse[actual['observation_id']][0] is None or reverse[actual['observation_id']][0]['observation_id'] != oid:
            results[pid] = unknown(prediction, 'target_not_observed'); continue
        observed, imported = _timestamp(actual.get('observed_at')), _timestamp(actual_run.get('imported_at'))
        if prospective and (observed is None or frozen >= observed or frozen >= imported):
            results[pid] = unknown(prediction, 'not_prospective'); continue
        if not _image(actual, now):
            results[pid] = unknown(prediction, 'image_unverified'); continue
        measured, reason = _rate(original, actual, cohort['origin_source'], actual_run,
                                 protocol=cohort.get('protocol', PROTOCOL))
        if reason:
            results[pid] = unknown(prediction, reason); continue
        channel = ('confirmed' if prediction['evidence_channel'] == 'confirmed'
                   and basis == 'confirmed_goods_id' else 'provisional')
        error = measured['rate24'] - prediction['predicted_rate24']
        results[pid] = dict(prediction_id=pid, evaluation_state='evaluated', reason='evaluated',
            reason_label='第三日实际展示速度与旧基线配对完成',
            actual_run_id=actual_run['run_id'], actual_observation_id=actual['observation_id'],
            actual_date=cohort['target_date'], actual_card=_card(actual),
            actual_snapshot_sha256=actual_run['snapshot_sha256'], actual_observed_at=actual['observed_at'],
            actual_imported_at=actual_run['imported_at'], actual_rate24=measured['rate24'],
            actual_image_available_at=actual.get('image_available_at'),
            actual_display_delta=measured['display_delta'], actual_interval_hours=measured['interval_hours'],
            expected_actual_interval_delta=prediction['predicted_rate24'] * measured['interval_hours'] / 24,
            error_rate24=error, absolute_error_rate24=abs(error),
            evidence_channel=channel, identity_confirmed=channel == 'confirmed', same_sku_verified=False,
            outcome_available_at=now.isoformat(), forecast_validated=False,
            validation_recorded=recorded,
            evaluation_event='analysis_recorded' if recorded else 'readonly_comparison',
            comparison_as_of=now.isoformat())
        results[pid]['evaluation_sha256'] = _hash(results[pid])
    return results


def update_ledger(ledger, queries, *, now):
    now = _now(now)
    sources = _sources(queries)
    _validate(ledger, sources, now)
    runs, _, by_run = sources
    next_value = deepcopy(ledger)
    today = now.astimezone(SHANGHAI).date()
    daily = _daily(runs, now)
    existing = {(cohort['shop_id'], cohort['origin_date']) for cohort in next_value['forecasts']}
    for (shop, day), origin in sorted(daily.items()):
        if day != today.isoformat() or (shop, day) in existing:
            continue
        baseline = daily.get((shop, (today - timedelta(days=1)).isoformat()))
        seed_rows = _seed_rows(origin, baseline, by_run, cutoff=now)
        predictions = [row for row in seed_rows
                       if row['prediction_state'] == 'pending_freeze']
        if not predictions:
            continue
        # No back-filled forecast after an actual target-day observation, even
        # if that observation is not yet imported or complete.
        target_date = today + timedelta(days=1)
        if any(run['shop_id'] == shop and _day(run) == target_date
               and any((_timestamp(card.get('observed_at')) or _timestamp(run['observed_to'])) <= now
                       for card in by_run[run['run_id']]) for run in runs.values()):
            continue
        for prediction in predictions:
            prediction.update(prediction_state='frozen', frozen_at=now.isoformat(), freeze_event='analysis_recorded')
        cohort = dict(cohort_id='nextday_cohort_' + _hash([shop, day, ALGORITHM_VERSION])[:24],
            mode='prospective', shop_id=shop, origin_date=day, target_date=target_date.isoformat(),
            frozen_at=now.isoformat(), algorithm_version=ALGORITHM_VERSION, protocol=deepcopy(PROTOCOL),
            cohort_selection_policy=PROTOCOL['cohort_selection_policy'],
            origin_source=_run(origin), baseline_source=_run(baseline),
            origin_candidates=[_card(row) for row in by_run[origin['run_id']]],
            baseline_candidates=[_card(row) for row in by_run[baseline['run_id']]],
            seed_rows=seed_rows, total_origin_card_count=len(seed_rows),
            eligible_prediction_count=len(predictions), predictions=predictions)
        cohort['immutable_sha256'] = _hash(cohort)
        cohort['evaluations'] = {}
        next_value['forecasts'].append(cohort)
    for cohort in next_value['forecasts']:
        for pid, result in _evaluate(cohort, sources, now, recorded=True).items():
            previous = cohort['evaluations'].get(pid)
            if previous and previous.get('evaluation_state') == 'evaluated':
                continue
            comparable = {key: value for key, value in (previous or {}).items()
                          if key not in ('outcome_available_at', 'comparison_as_of')}
            proposed = {key: value for key, value in result.items()
                        if key not in ('outcome_available_at', 'comparison_as_of')}
            if comparable != proposed:
                cohort['evaluations'][pid] = result
    if next_value != ledger:
        next_value['revision'] = ledger['revision'] + 1
    return next_value


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                prefix=path.name + '.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def record_nextday_forecasts(project, queries, *, now=None):
    """Explicit publication only; one immutable origin pool per shop/date."""
    path = ledger_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix('.lock')
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValueError('Next-date forecast publisher is busy; preserve its lock') from exc
    try:
        os.close(descriptor)
        old = read_ledger(project)
        new = update_ledger(old, queries, now=_now(now))
        if new != old:
            if path.exists():
                backup = path.parent / 'nextday_history' / f'revision_{old["revision"]}_{_hash(old)[:16]}.json'
                if not backup.exists():
                    _atomic_json(backup, old)
            _atomic_json(path, new)
        return new
    finally:
        lock.unlink(missing_ok=True)


def _replays(sources, now, frozen_keys):
    runs, _, by_run = sources
    daily = _daily(runs, now)
    for shop, target_day in sorted(daily):
        target = date.fromisoformat(target_day)
        origin_day = target - timedelta(days=1)
        if (shop, origin_day.isoformat()) in frozen_keys:
            continue
        cutoff = datetime.combine(target, datetime.min.time(), tzinfo=SHANGHAI) - timedelta(microseconds=1)
        historical = _daily(runs, min(cutoff, now))
        origin = historical.get((shop, origin_day.isoformat()))
        baseline = historical.get((shop, (origin_day - timedelta(days=1)).isoformat()))
        if not origin or not baseline:
            continue
        predictions = [row for row in _seed_rows(origin, baseline, by_run, cutoff=cutoff)
                       if row['prediction_state'] == 'pending_freeze']
        if not predictions:
            continue
        for prediction in predictions:
            prediction.update(mode='historical_replay', prediction_state='historical_replay', frozen_at=None,
                freeze_event='historical_replay_not_recorded_in_advance',
                image_availability_at_origin=('proven_at_or_before_cutoff'
                    if prediction['image_availability_at_origin'] == 'proven_at_or_before_cutoff'
                    else 'not_proven_current_saved_image_only'))
        cohort = dict(mode='historical_replay', shop_id=shop, origin_date=origin_day.isoformat(),
            target_date=target_day, frozen_at=None, origin_source=_run(origin),
            origin_candidates=[_card(row) for row in by_run[origin['run_id']]], predictions=predictions)
        yield cohort, _evaluate(cohort, sources, now, prospective=False)


def build_nextday_queries(queries, project, *, ledger=None, now=None):
    """Pure projections; includes clearly separated availability-limited replays."""
    now = _now(now)
    ledger = read_ledger(project) if ledger is None else ledger
    _structure(ledger)
    ledger = deepcopy(ledger)
    ledger['forecasts'] = [cohort for cohort in ledger['forecasts']
                          if _timestamp(cohort.get('frozen_at')) is not None
                          and _timestamp(cohort['frozen_at']) <= now]
    for cohort in ledger['forecasts']:
        cohort['evaluations'] = {pid: outcome for pid, outcome in cohort['evaluations'].items()
            if _timestamp(outcome.get('outcome_available_at')) is None
            or _timestamp(outcome['outcome_available_at']) <= now}
    sources = _sources(queries)
    _validate(ledger, sources, now)
    runs, _, by_run = sources
    predictions, validations = [], []
    keys = {(cohort['shop_id'], cohort['origin_date']) for cohort in ledger['forecasts']}
    for cohort in ledger['forecasts']:
        outcomes = _evaluate(cohort, sources, now)
        predictions.extend(deepcopy(cohort.get('seed_rows', cohort['predictions'])))
        for row in cohort['predictions']:
            outcome = cohort['evaluations'].get(row['prediction_id'], {})
            if outcome.get('evaluation_state') != 'evaluated':
                outcome = outcomes[row['prediction_id']]
            validations.append(dict(deepcopy(row), **deepcopy(outcome)))
    daily = _daily(runs, now)
    current = {}
    # Also preserve the real pending/excluded counts of incomplete/unavailable
    # current sources, without converting them into a usable seed.
    for run in runs.values():
        imported = _timestamp(run.get('imported_at'))
        if _timestamp(run['observed_to']) > now or (imported is not None and imported > now):
            continue
        shop = run['shop_id']
        previous = current.get(shop)
        if previous is None or (_complete(run), _run_time(run)[1], run['run_id']) > (_complete(previous), _run_time(previous)[1], previous['run_id']):
            current[shop] = run
    for shop, origin in sorted(current.items()):
        day = _day(origin)
        if (shop, day.isoformat()) in keys:
            continue
        baseline = daily.get((shop, (day - timedelta(days=1)).isoformat()))
        rows = _seed_rows(origin, baseline, by_run, cutoff=now)
        for row in rows:
            if day != now.astimezone(SHANGHAI).date() and row['prediction_state'] == 'pending_freeze':
                row.update(prediction_state='insufficient_data', reason='not_prospective',
                           reason_label=REASONS['not_prospective'],
                           predicted_rate24=None, forecast_increment_1d=None)
        predictions.extend(rows)
    for cohort, outcomes in _replays(sources, now, keys):
        predictions.extend(deepcopy(cohort['predictions']))
        for row in cohort['predictions']:
            validations.append(dict(deepcopy(row), **outcomes[row['prediction_id']]))
    summaries = []
    shops = sorted({run['shop_id'] for run in runs.values()})
    # A confirmed input can produce only a provisional future correspondence.
    # Allocate its prediction and outcome together to that conservative final
    # channel, so summary denominators never contradict their numerators.
    final_channels = {(row['mode'], row['prediction_id']): row['evidence_channel'] for row in validations}
    for shop in shops:
        for mode in ('prospective', 'historical_replay'):
            for channel in ('confirmed', 'provisional', 'unknown'):
                selected = [row for row in predictions if row['shop_id'] == shop and row['mode'] == mode
                            and (final_channels.get((mode, row['prediction_id']), row['evidence_channel']) or 'unknown') == channel]
                outcomes = [row for row in validations if row['shop_id'] == shop and row['mode'] == mode
                            and (row['evidence_channel'] or 'unknown') == channel]
                state_counts = Counter(row['prediction_state'] for row in selected)
                results = Counter(row['evaluation_state'] for row in outcomes)
                known = [row for row in outcomes if row['evaluation_state'] == 'evaluated']
                summaries.append(dict(shop_id=shop, mode=mode, evidence_channel=channel,
                    as_of_date=now.astimezone(SHANGHAI).date().isoformat(), evaluated_at=now.isoformat(),
                    algorithm_version=ALGORITHM_VERSION, forecast_validated=False, ledger_revision=ledger['revision'],
                    prediction_count=len(selected), frozen_count=state_counts['frozen'],
                    eligible_prediction_count=sum(state_counts[key] for key in ('frozen', 'pending_freeze', 'historical_replay')),
                    reclassified_prediction_count=sum(row['evidence_channel'] != channel for row in selected
                        if row['evidence_channel'] is not None),
                    pending_count=state_counts['pending_freeze'], insufficient_count=state_counts['insufficient_data'],
                    excluded_count=state_counts['excluded'], replay_count=state_counts['historical_replay'],
                    waiting_count=results['waiting'], unknown_count=results['unknown'], evaluated_count=len(known),
                    validation_count=len(outcomes), coverage=len(known) / len(outcomes) if outcomes else None,
                    mean_absolute_error_rate24=sum(row['absolute_error_rate24'] for row in known) / len(known) if known else None,
                    mean_error_rate24=sum(row['error_rate24'] for row in known) / len(known) if known else None,
                    reasons=dict(Counter(row['reason'] for row in selected if row['prediction_state'] in ('insufficient_data', 'excluded')))))
    source = deepcopy(queries.get('observations', {}).get('source', {}))
    source.update(classification='derived', provider='Original local observations and separate next-date frozen ledger',
        files=list(dict.fromkeys([*source.get('files', []), str(Path(__file__).resolve()), str(ledger_path(project))])),
        filters=LIMITATIONS[:2], caveats=[*source.get('caveats', []), *LIMITATIONS],
        derivation='pdd_monitor.trend_nextday.build_nextday_queries(queries, project, ledger=ledger, now=now)',
        metricDefinitions=[{'label': '第三日配对验证', 'definition': '；'.join(LIMITATIONS)}])
    return {key: {'rows': rows, 'source': dict(source, label=label, grain=grain),
                  'methods': [{'language': 'python', 'code': 'build_nextday_queries(queries, project, ledger=ledger, now=now)'}]}
            for key, rows, label, grain in (
                ('trend_nextday_predictions', predictions, '前两日形成的第三日初步基线', 'one original card, origin date and prediction mode'),
                ('trend_nextday_validation', validations, '第三日实际与原基线配对误差', 'one frozen or replayed original prediction'),
                ('trend_nextday_summary', summaries, '逐店分通道第三日验证覆盖', 'one shop, mode and identity evidence channel'))}
