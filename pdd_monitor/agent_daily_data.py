"""Read-only multi-shop daily evidence over one reviewed AgentQuery snapshot.

This is evidence preparation, not a commercial score or a collection trigger.
Shop membership must already have been explicitly selected by the user. Model
summaries and display code can use the same original cards and comparison facts.
"""
from __future__ import annotations

from copy import deepcopy

from .agent_insights import LIMITATIONS as INSIGHT_LIMITATIONS, _clock, shop_brief
from .agent_query import _integer
from .agent_workspace_data import MAX_SHOPS, WorkspaceData, _date
from .shop_management import SHOP_ID


MAX_CANDIDATES = 15
SOURCE_CANDIDATE_LIMIT = 20  # agent_insights.shop_brief's validated maximum.
COMPARISON_PRIORITY = ('yesterday', 'previous', 'day_before', 'recent')
LIMITATIONS = INSIGHT_LIMITATIONS + [
    '不同实际观察区间分别列出，不混成多店增长榜；同日标签也不代表观察时长相等。',
    '已核验增长与同图身份线索分开；同一商品编号不等于已核对同一规格。',
    '采购、运费、平台费及利润未知，展示价不能替代成本；仍需成本和试卖验证。',
    '每店从所选区间展示增量前20张原卡中优先筛选已标记的快速增长；不是全部快速增长项的覆盖。',
]


def _comparison_summary(item):
    return {key: deepcopy(value) for key, value in item.items() if key != 'rows'}


def _candidate_order(row):
    return (row.get('rapid_growth') is not True, not row['identity_confirmed'],
            -row['delta'], -(row['growth_rate'] or 0), row['observation_id'])


def _group_key(item):
    # Calendar labels alone do not make two observation intervals comparable.
    # Exact endpoint strings make the conservative grouping inspectable. This
    # does not claim that equal run endpoints prove equal per-card read times.
    return (item['key'], item['from_date'], item['to_date'],
            item.get('previous_observed_to'), item.get('observed_to'))


def _empty_shop(shop, clock):
    return {key: deepcopy(shop[key]) for key in ('shop_id', 'shop_name', 'current_category', 'identity_verified')} | {
        'status': 'no_reviewed_records', 'summary': '尚无已发布商品记录，暂不能判断增长。',
        'latest_date': None, 'date': None, 'reference_date': None,
        'freshness': {'as_of': clock.isoformat(), 'today': clock.date().isoformat(),
                      'last_complete_at': None, 'latest_at': None, 'age_days': None,
                      'latest_partial': False, 'today_complete': False},
        'metrics': [], 'comparisons': [], 'selected_comparison': None,
        'candidate_count': 0, 'provisional_candidate_count': 0,
        'source_sampled_count': 0, 'selected_candidate_count': 0,
        'run_ids': [], 'needs_data': True,
    }


