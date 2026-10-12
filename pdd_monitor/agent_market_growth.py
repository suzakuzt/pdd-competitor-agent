"""Whole-scope growth ranks over complete same-date original observations.

Read-only: no model, sampling, persistence, collection or cross-identity merge.
The rapid flag is descriptive and never admits/excludes ranking candidates.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import timedelta
from fractions import Fraction

from .agent_insights import _clock, _safe_pair_rows
from .agent_market import _classify, _filter_key
from .history import _complete, _run_time, _time_evidence
from .warehouse_focus import _comparison, _day, _pairs, _yipin


BASES = (('confirmed', 'confirmed_goods_id', '可靠商品编号确认'),
         ('provisional', 'provisional_title_image', '同标题同原图线索，商品身份待核验'))


def validate_ranking(top_n=10, rank_by='growth_rate'):
    if type(top_n) is not int or not 1 <= top_n <= 50:
        raise ValueError('跨店增长榜数量须为1至50。')
    if rank_by not in ('growth_rate', 'delta'):
        raise ValueError('增长排序请选择增长率或新增件数。')


def _rank(items, by, limit):
    eligible = [p for p in items if by == 'delta' or p['previous_value'] > 0]
    def order(p):
        rate = Fraction(p['delta'], p['previous_value']) if p['previous_value'] > 0 else Fraction(-1)
        return ((-rate, -p['delta']) if by == 'growth_rate' else (-p['delta'], -rate)) + (p['shop_id'], p['observation_id'])
    eligible.sort(key=order)
    return [dict(p, rank=i, rank_by=by) for i, p in enumerate(eligible[:limit], 1)], len(eligible)


def build_growth_rankings(query, shops, now=None, *, ip=None, form=None, top_n=10, rank_by='growth_rate'):
    """Rank every legal positive pair, split by dates, identity and sales metric."""
    from .agent_market_report import _product
    validate_ranking(top_n, rank_by)
    clock = _clock(now)
    names = {r['shop_id']: r['shop_name'] for r in shops}
    if len(names) != len(shops) or not names or len(names) > 300:
        raise ValueError('增长榜须使用准确且不重复的店铺范围。')
    for sid, name in names.items():
        if sid in query._shops and query._shops[sid]['shop_name'] != name:
            raise ValueError('店铺名称与原卡来源不符。')
    ip_key, form_key = _filter_key(ip, 'ip'), _filter_key(form, 'form')
    by_run, daily, on_day = defaultdict(list), defaultdict(dict), defaultdict(lambda: defaultdict(list))
    for run in sorted(query._runs.values(), key=lambda r: (-_run_time(r)[1], r['run_id'])):
        if run['shop_id'] not in names or _run_time(run)[1] > clock.timestamp():
            continue
        query._check_run(run['run_id'], run['shop_id'])
        date = _day(run).isoformat()
        on_day[run['shop_id']][date].append(run)
        if _complete(run):
            daily[run['shop_id']].setdefault(date, run)
    for card in query._cards.values():
        if card['shop_id'] in names:
            query._check_card(card['observation_id'], card['shop_id'])
            by_run[card['run_id']].append(card)
    top_groups, periods = [], []
    to_date = clock.date().isoformat()
    for period, days in (('yesterday', 1), ('day_before', 2)):
        from_date = (clock.date() - timedelta(days=days)).isoformat()
        products, statuses, shop_rows, comparable_count, rapid_count = [], Counter(), [], 0, 0
        for sid, name in names.items():
            current, baseline = daily[sid].get(to_date), daily[sid].get(from_date)
            shop = dict(shop_id=sid, shop_name=name, from_date=from_date, to_date=to_date,
                current_run_id=current['run_id'] if current else None,
                previous_run_id=baseline['run_id'] if baseline else None,
                today_complete=bool(current), baseline_complete=bool(baseline),
                state='available' if current and baseline else 'missing_today' if not current else
                    'partial_baseline' if on_day[sid].get(from_date) else 'missing_baseline',
                comparable_count=0, positive_count=0)
            shop_rows.append(shop)
            if not current:
                continue
            rows = by_run[current['run_id']]
            pairs = _pairs(_safe_pair_rows(rows), _safe_pair_rows(by_run[baseline['run_id']])) if baseline else {}
            for card in rows:
                traits = _classify(card)
                if ((ip_key is not None and traits['ip'] != ip_key)
                        or (form_key is not None and traits['form'] != form_key)):
                    continue
                match = _comparison(card, current, baseline, pairs.get(card['observation_id']), from_date,
                                    None if baseline else shop['state'])
                statuses[match['status']] += 1
                if match['status'] not in ('comparable', 'zero_baseline'):
                    continue
                comparable_count += 1
                shop['comparable_count'] += 1
                if match['delta'] <= 0:
                    continue
                shop['positive_count'] += 1
                rapid_count += bool(match['rapid_growth'])
                old = query._cards[match['baseline_observation_id']]
                old_time, new_time = _time_evidence(old, baseline), _time_evidence(card, current)
                product = _product(query, dict(card=card, traits=traits, run=current), name)
                basis_label = next(label for _, code, label in BASES if code == match['match_basis'])
                product.update(previous_observation_id=old['observation_id'], previous_run_id=old['run_id'],
                    previous_date=from_date, observed_date=to_date, from_date=from_date, to_date=to_date,
                    previous_value=match['baseline_value'], current_value=_yipin(card),
                    previous_sales_label=old.get('sales_label'), previous_sales_raw=old.get('sales_raw'),
                    sales_metric_note='已拼/已抢按用户确认口径同为公开展示件数，保留两端原标签；不是核实订单',
                    delta=match['delta'], growth_rate=match['growth_rate'], comparison_days=days,
                    interval_days=match['interval_days'], sales_unit=card['sales_unit'],
                    match_basis=match['match_basis'], identity_confidence=match['match_basis'], basis_label=basis_label,
                    identity_confirmed=match['match_basis'] == 'confirmed_goods_id', same_sku_verified=False,
                    rapid_growth=match['rapid_growth'], zero_baseline=match['status'] == 'zero_baseline',
                    observed_at=card.get('observed_at'), previous_observed_at=old.get('observed_at'),
                    observed_window=dict(from_time=current['observed_from'], to_time=current['observed_to']),
                    previous_observed_window=dict(from_time=baseline['observed_from'], to_time=baseline['observed_to']),
                    time_evidence=dict(current_precision=new_time['precision'], previous_precision=old_time['precision'],
                        current_lower=new_time['lower'], current_upper=new_time['upper'],
                        previous_lower=old_time['lower'], previous_upper=old_time['upper']),
                    growth_label='区间公开展示数变化，非核实订单；零基数不计算增长率')
                products.append(product)
        metrics = sorted({p['sales_label'] for p in products}) or ['已拼']
        period_info = dict(key=period, from_date=from_date, to_date=to_date, comparison_days=days,
            scope_shop_count=len(names), today_complete_shop_count=sum(s['today_complete'] for s in shop_rows),
            baseline_complete_shop_count=sum(s['today_complete'] and s['baseline_complete'] for s in shop_rows),
            comparable_listing_count=comparable_count, growth_listing_count=len(products), rapid_listing_count=rapid_count,
            shop_rows=shop_rows, gaps={k: v for k, v in statuses.items() if k not in ('comparable', 'zero_baseline')},
            all_candidates_computed=True, sampled=False)
        periods.append(period_info)
        for channel, basis, label in BASES:
            for metric in metrics:
                candidates = [p for p in products if p['match_basis'] == basis and p['sales_label'] == metric]
                ranks, counts = {}, {}
                for ranking in ('growth_rate', 'delta'):
                    ranks[ranking], counts[ranking] = _rank(candidates, ranking, top_n)
                zeros, zero_count = _rank([p for p in candidates if p['zero_baseline']], 'delta', top_n)
                top_groups.append(dict(key=f'{period}:{channel}:{metric}', comparison_key=period,
                    from_date=from_date, to_date=to_date, comparison_days=days, basis=channel, basis_label=label,
                    sales_label=metric, sales_unit='件', rank_by=rank_by, requested_top_n=top_n,
                    candidate_count=len(candidates), rankable_count=counts[rank_by], returned_count=len(ranks[rank_by]),
                    rankable_counts=counts, products=ranks[rank_by], rankings=ranks,
                    zero_baseline_count=zero_count, zero_baseline_products=zeros,
                    omitted_count=max(0, counts[rank_by] - top_n),
                    all_candidates_computed=True, sampled=False, rapid_filter_applied=False,
                    scope_shop_count=len(names), baseline_complete_shop_count=period_info['baseline_complete_shop_count'],
                    note='在本日期区间与身份依据内，按当前原标签分栏对全部正增长原卡排序；已拼/已抢同为展示件数，保留两端原标签。不足所需数量按实际交付，不以快速增长门槛过滤。'))
    return dict(growth_top_groups=top_groups, growth_ranking=dict(version='whole_scope_growth_v1',
        requested_top_n=top_n, rank_by=rank_by, all_candidates_computed=True, sampled=False,
        rapid_filter_applied=False, zero_baseline_policy='separate_for_rate_included_for_delta',
        periods=periods, snapshot=deepcopy(query._snapshot),
        limitations=['今天/昨天及今天/前天分榜，不把两日总变化冒充一日增量。',
                    '可靠编号和同标题原图线索分榜；商品原卡不合并，线索不确认同SKU。',
                    '增长率=(当前精确展示数-基期精确展示数)/基期，零基数增长率未知。',
                    '已拼/已抢依已确认口径同为展示件数，按当前标签分榜并保留两端原标签；负差、缺日、身份冲突、时间或销量不可比均不补零。']))
