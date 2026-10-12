"""Concise assistant briefs derived only from an AgentQuery's reviewed evidence.

No model, file, database, network, collection or settings access.  Calendar-day
comparisons are relative to the supplied clock in Beijing, not an old snapshot.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta

from .agent_query import _http_url, _integer
from .history import SHANGHAI, _complete, _run_time, _time_evidence
from .trend_signals import _interval
from .warehouse_focus import _comparison, _day, _pairs, _yipin


COMPARISONS = {'recent': '最近两个完整数据日', 'yesterday': '今天对比昨天', 'previous': '今天对比前次完整采集日', 'day_before': '今天对比前天'}
LIMITATIONS = [
    '差值来自原卡的公开展示数，不是核实订单；缺日、缺销量不补零。',
    '可靠商品编号与同标题同原图线索分别标注；后者需要核对商品身份，不确认同一SKU。',
    '按所示区间展示增量排序；跨日及前次采集日的快速增长按明确实际读取间隔折算每24小时至少10件且复合增幅至少30%，区间总增量不是单日增量；零基期单列。',
    '关注建议用于后续核对和观察，不代表已验证的爆款、利润或实际上架时间。',
]


def _clock(now):
    if now is None:
        return datetime.now(SHANGHAI)
    if isinstance(now, str):
        try:
            now = datetime.fromisoformat(now.replace('Z', '+00:00'))
        except ValueError as exc:
            raise ValueError('now requires an offset-aware date and time') from exc
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now requires an offset-aware date and time')
    return now.astimezone(SHANGHAI)


def _safe_pair_rows(rows):
    # AgentQuery intentionally omits image-variant provenance.  Without that
    # proof, a saved SHA cannot prove original-image equivalence.  Exact source
    # URL clues and unique, reliable goods IDs remain available.
    return [dict(row, asset_sha256=None, image_url=_http_url(row.get('image_url'))) for row in rows]


def _interval_evidence(row, run):
    evidence = _time_evidence(row, run)
    return dict(time_lower_epoch=evidence['lower'], time_upper_epoch=evidence['upper'],
                observed_at_precision=evidence['precision'])


def _one_comparison(query, key, current, baseline, current_rows, baseline_rows, *, today, limit, on_day):
    expected = today - timedelta(days=1 if key == 'yesterday' else 2)
    result = dict(key=key, label=COMPARISONS[key],
                  from_date=_day(baseline).isoformat() if baseline else expected.isoformat() if key not in ('recent', 'previous') else None,
                  to_date=_day(current).isoformat() if current else today.isoformat(),
                  run_id=current['run_id'] if current else None,
                  previous_run_id=baseline['run_id'] if baseline else None,
                  observed_to=current['observed_to'] if current else None,
                  previous_observed_to=baseline['observed_to'] if baseline else None,
                  comparison_days=(_day(current) - _day(baseline)).days if current and baseline else None,
                  fallback_used=bool(key == 'previous' and current and baseline and (_day(current) - _day(baseline)).days > 1),
                  state='available', note='', compared_count=0, growth_count=0, rapid_count=0,
                  confirmed_growth_count=0, provisional_growth_count=0, gaps={}, rows=[])
    if current is None:
        result.update(state='missing_today' if key != 'recent' else 'no_complete_run',
                      note='今天尚无完整采集，暂不能比较今天的增长。' if key != 'recent' else '尚无完整采集，先补齐本店数据。')
        return result
    if baseline is None:
        partial = key not in ('recent', 'previous') and any(not _complete(run) for run in on_day.get(expected.isoformat(), []))
        result.update(state='partial_baseline' if partial else 'missing_baseline',
                      note=(f"{expected.isoformat()}只有部分采集，暂不能完整比较。" if partial else
                            f"缺少{expected.isoformat()}的完整采集；前次采集日比较另列实际日期。") if key not in ('recent', 'previous') else
                            '尚无更早的完整采集日，还不能判断增长。' if key == 'previous' else '只有一轮完整采集，还不能判断增长。')
        if key == 'previous':
            result['from_date'] = None
        return result
    pairs = _pairs(_safe_pair_rows(current_rows), _safe_pair_rows(baseline_rows))
    old_by_id = {row['observation_id']: row for row in baseline_rows}
    gaps, growth = Counter(), []
    for card in current_rows:
        match = _comparison(card, current, baseline, pairs[card['observation_id']], result['from_date'], None,
                            normalize_growth=key == 'previous' or result['comparison_days'] > 1)
        if match['status'] not in ('comparable', 'zero_baseline'):
            gaps[match['status']] += 1
            continue
        result['compared_count'] += 1
        if match['delta'] <= 0:
            continue
        previous = old_by_id[match['baseline_observation_id']]
        interval = _interval(_interval_evidence(previous, baseline), _interval_evidence(card, current), match['delta'])
        basis = match['match_basis']
        reason = f"展示数 {match['baseline_value']} → {_yipin(card)}，增加 {match['delta']} 件"
        if match['baseline_value'] == 0:
            reason += '；基期为0，不计算涨幅'
        else:
            reason += f"（+{match['growth_rate'] * 100:.1f}%）"
        if basis == 'provisional_title_image':
            reason += '；同图线索，身份待核对'
        if result['comparison_days'] > 1:
            reason += f"；{result['from_date']} → {result['to_date']}，跨{result['comparison_days']}个自然日的区间总增量"
        growth.append(dict(observation_id=card['observation_id'], previous_observation_id=previous['observation_id'],
                           run_id=current['run_id'], previous_run_id=baseline['run_id'],
                           from_date=result['from_date'], to_date=result['to_date'], comparison=key,
                           previous_value=match['baseline_value'], current_value=_yipin(card),
                           delta=match['delta'], growth_rate=match['growth_rate'], rapid_growth=match['rapid_growth'],
                           comparison_days=result['comparison_days'], interval_days=match['interval_days'],
                           daily_delta=match['daily_delta'], daily_growth_rate=match['daily_growth_rate'], rapid_basis=match['rapid_basis'],
                           zero_baseline=match['baseline_value'] == 0, basis=basis,
                           identity_confirmed=basis == 'confirmed_goods_id', same_sku_verified=False,
                           reason=reason, anchor_card=query._card(card), **interval))
    growth.sort(key=lambda row: (-row['delta'], -(row['growth_rate'] or 0), row['observation_id']))
    result.update(growth_count=len(growth), rapid_count=sum(row['rapid_growth'] for row in growth),
                  confirmed_growth_count=sum(row['identity_confirmed'] for row in growth),
                  provisional_growth_count=sum(not row['identity_confirmed'] for row in growth),
                  gaps=dict(gaps), rows=growth[:limit])
    if not result['compared_count']:
        result.update(state='no_comparable_cards', note='两轮已有数据，但商品身份、精确销量或时间还不满足比较条件。')
    elif not growth:
        result.update(state='no_growth', note=f"已对应 {result['compared_count']} 张原卡，未发现可确认的正增长。")
    else:
        result['note'] = f"{len(growth)} 张原卡展示数增长，其中 {result['rapid_count']} 张符合快速增长规则。"
    if key == 'previous':
        result['note'] = (f"{result['from_date']} → {result['to_date']}，间隔{result['comparison_days']}天；" +
                          ('缺日已跳过，增加量是整个区间的变化。' if result['fallback_used'] else '') + result['note'])
    return result


def shop_brief(query, shop_id, *, now=None, limit=5, comparison='recent'):
    """Read a compact shop brief, explicit calendar comparisons and next question.

    `comparison` controls candidate selection only. All comparison
    periods retain their real evidence dates and availability in the response.
    """
    _integer(limit, 'limit', 1, 20)
    if type(comparison) is not str or comparison not in COMPARISONS:
        raise ValueError('comparison must be recent, yesterday, or day_before')
    shop = query._shop(shop_id)
    clock = _clock(now)
    today = clock.date()
    runs = sorted((run for run in query._runs.values() if run['shop_id'] == shop_id
                   and _run_time(run)[1] <= clock.timestamp()),
                  key=lambda run: (-_run_time(run)[1], run['run_id']))
    complete = [run for run in runs if _complete(run)]
    reference = complete[0] if complete else None
    latest = runs[0] if runs else None
    by_run, on_day, daily = {}, {}, {}
    for run in runs:
        by_run[run['run_id']] = []
        day = _day(run).isoformat()
        on_day.setdefault(day, []).append(run)
        if _complete(run):
            daily.setdefault(day, run)
    for card in query._cards.values():
        if card['shop_id'] == shop_id and card['run_id'] in by_run:
            by_run[card['run_id']].append(card)
    comparisons = []
    for key in COMPARISONS:
        if key == 'recent':
            current = reference
            baseline = next((run for run in complete if reference and _day(run) < _day(reference)), None)
        elif key == 'previous':
            current = daily.get(today.isoformat())
            baseline = next((run for run in complete if _day(run) < today), None)
        else:
            current = daily.get(today.isoformat())
            baseline = daily.get((today - timedelta(days=1 if key == 'yesterday' else 2)).isoformat())
        comparisons.append(_one_comparison(query, key, current, baseline,
                            by_run.get(current['run_id'], []) if current else [],
                            by_run.get(baseline['run_id'], []) if baseline else [],
                            today=today, limit=limit, on_day=on_day))
    primary = next(row for row in comparisons if row['key'] == comparison)
    candidates = deepcopy(primary['rows'])
    reference_rows = by_run.get(reference['run_id'], []) if reference else []
    positive = [row for row in reference_rows if _yipin(row) is not None and _yipin(row) > 0]
    top_sales = [dict(observation_id=row['observation_id'], run_id=row['run_id'],
                      reason=f"累计展示 {_yipin(row)} 件，尚不代表近期增长", basis='cumulative_display',
                      anchor_card=query._card(row))
                 for row in sorted(positive, key=lambda row: (-_yipin(row), row['observation_id']))[:limit]]
    age_days = (today - _day(reference)).days if reference else None
    latest_partial = bool(latest and not _complete(latest))
    fresh_note = (f"最近完整数据为 {_day(reference).isoformat()}，共 {len(reference_rows)} 张原卡。" if reference else
                  '本店还没有完整采集数据。')
    if latest_partial:
        fresh_note += '最近一次只采集了部分数据，分析仍使用最近完整轮。' if reference else '最近一次为部分采集。'
    summary = fresh_note + primary['note']
    next_question = ('要先看这几款的历史变化，还是继续筛选有销量的商品？' if candidates else
                     '今天还缺完整数据，要为这家店准备采集吗？' if not daily.get(today.isoformat()) else
                     '增长资料还不足，要先看当前有销量的商品，还是检查哪些数据缺口需要补齐？')
    used_runs = {run_id for item in comparisons for run_id in (item['run_id'], item['previous_run_id']) if run_id}
    used_runs.update(run['run_id'] for run in (latest, reference) if run)
    # Partial-only days are also evidence for an explicit comparison gap.
    for days_ago in (0, 1, 2):
        used_runs.update(run['run_id'] for run in on_day.get((today - timedelta(days=days_ago)).isoformat(), []))
    observation_ids = list(dict.fromkeys(row['observation_id'] for row in candidates))
    return dict(status='ok', tool='shop_brief', shop_id=shop_id, shop_name=shop['shop_name'],
                snapshot=deepcopy(query._snapshot), summary=summary, comparison=comparison,
                freshness=dict(as_of=clock.isoformat(), today=today.isoformat(),
                               last_complete_at=reference['observed_to'] if reference else None,
                               latest_at=latest['observed_to'] if latest else None, age_days=age_days,
                               latest_partial=latest_partial, today_complete=today.isoformat() in daily),
                metrics=[dict(label='完整轮商品', value=len(reference_rows) if reference else '待采集', run_id=reference['run_id'] if reference else None),
                         dict(label='有销量原卡', value=len(positive) if reference else '待确认', run_id=reference['run_id'] if reference else None),
                         dict(label='区间增长原卡', value=primary['growth_count'] if primary['compared_count'] else '待比较', run_id=primary['run_id'], previous_run_id=primary['previous_run_id'])],
                comparisons=comparisons, candidates=candidates, top_sales=top_sales,
                observation_ids=observation_ids, run_ids=sorted(used_runs),
                limitations=LIMITATIONS[:], next_question=next_question)