def build_daily_evidence(service, shop_ids, now=None, limit_per_shop=5):
    """Prepare current coverage and bounded, source-bound growth candidates.

    Every requested identity is verified before reading the query. No current
    page shop, category-name heuristic, snapshot reference date or previous
    task can supply a missing target. All requested shops remain in ``shops``;
    the 15-card bound limits presentation, never the reported shop coverage.

    A comparison with matched cards but no positive growth is still usable and
    takes priority over older growth. A missing/partial yesterday uses this
    shop's nearest earlier complete collection date, with its real interval.
    Candidates and provisional_candidates combined contain at most 15 cards;
    confirmed identities are shown first, one card per interval on each pass.
    Ranking applies only within comparison_groups, never across their periods.
    Each shop selects from at most the insight tool's 20 delta-leading rows;
    a rapid-growth flag receives priority within that bounded evidence pool.
    """
    clock = _clock(now)
    _integer(limit_per_shop, 'limit_per_shop', 1, 20)
    if (type(shop_ids) is not list or not 1 <= len(shop_ids) <= MAX_SHOPS
            or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in shop_ids)
            or len(set(shop_ids)) != len(shop_ids)):
        raise ValueError('请明确选择不重复的已核验店铺，最多50家。')
    catalog = WorkspaceData(service)._catalog()
    active = {row['shop_id']: row for row in catalog['shops']
              if row['identity_verified'] and not row['is_deleted']}
    if not set(shop_ids) <= set(active):
        raise ValueError('部分店铺已删除、身份冲突或尚未核验，请重新确认观察清单。')
    query = service.query()
    result = {
        'version': 1, 'status': 'ok', 'tool': 'daily_portfolio_evidence',
        'date': clock.date().isoformat(), 'as_of': clock.isoformat(),
        'snapshot': deepcopy(query._snapshot), 'management_revision': catalog['management_revision'],
        'shops': [], 'candidates': [], 'provisional_candidates': [], 'comparison_groups': [],
        'covered_shop_ids': list(shop_ids), 'total': len(shop_ids),
        'candidate_limit': MAX_CANDIDATES, 'limit_per_shop': limit_per_shop,
        'source_candidate_limit': SOURCE_CANDIDATE_LIMIT,
        'sampling_note': f'每店从所选区间展示增量前20张原卡中筛选最多{limit_per_shop}张；区间轮流展示，身份线索单列，不代表全部快速增长项已展示。',
        'candidate_population': 0, 'provisional_candidate_population': 0,
        'truncated': False, 'limitations': LIMITATIONS[:], 'untrusted_data': True,
        'website_collection_performed': False, 'business_data_written': False,
        'cost_status': 'unknown',
    }
    groups, seen = {}, set()
    coverage = {key: [] for key in ('today_complete_shop_ids', 'missing_today_shop_ids',
                                  'yesterday_comparable_shop_ids', 'previous_comparable_shop_ids', 'day_before_comparable_shop_ids',
                                  'recent_only_shop_ids', 'not_comparable_shop_ids')}
    for sid in shop_ids:
        shop = active[sid]
        if sid not in query._shops:
            result['shops'].append(_empty_shop(shop, clock))
            coverage['missing_today_shop_ids'].append(sid)
            coverage['not_comparable_shop_ids'].append(sid)
            continue
        brief = shop_brief(query, sid, now=clock, limit=SOURCE_CANDIDATE_LIMIT, comparison='yesterday')
        comparisons = {item['key']: item for item in brief['comparisons']}
        selected = next((comparisons[key] for key in ('previous', 'recent')
                         if comparisons[key]['compared_count'] > 0), None)
        selected_rows = sorted(selected['rows'], key=_candidate_order)[:limit_per_shop] if selected is not None else []
        freshness = deepcopy(brief['freshness'])
        coverage['today_complete_shop_ids' if freshness['today_complete'] else 'missing_today_shop_ids'].append(sid)
        for key in ('yesterday', 'previous', 'day_before'):
            if comparisons[key]['compared_count'] > 0:
                coverage[key + '_comparable_shop_ids'].append(sid)
        if selected is None:
            coverage['not_comparable_shop_ids'].append(sid)
        elif selected['key'] == 'recent':
            coverage['recent_only_shop_ids'].append(sid)
        metrics = deepcopy(brief['metrics'])
        # The first two metrics describe the actual latest complete run. Only
        # replace the comparison metric, never convert missing counts to zero.
        if selected is not None:
            metrics[-1] = {'label': '区间增长原卡', 'value': selected['growth_count'],
                           'run_id': selected['run_id'], 'previous_run_id': selected['previous_run_id']}
        item = {key: deepcopy(shop[key]) for key in ('shop_id', 'shop_name', 'current_category', 'identity_verified')}
        item.update(status='comparable' if selected is not None else 'needs_data',
                    summary=(selected['note'] if selected is not None else comparisons['previous']['note']),
                    latest_date=_date(freshness['last_complete_at']) if freshness['last_complete_at'] else None,
                    date=_date(freshness['last_complete_at']) if freshness['last_complete_at'] else None,
                    reference_date=_date(freshness['last_complete_at']) if freshness['last_complete_at'] else None,
                    freshness=freshness, metrics=metrics,
                    comparisons=[_comparison_summary(comparisons[key]) for key in COMPARISON_PRIORITY],
                    selected_comparison=_comparison_summary(selected) if selected is not None else None,
                    candidate_count=selected['confirmed_growth_count'] if selected is not None else 0,
                    provisional_candidate_count=selected['provisional_growth_count'] if selected is not None else 0,
                    source_sampled_count=len(selected['rows']) if selected is not None else 0,
                    selected_candidate_count=len(selected_rows),
                    run_ids=deepcopy(brief['run_ids']), needs_data=not freshness['today_complete'] or selected is None)
        result['shops'].append(item)
        if selected is None:
            continue
        result['candidate_population'] += selected['confirmed_growth_count']
        result['provisional_candidate_population'] += selected['provisional_growth_count']
        group_key = _group_key(selected)
        group = groups.setdefault(group_key, {'comparison': selected['key'], 'label': selected['label'],
            'from_date': selected['from_date'], 'to_date': selected['to_date'],
            'previous_observed_to': selected.get('previous_observed_to'),
            'comparison_days': selected.get('comparison_days'), 'fallback_used': selected.get('fallback_used', False),
            'observed_to': selected.get('observed_to'), 'shop_ids': [], 'rows': [],
            'candidate_population': 0, 'provisional_candidate_population': 0, 'source_sampled_count': 0})
        group['shop_ids'].append(sid)
        group['candidate_population'] += selected['confirmed_growth_count']
        group['provisional_candidate_population'] += selected['provisional_growth_count']
        group['source_sampled_count'] += len(selected['rows'])
        for row in selected_rows:
            key = (sid, row['run_id'], row['observation_id'])
            if key in seen:
                continue
            # Keep provenance checks local. No row from another run/shop can
            # borrow this group's timestamps or this shop's verified identity.
            anchor = row['anchor_card']
            if (anchor.get('shop_id'), anchor.get('run_id'), anchor.get('observation_id')) != key:
                raise ValueError('增长原卡的店铺或轮次不一致，请重新核对快照。')
            seen.add(key)
            candidate = deepcopy(row)
            candidate.update(shop_id=sid, shop_name=shop['shop_name'],
                             candidate_key='|'.join(map(str, key)),
                             title=anchor.get('title') or '', card=deepcopy(anchor),
                             growth={key: deepcopy(row[key]) for key in (
                                 'delta', 'growth_rate', 'basis', 'identity_confirmed', 'same_sku_verified',
                                 'comparison', 'from_date', 'to_date', 'previous_value', 'current_value',
                                 'previous_observation_id', 'previous_run_id', 'zero_baseline',
                                 'rapid_growth', 'rate24', 'rate_status', 'interval_hours',
                                 'interval_hours_lower', 'interval_hours_upper', 'comparison_days',
                                 'interval_days', 'daily_delta', 'daily_growth_rate', 'rapid_basis') if key in row},
                             cost_status='unknown', purchase_cost=None, margin=None)
            group['rows'].append(candidate)
    ordered = sorted(groups.values(), key=lambda group: (
        COMPARISON_PRIORITY.index(group['comparison']), group['from_date'] or '', group['to_date'] or '',
        group['previous_observed_to'] or '', group['observed_to'] or ''))
    queues = []
    for number, group in enumerate(ordered, 1):
        rows = sorted(group.pop('rows'), key=lambda row: (_candidate_order(row), row['shop_id']))
        group.update(group_id=f'interval_{number}', ranking_scope='this_interval_only',
                     ranking_basis='rapid_growth_then_identity_then_delta_within_sample',
                     ranked_keys=[], provisional_keys=[], sampled_candidate_count=len(rows))
        confirmed_rank, provisional_rank = 0, 0
        channels = {'candidates': [], 'provisional_candidates': []}
        for row in rows:
            row['comparison_group_id'] = group['group_id']
            if row['identity_confirmed']:
                confirmed_rank += 1
                row['rank_in_group'] = confirmed_rank
                channels['candidates'].append(row)
            else:
                provisional_rank += 1
                row['rank_in_group'] = provisional_rank
                channels['provisional_candidates'].append(row)
        queues.append((group, channels))
    # This is a presentation rotation, not a comparison across intervals.
    # Never use cross-group delta to choose a shop or to imply a global rank.
    shown = 0
    for channel in ('candidates', 'provisional_candidates'):
        while shown < MAX_CANDIDATES:
            progressed = False
            for group, channels in queues:
                if shown >= MAX_CANDIDATES:
                    break
                if not channels[channel]:
                    continue
                row = channels[channel].pop(0)
                shown += 1
                row['display_order'] = shown
                result[channel].append(row)
                group['ranked_keys' if channel == 'candidates' else 'provisional_keys'].append(row['candidate_key'])
                progressed = True
            if not progressed:
                break
    for group in ordered:
        group['displayed_candidate_count'] = len(group['ranked_keys']) + len(group['provisional_keys'])
        result['comparison_groups'].append(group)
    result['truncated'] = result['candidate_population'] + result['provisional_candidate_population'] > shown
    result['coverage'] = {'requested_shops': len(shop_ids), 'covered_shops': len(result['shops']),
                          'shops': len(result['shops']),
                          'today_complete': len(coverage['today_complete_shop_ids']),
                          'yesterday_comparable': len(coverage['yesterday_comparable_shop_ids']),
                          'previous_comparable': len(coverage['previous_comparable_shop_ids']),
                          'day_before_comparable': len(coverage['day_before_comparable_shop_ids']),
                          'missing_today': len(coverage['missing_today_shop_ids']), **coverage}
    result['summary'] = (f"已核对{len(result['shops'])}家观察店铺，今天有完整记录{result['coverage']['today_complete']}家；"
                         f"今天对前次完整采集日可比{result['coverage']['previous_comparable']}家，"
                         f"缺今日完整记录{result['coverage']['missing_today']}家。"
                         f"当前展示已核验增长{len(result['candidates'])}张原卡、"
                         f"待核对身份线索{len(result['provisional_candidates'])}张，区间分别列出，成本待补。")
    return result
