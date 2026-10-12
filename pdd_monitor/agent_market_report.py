"""Complete, read-only market reports. Facts and charts do not depend on an LLM.

One current complete run per registered identity; all scoped identities remain
visible, including missing data. Title tags are explicit evidence, not image
classification. Public cumulative counts never become daily sales estimates.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import timedelta
from statistics import fmean

from .agent_market import (build_market_evidence, _classify, _distribution,
                          _filter_key, _price_stats, IP_LABELS, FORM_LABELS, STYLE_LABELS)
from .agent_insights import _clock, _safe_pair_rows
from .history import _complete, _run_time
from .warehouse_focus import _pairs, _comparison, _yipin, _day

REPORT_VERSION = 'agent_market_report_v2'


def annotate_scope_associations(report, catalog, query=None):
    """Disclose correlated entrances without asserting actual store identity."""
    scope_ids = {r['shop_id'] for r in report['scope']['shops']}
    groups = []
    secondary = set()
    for group in (catalog.get('shop_verification') or {}).get('groups', []):
        ids = group.get('shop_ids') or []
        if (group.get('basis') == 'associated_share_source' and group.get('review_required') is True
                and len(ids) >= 2 and set(ids) <= scope_ids and group.get('primary_shop_id') in ids):
            groups.append(dict(shop_name=group.get('shop_name'), registered_identity_count=len(ids),
                review_required=True, same_store_identity_verified=False))
            secondary.update(sid for sid in ids if sid != group['primary_shop_id'])
    report['scope']['source_association_groups'] = groups
    report['scope']['registered_identity_count'] = len(scope_ids)
    report['scope']['independent_merchant_count'] = None
    report['cross_validation']['source_association_group_count'] = len(groups)
    if groups:
        note = f"范围含{len(groups)}组来源关联入口，实际是否同一商家仍待核验；所有历史按原身份分别保留，店数不是已认证独立商家数。"
        report['limitations'].insert(0, note)
        if query is not None:
            rows = [query._cards[oid] for oid in report['sources']['observation_ids'] if query._cards[oid]['shop_id'] not in secondary]
            records = [dict(card=row, run=query._runs[row['run_id']], traits=_classify(row)) for row in rows]
            report['cross_validation']['association_sensitivity'] = dict(
                status='scenario_only', original_card_count=report['coverage']['selected_listing_count'],
                sensitivity_card_count=len(records), excluded_secondary_identity_count=len(secondary),
                price_stats=_stats(records),
                note='仅按主入口作敏感性情景对照，不认定同一商家，不删除或合并原始资料。')
    return report


def _stats(records):
    result = _price_stats(records)
    for basis, stats in result.items():
        values = [r['traits']['price']['value'] for r in records if r['traits']['price']['basis'] == basis]
        stats['mean'] = round(fmean(values), 6) if values else None
        stats['shop_price_medians'] = []
        by_shop = defaultdict(list)
        for record in records:
            if record['traits']['price']['basis'] == basis:
                by_shop[record['card']['shop_id']].append(record['traits']['price']['value'])
        for sid, prices in sorted(by_shop.items()):
            stats['shop_price_medians'].append(dict(shop_id=sid, listing_count=len(prices), **_distribution(prices)))
        stats['omitted_shop_count'] = 0
        medians_without = []
        if len(by_shop) >= 2:
            all_prices = [(r['card']['shop_id'], r['traits']['price']['value']) for r in records if r['traits']['price']['basis'] == basis]
            for sid in by_shop:
                medians_without.append(_distribution([value for owner, value in all_prices if owner != sid])['median'])
        stats['leave_one_shop_out_median_min'] = min(medians_without) if medians_without else None
        stats['leave_one_shop_out_median_max'] = max(medians_without) if medians_without else None
    return result


def _sales_metric(card):
    return card.get('sales_label') if _yipin(card) is not None else None


def _product(query, record, name):
    row, traits = record['card'], record['traits']
    local = query._card(row)
    image = local.get('image_url')
    if local.get('image_state') == 'cached' and local.get('asset_sha256'):
        image = '/__pdd_image/' + local['asset_sha256']
    return dict(observation_id=row['observation_id'], shop_id=row['shop_id'], shop_name=name,
        run_id=row['run_id'], title=row.get('title') or '未标注商品标题', image_url=image,
        image_status=local.get('image_state'), asset_sha256=local.get('asset_sha256'),
        price_raw=row.get('price_raw'), price_value=traits['price']['value'], price_basis=traits['price']['basis'],
        sales_raw=row.get('sales_raw'), sales_value=_yipin(row), sales_label=_sales_metric(row),
        observed_date=_day(record['run']).isoformat(), ip_label=IP_LABELS[traits['ip']][0],
        form_label=FORM_LABELS[traits['form']], style_labels=[STYLE_LABELS[k] for k in traits['styles']])


def _trend(query, shops, clock, selected):
    """Same-date prices and adjacent-date changes; missing days stay null."""
    scope = {row['shop_id'] for row in shops}
    by_run, by_day = defaultdict(list), defaultdict(dict)
    for card in query._cards.values():
        if card['shop_id'] in scope:
            by_run[card['run_id']].append(card)
    for run in sorted(query._runs.values(), key=lambda r: (-_run_time(r)[1], r['run_id'])):
        if run['shop_id'] in scope and _complete(run) and _run_time(run)[1] <= clock.timestamp():
            by_day[_day(run).isoformat()].setdefault(run['shop_id'], run)
    first = max(clock.date() - timedelta(days=29), min((_clock(d + 'T00:00:00+08:00').date() for d in by_day), default=clock.date()))
    output = []
    day = first
    while day <= clock.date():
        date = day.isoformat()
        runs = by_day.get(date, {})
        records, baseline_run_ids, channels = [], [], {'confirmed': [], 'provisional': []}
        for sid, run in runs.items():
            old = by_day.get((day - timedelta(days=1)).isoformat(), {}).get(sid)
            if old:
                baseline_run_ids.append(old['run_id'])
            pairs = _pairs(_safe_pair_rows(by_run[run['run_id']]), _safe_pair_rows(by_run[old['run_id']])) if old else {}
            for card in by_run[run['run_id']]:
                traits = _classify(card)
                if not selected(traits):
                    continue
                records.append(dict(card=card, run=run, traits=traits))
                if old:
                    match = _comparison(card, run, old, pairs.get(card['observation_id']), _day(old).isoformat(), None)
                    if match['status'] in ('comparable', 'zero_baseline'):
                        channel = 'confirmed' if match['match_basis'] == 'confirmed_goods_id' else 'provisional'
                        channels[channel].append(match)
        stats = _stats(records)
        row = dict(date=date, complete_shop_count=len(runs), listing_count=len(records) if runs else None,
            plain_mean=stats['plain_display']['mean'], plain_median=stats['plain_display']['median'],
            coupon_mean=stats['coupon_display']['mean'], coupon_median=stats['coupon_display']['median'],
            source_run_ids=[r['run_id'] for r in runs.values()], baseline_run_ids=baseline_run_ids)
        for channel, values in channels.items():
            row[channel + '_comparable_count'] = len(values) if values else None
            row[channel + '_growth_count'] = sum(v['delta'] > 0 for v in values) if values else None
            row[channel + '_median_delta'] = _distribution([v['delta'] for v in values])['median']
        output.append(row)
        day += timedelta(days=1)
    return output


def _insights(report):
    coverage = report['coverage']
    insights = []
    insights.append(dict(title='先看可用数据与时效',
        detail=f"范围内{coverage['authorized_shop_count']}个已核验店铺身份，{coverage['complete_shop_count']}个有完整记录、{coverage['selected_listing_count']}张原卡；今天完整{coverage['today_complete_shop_count']}个。",
        evidence=f"最新完整参考日期：{'、'.join(sorted(coverage['reference_dates'])) or '暂无'}。", action='先补今天缺数据的入口，再确认日增长。'))
    ips = [r for r in report['ip_rows'] if r['key'] not in ('unknown', 'multi')]
    if ips:
        best = sorted(ips, key=lambda r: (-r['shop_count'], -r['listing_count'], r['key']))[0]
        insights.append(dict(title=f"优先研究：{best['label']}",
            detail=f"标题明确涉及{best['shop_count']}个店铺身份、{best['listing_count']}张原卡；这是样本陈列覆盖，不能直接认定畅销或商业价值第一。",
            evidence=f"单店最高陈列占比{best['top_shop_display_share']:.1%}；{best['corroboration_label']}。",
            action='查看该IP的形态×价格交叉，再用可比增长筛跟品。'))
    forms = [r for r in report['form_rows'] if r['key'] not in ('unknown', 'multi')]
    if forms and coverage['selected_listing_count']:
        dominant = forms[0]
        insights.append(dict(title=f"形态竞争：{dominant['label']}",
            detail=f"{dominant['listing_count']}张原卡，覆盖{dominant['shop_count']}个登记身份，占所选原卡{dominant['listing_count']/coverage['selected_listing_count']:.1%}。",
            evidence='这是陈列供给结构；多店重复供给可能带来同质竞争，尚未验证需求、同规格或利润。',
            action='先比较同IP、同形态和价档的原卡，再核算小批试卖成本，避免只追累计销量。'))
    plain = report['price_summary']['plain_display']
    if plain['count']:
        insights.append(dict(title='展示价格定位',
            detail=f"普通展示价均值¥{plain['mean']:.2f}、中位¥{plain['median']:.2f}，中间50%原卡为¥{plain['p25']:.2f}—¥{plain['p75']:.2f}，计{plain['count']}张可数值比较原卡。",
            evidence='券后价另算；均值包含不同IP/形态/规格，详表提供同IP与形态分层。',
            action='选定同规格后补进货成本，再比较低价试卖与高价差异化方案。'))
    for growth in report['growth_groups'][:1]:
        confirmed, clues = growth['confirmed'], growth['provisional']
        if not growth['baseline_complete_shop_count']:
            insights.append(dict(title='今日增长需要补齐比较记录',
                detail=f"{growth['from_date']} → {growth['to_date']}：没有同一个登记身份同时具备两日完整记录，暂不能判断今天增长。",
                evidence=f"今天完整{coverage['today_complete_shop_count']}个，仍需核对同一入口的昨日记录；不能把零可比原卡解释成没有增长。",
                action='保留已采日期与入口，先准备今天尚缺完整数据的清单，再安排下一日同入口更新。'))
            continue
        insights.append(dict(title='今天对昨天的跟品依据',
            detail=f"{growth['from_date']} → {growth['to_date']}：编号确认可比{confirmed['comparable_listing_count']}张、正增长{confirmed['growth_listing_count']}张；同图标题可比线索{clues['comparable_listing_count']}张、正增长{clues['growth_listing_count']}张。",
            evidence=f"{growth['baseline_complete_shop_count']}个店铺身份同时具备两日完整记录；负差、缺日期和指标冲突不补零。",
            action='先核对增长原卡与同款身份，再决定是否跟进。'))
    unknown = coverage['unknown_ip_count'] + coverage['multi_ip_count']
    if unknown:
        insights.append(dict(title='标签需核对的样本', detail=f"{unknown}张原卡标题未能唯一确定IP，保留在图表与全量统计中。",
            evidence='风格也是标题声明，不代表图片风格识别或用户偏好。', action='先核对未知IP及款式，避免漏掉正在起量的作品。'))
    return insights


def build_market_dashboard(query, shops, now=None, *, ip=None, form=None, top_per_shop=5, project=None, growth_top_n=10, growth_rank_by='growth_rate'):
    if type(top_per_shop) is not int or not 1 <= top_per_shop <= 20:
        raise ValueError('每店展示数量须为1至20。')
    clock = _clock(now)
    report = build_market_evidence(query, shops, now=clock, ip=ip, form=form, full=True)
    report['report_version'] = REPORT_VERSION
    from .agent_market_growth import build_growth_rankings
    report.update(build_growth_rankings(query, shops, now=clock, ip=ip, form=form,
        top_n=growth_top_n, rank_by=growth_rank_by))
    # Independently reconcile the new full-candidate ranks with the existing
    # complete, unsampled aggregate. A disagreement must never become a chart.
    for original, ranked in zip(report['growth_groups'], report['growth_ranking']['periods']):
        for key in ('from_date', 'to_date', 'comparable_listing_count', 'growth_listing_count',
                    'rapid_listing_count', 'baseline_complete_shop_count'):
            if original[key] != ranked[key]:
                raise ValueError('增长榜与全量原卡统计不一致，请核对来源。')
    report['methods']['growth_ranking'] = 'all_positive_same_period_metric_identity_pairs_not_rapid_sample'
    report['snapshot'] = deepcopy(query._snapshot)
    ip_key, form_key = _filter_key(ip, 'ip'), _filter_key(form, 'form')
    def selected(traits):
        return (ip_key is None or traits['ip'] == ip_key) and (form_key is None or traits['form'] == form_key)
    refs = {row['shop_id']: row['reference_run_id'] for row in report['coverage']['shop_rows']}
    records, per_shop = [], defaultdict(list)
    groups = {d: defaultdict(list) for d in ('ip', 'form', 'style', 'price', 'intersection')}
    for card in query._cards.values():
        if card['run_id'] != refs.get(card['shop_id']):
            continue
        traits = _classify(card)
        if not selected(traits):
            continue
        record = dict(card=card, run=query._runs[card['run_id']], traits=traits)
        records.append(record)
        per_shop[card['shop_id']].append(record)
        for dimension in ('ip', 'form'):
            groups[dimension][traits[dimension]].append(record)
        for style in traits['styles']:
            groups['style'][style].append(record)
        price_key = traits['price']['basis'] + ':' + traits['price']['band']
        groups['price'][price_key].append(record)
        groups['intersection'][':'.join((traits['ip'], traits['form'], price_key))].append(record)
    report['price_summary'] = _stats(records)
    for dimension, members in groups.items():
        for row in report[dimension + '_rows']:
            items = members[row['key']]
            row['price_stats'] = _stats(items)
            row['sales_by_metric'] = {metric: _distribution([_yipin(r['card']) for r in items if _sales_metric(r['card']) == metric]) for metric in ('已拼', '已抢')}
            row['corroboration'] = 'multi_shop_observed' if row['shop_count'] >= 3 and row['top_shop_display_share'] <= .5 else 'limited_or_concentrated'
            row['corroboration_label'] = '多店陈列可交叉核对' if row['corroboration'] == 'multi_shop_observed' else '来源较少或单店集中，需补证据'
    shop_rows = []
    for original in report['coverage']['shop_rows']:
        row = deepcopy(original)
        rows = per_shop[row['shop_id']]
        exact = [r for r in rows if _yipin(r['card']) is not None]
        exact.sort(key=lambda r: (-_yipin(r['card']), r['card']['observation_id']))
        row.update(selected_listing_count=len(rows), price_stats=_stats(rows),
            exact_sales_listing_count=len(exact), unknown_sales_listing_count=len(rows)-len(exact),
            top_products=[_product(query, r, row['shop_name']) for r in exact[:top_per_shop]],
            top_product_count=min(top_per_shop, len(exact)), top_per_shop=top_per_shop,
            ranking_basis='exact_public_cumulative_count_per_shop',
            top_groups=[dict(sales_label=metric, products=[_product(query, r, row['shop_name']) for r in exact if _sales_metric(r['card']) == metric][:top_per_shop])
                        for metric in ('已拼', '已抢') if any(_sales_metric(r['card']) == metric for r in exact)])
        # Mixed public metrics have independent lists, never one numerical rank.
        if len(row['top_groups']) > 1:
            row['top_products'] = [p for group in row['top_groups'] for p in group['products']]
            row['top_product_count'] = len(row['top_products'])
            row['ranking_basis'] = 'separate_exact_public_metric_per_shop'
        shop_rows.append(row)
    report['shop_rows'] = shop_rows
    report['shops'] = shop_rows
    report['daily_trend'] = _trend(query, shops, clock, selected)
    report['methods']['daily_price_trend'] = 'repeated_cross_section_per_observed_date_variable_store_and_card_coverage'
    report['daily_trend_note'] = '每日价格是当日已采完整原卡的横截面均价/中位价；店铺与原卡覆盖会变化，构成变化可能影响曲线，不代表同一款商品涨跌。'
    report['limitations'].append(report['daily_trend_note'])
    expected = len(records)
    checks = [dict(name=dimension, status='passed' if sum(r['listing_count'] for r in report[dimension+'_rows']) == expected else 'failed',
        detail=f"分组原卡数{sum(r['listing_count'] for r in report[dimension+'_rows'])} / 总体{expected}，未知和多标签桶保留。") for dimension in ('ip','form','price','intersection')]
    if any(check['status'] != 'passed' for check in checks):
        raise ValueError('市场分组与原卡总体不一致，报告尚未通过核对。')
    report['cross_validation'] = dict(status='passed', checks=checks, original_card_count=expected,
        scoped_shop_count=len(shop_rows), full_scope=True, different_dates_not_ranked=True,
        growth_different_dates_not_ranked=True,
        independent_merchant_identity_confirmed=False, interpretation='交叉核对是多店身份样本一致性；未认证为独立商家、用户偏好、成交需求或因果关系。')
    if project is not None:
        from .agent_market_validate import verify_market_rows
        validation_rows = [dict(shop_id=r['card']['shop_id'], observation_id=r['card']['observation_id'],
            ip=r['traits']['ip'], form=r['traits']['form'], style=r['traits']['styles'],
            price_basis=r['traits']['price']['basis'], price_band=r['traits']['price']['band'],
            price_value=r['traits']['price']['value'], sales_label=_sales_metric(r['card']),
            sales_value=_yipin(r['card']), title=r['card'].get('title') or '') for r in records]
        validation = verify_market_rows(project, validation_rows)
        report['independent_validation'] = validation
        if validation.get('status') == 'failed':
            raise ValueError('独立统计引擎核对未通过，保留原数据，报告待检查。')
        report['title_clusters'] = [dict(row, key=row.get('id'),
            listing_count=row.get('count'), label=' / '.join(row.get('top_terms', [])[:3]) or '标题词群',
            source_samples=[dict(example, run_id=query._cards[example['observation_id']]['run_id'])
                for example in row.get('examples', []) if example.get('observation_id') in query._cards
                and query._cards[example['observation_id']]['shop_id'] == example.get('shop_id')])
            for row in (validation.get('title_clusters') or {}).get('clusters', [])]
    else:
        report['independent_validation'] = {'status': 'not_run', 'message': '独立分析环境未指定。'}
        report['title_clusters'] = []
    report['sources'] = dict(snapshot=deepcopy(query._snapshot), query_ids=['competitor_shops','runs','observations','image_assets'],
        run_ids=[r['reference_run_id'] for r in shop_rows if r['reference_run_id']],
        observation_ids=[r['card']['observation_id'] for r in records],
        statistical_unit='one_original_card_in_latest_complete_run_per_registered_identity')
    daily_run_ids = {rid for row in report['daily_trend'] for rid in row['source_run_ids'] + row['baseline_run_ids']}
    report['daily_sources'] = dict(snapshot=deepcopy(query._snapshot), query_ids=['runs','observations'],
        run_ids=sorted(daily_run_ids), observation_ids=[card['observation_id'] for card in query._cards.values() if card['run_id'] in daily_run_ids],
        statistical_unit='complete_original_cards_per_registered_identity_and_observed_date')
    report['insights'] = _insights(report)
    report['summary'] = report['insights'][0]['detail']
    first_action = dict(label='核对增长候选', message='对观察范围内全部店铺，比较今天与昨天的增长并给我值得跟踪的原卡及证据。')
    if report['coverage']['stale_shop_count']:
        first_action = dict(label=f"补齐今日{report['coverage']['stale_shop_count']}个入口", message='按已授权观察范围核对今天尚缺完整记录的店铺，先准备这些具体入口的采集确认清单。')
    elif not report['growth_groups'][0]['baseline_complete_shop_count']:
        first_action = dict(label='准备每日更新计划', message='为当前已授权观察范围准备每日采集计划，先让我确认时间和具体店铺清单，以便明天可按同入口比较。')
    report['next_actions'] = [first_action,
        dict(label='看各店销量前5', message='列出观察范围内每家店铺各自销量前5的商品，显示完整名单和图表。'),
        dict(label='比较款式与价格', message='对观察范围内全部店铺分析作品IP、商品形态与价格交叉，给我选品建议和证据。')]
    return report
