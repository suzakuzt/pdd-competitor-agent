"""Read-only, full-scope descriptive evidence over reviewed original cards.

This is a local aggregation engine, not a sales estimator or a forecasting
model.  It never writes, collects, calls a model, or merges original cards.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import math
import re
from statistics import median

from .agent_insights import _clock, _safe_pair_rows
from .history import _complete, _goods_id, _run_time
from .warehouse_focus import _comparison, _day, _pairs, _yipin


REPORT_VERSION = 'market_evidence_v1'
MAX_SHOPS, MAX_ROWS, MAX_REFS = 300, 20, 20
# Literal title aliases only.  Unlisted works and character-only titles stay
# unknown; no inference of visual style, licensing or the customer's tastes.
IP_DICTIONARY = (
    ('genshin', '原神', 'game', ('原神',)),
    ('star_rail', '崩坏：星穹铁道', 'game', ('星穹铁道', '崩铁')),
    ('honkai3', '崩坏3', 'game', ('崩坏3', '崩坏三')),
    ('arknights', '明日方舟', 'game', ('明日方舟',)),
    ('love_deepspace', '恋与深空', 'game', ('恋与深空',)),
    ('light_night', '光与夜之恋', 'game', ('光与夜之恋',)),
    ('tears_themis', '未定事件簿', 'game', ('未定事件簿',)),
    ('identity_v', '第五人格', 'game', ('第五人格',)),
    ('honor_kings', '王者荣耀', 'game', ('王者荣耀',)),
    ('wuthering_waves', '鸣潮', 'game', ('鸣潮',)),
    ('onmyoji', '阴阳师', 'game', ('阴阳师',)),
    ('ensemble_stars', '偶像梦幻祭', 'game', ('偶像梦幻祭',)),
    ('touken', '刀剑乱舞', 'game', ('刀剑乱舞',)),
    ('demon_slayer', '鬼灭之刃', 'anime_manga', ('鬼灭之刃', '鬼灭')),
    ('jujutsu', '咒术回战', 'anime_manga', ('咒术回战',)),
    ('haikyu', '排球少年', 'anime_manga', ('排球少年',)),
    ('bungo', '文豪野犬', 'anime_manga', ('文豪野犬',)),
    ('conan', '名侦探柯南', 'anime_manga', ('名侦探柯南',)),
    ('spy_family', '间谍过家家', 'anime_manga', ('间谍过家家',)),
    ('natsume', '夏目友人帐', 'anime_manga', ('夏目友人帐',)),
    ('frieren', '葬送的芙莉莲', 'anime_manga', ('葬送的芙莉莲',)),
    ('gintama', '银魂', 'anime_manga', ('银魂',)),
    ('one_piece', '海贼王', 'anime_manga', ('海贼王',)),
    ('naruto', '火影忍者', 'anime_manga', ('火影忍者',)),
    ('attack_titan', '进击的巨人', 'anime_manga', ('进击的巨人',)),
    ('hanako', '地缚少年花子君', 'anime_manga', ('地缚少年花子君',)),
    ('sword_art', '刀剑神域', 'anime_manga', ('刀剑神域',)),
    ('wangbu', '忘川风华录', 'game', ('忘川风华录',)),
    ('modao', '魔道祖师', 'novel_adaptation', ('魔道祖师',)),
    ('tianguan', '天官赐福', 'novel_adaptation', ('天官赐福',)),
    ('link_click', '时光代理人', 'animation', ('时光代理人',)),
    ('fox_spirit', '狐妖小红娘', 'animation', ('狐妖小红娘',)),
    ('you_shou', '有兽焉', 'comic_animation', ('有兽焉',)),
    ('feiren', '非人哉', 'comic_animation', ('非人哉',)),
    ('luoxiaohei', '罗小黑战记', 'animation', ('罗小黑战记',)),
    ('jianlai', '剑来', 'novel_adaptation', ('剑来',)),
    ('daomu', '盗墓笔记', 'novel', ('盗墓笔记',)),
)
FORM_DICTIONARY = (
    ('badge', '徽章/吧唧', ('徽章', '吧唧', '马口铁')),
    ('acrylic_stand', '立牌', ('立牌', '站牌')),
    ('keychain', '钥匙扣/挂件', ('钥匙扣', '挂件', '吊坠', '挂链')),
    ('paper_card', '纸品/卡片', ('小卡', '纸片', '拍立得', '明信片', '卡牌', '色纸')),
    ('sticker', '贴纸', ('贴纸', '痛贴')),
    ('plush', '毛绒/玩偶', ('毛绒', '玩偶', '棉花娃娃', '公仔')),
    ('figure', '手办/模型', ('手办', '模型', '盲盒')),
    ('bag', '包袋', ('痛包', '帆布包', '背包', '手提包', '零钱包')),
    ('accessory', '饰品', ('项链', '耳环', '耳钉', '戒指', '手链', '发夹', '胸针')),
    ('stationery', '文具', ('笔记本', '便签', '书签', '文件夹', '笔袋')),
    ('poster', '海报/挂画', ('海报', '挂画', '壁画')),
    ('clothes', '服饰', ('T恤', '卫衣', '衬衫', '披风', '袜子')),
)
STYLE_DICTIONARY = (
    ('cute', '可爱', ('可爱', '萌系', 'Q版', 'q版')),
    ('minimal', '简约', ('简约', '极简')),
    ('vintage', '复古', ('复古',)),
    ('chinese', '国风/古风', ('国风', '古风')),
    ('dark', '暗黑', ('暗黑', '黑暗系')),
    ('sweet', '甜美', ('甜美', '甜酷')),
    ('cool', '酷/帅气', ('酷炫', '帅气')),
    ('healing', '治愈', ('治愈',)),
    ('pixel', '像素', ('像素',)),
    ('chibi', '手绘', ('手绘',)),
)
IP_LABELS = {key: (label, kind) for key, label, kind, aliases in IP_DICTIONARY}
IP_LABELS.update(unknown=('标题未识别IP', 'unknown'), multi=('标题含多IP', 'multi'))
FORM_LABELS = {key: label for key, label, aliases in FORM_DICTIONARY}
FORM_LABELS.update(unknown='标题未识别形态', multi='标题含多形态')
STYLE_LABELS = {key: label for key, label, aliases in STYLE_DICTIONARY}
STYLE_LABELS['unknown'] = '标题未声明风格'
PRICE_BANDS = {'le10': '展示价≤10元', '10to30': '展示价>10且≤30元', 'gt30': '展示价>30元', 'unknown': '价格不可数值比较'}
PRICE_BASIS = {'plain_display': '普通展示价', 'coupon_display': '显式券后展示价',
               'range_or_mixed': '区间或混合价格', 'unknown': '未知价格'}
LIMITATIONS = [
    '范围是所选店铺已采原卡，不代表整个市场；原卡/陈列记录不是唯一商品、需求量或SKU。',
    'IP、形态及风格只按标题明确词识别，未知和多IP保留；游戏IP独立标注。风格标签不是图像识别或客户偏好证据。',
    '展示价是前台标价，普通与券后基准分别统计；区间、混包、缺价不猜。预设价档不是客户接受价、需求弹性或同规格成交价。',
    '各IP或全范围价格统计仍可能混形态；决策必须核对同IP、同形态、同价格基准的交叉行与规格。',
    '累计已拼/已抢只作逐原卡分布，不跨卡相加称市场销量或销售额；陈列集中度不是销售份额。',
    '增长按今天对昨日/前日的完整轮全量合法配对；可靠商品ID与同标题同原图线索分开，线索不能确认同SKU。',
    '增长原卡比例及中位差值是所采记录的展示变化，不是市场需求总增量；负数重置、缺日、身份冲突和缺指标不补零。',
    '价格与陈列、短期增长不能独立证明商业价值；利润还需用户成本、费用、供货/权利/规格核验和真实试卖。',
    '预测准入是本项目工程政策，不是统计保证；本轮没有拟合模型或滚动回测，不输出预测值。',
]


def _safe_text(value, limit=120):
    if type(value) is not str:
        return ''
    value = re.sub(r'https?://\S+|[A-Za-z]:[\\/]\S+|(?:\\\\|//)[^\s，；]+|data:\S+', '（来源留本机）', value)
    value = re.sub(r'[\x00-\x1f]', '', value)
    return value[:limit]


def _identifier(value):
    return value if type(value) is str and re.fullmatch(r'[A-Za-z0-9_:-]{1,160}', value) else None


def _finite(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _timestamp(value):
    try:
        return _clock(value).isoformat() if type(value) is str else None
    except ValueError:
        return None


def _quantile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    result = ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * (position - lower)
    return round(result, 6)


def _distribution(values):
    return dict(count=len(values), minimum=min(values) if values else None,
                p25=_quantile(values, .25), median=_quantile(values, .5),
                p75=_quantile(values, .75), maximum=max(values) if values else None)


def parse_display_price(raw):
    """Accept one explicit scalar only; never infer a per-item pack price."""
    if raw is None or raw == '':
        return dict(value=None, basis='unknown', band='unknown', reason='missing')
    if type(raw) is not str or len(raw) > 160:
        return dict(value=None, basis='unknown', band='unknown', reason='unsupported')
    cleaned = raw.strip()
    match = re.fullmatch(r'(?P<coupon>券后)?\s*[¥￥]?\s*(?P<number>\d{1,9}(?:\.\d{1,2})?)\s*元?', cleaned)
    if not match:
        return dict(value=None, basis='range_or_mixed', band='unknown', reason='not_single_scalar')
    try:
        value = Decimal(match['number'])
    except InvalidOperation:
        return dict(value=None, basis='unknown', band='unknown', reason='invalid')
    if not value.is_finite() or value < 0:
        return dict(value=None, basis='unknown', band='unknown', reason='invalid')
    return dict(value=float(value), basis='coupon_display' if match['coupon'] else 'plain_display',
                band='le10' if value <= 10 else '10to30' if value <= 30 else 'gt30', reason='explicit_scalar')


def _classify(card):
    title = card.get('title') if type(card.get('title')) is str else ''
    ips = [key for key, label, kind, aliases in IP_DICTIONARY if any(alias in title for alias in aliases)]
    forms = [key for key, label, aliases in FORM_DICTIONARY if any(alias in title for alias in aliases)]
    styles = [key for key, label, aliases in STYLE_DICTIONARY if any(alias in title for alias in aliases)]
    return dict(ip=ips[0] if len(ips) == 1 else 'multi' if ips else 'unknown',
                form=forms[0] if len(forms) == 1 else 'multi' if forms else 'unknown',
                styles=styles or ['unknown'], price=parse_display_price(card.get('price_raw')))


def _filter_key(value, dimension):
    labels = IP_LABELS if dimension == 'ip' else FORM_LABELS
    if value in (None, ''):
        return None
    if type(value) is not str:
        raise ValueError(f'{dimension} requires a canonical key or exact label')
    if value in labels:
        return value
    keys = [key for key, item in labels.items() if (item[0] if dimension == 'ip' else item) == value]
    if len(keys) != 1:
        raise ValueError(f'Unknown {dimension} filter; use the reported canonical key or exact label')
    return keys[0]


def _reference(card, run):
    return dict(shop_id=card['shop_id'], run_id=run['run_id'], observation_id=card['observation_id'],
                observed_date=_day(run).isoformat())


def _price_stats(records):
    result = {}
    for basis in ('plain_display', 'coupon_display'):
        selected = [item for item in records if item['traits']['price']['basis'] == basis]
        by_shop = defaultdict(list)
        for item in selected:
            by_shop[item['card']['shop_id']].append(item['traits']['price']['value'])
        stats = _distribution([item['traits']['price']['value'] for item in selected])
        medians = [dict(shop_id=sid, listing_count=len(values), median=_quantile(values, .5))
                   for sid, values in sorted(by_shop.items())]
        result[basis] = dict(**stats, shop_count=len(by_shop),
            median_shop_price=_quantile([row['median'] for row in medians], .5),
            shop_price_medians=medians[:MAX_ROWS], omitted_shop_count=max(0, len(medians) - MAX_ROWS))
    return result


def _group_row(key, label, records, *, kind=None):
    shops = Counter(item['card']['shop_id'] for item in records)
    prices = [item['traits']['price']['value'] for item in records]
    sales = [_yipin(item['card']) for item in records]
    samples = sorted(records, key=lambda item: (item['card']['shop_id'], item['card']['observation_id']))[:3]
    result = dict(key=key, label=label, listing_count=len(records), shop_count=len(shops),
        top_shop_display_share=round(max(shops.values()) / len(records), 6) if records else None,
        known_price_count=sum(value is not None for value in prices),
        unknown_price_count=sum(value is None for value in prices), price_stats=_price_stats(records),
        display_count_distribution=_distribution([value for value in sales if value is not None]),
        unknown_display_count=sum(value is None for value in sales),
        source_samples=[_reference(item['card'], item['run']) for item in samples])
    if kind is not None:
        result['ip_kind'] = kind
    return result


def _limited(rows):
    ordered = sorted(rows, key=lambda row: (-row.get('growth_listing_count', row['listing_count']),
                                           -row['listing_count'], row['key']))
    # Explicit unknown/multiple title buckets survive bounded display even
    # when the dictionary contains many recognized works.
    reserved = [row for row in ordered if row['key'] in ('unknown', 'multi')]
    shown = [row for row in ordered if row not in reserved][:MAX_ROWS - len(reserved)] + reserved
    shown.sort(key=lambda row: (-row.get('growth_listing_count', row['listing_count']), -row['listing_count'], row['key']))
    return shown, dict(total_group_count=len(rows), shown_group_count=min(MAX_ROWS, len(rows)),
        omitted_group_count=max(0, len(rows) - MAX_ROWS), all_records_computed=True)


def _descriptive(records, *, full=False):
    groups = {key: defaultdict(list) for key in ('ip', 'form', 'style', 'price', 'intersection')}
    for item in records:
        traits = item['traits']
        for dimension in ('ip', 'form'):
            groups[dimension][traits[dimension]].append(item)
        for style in traits['styles']:
            groups['style'][style].append(item)
        price_key = traits['price']['basis'] + ':' + traits['price']['band']
        groups['price'][price_key].append(item)
        groups['intersection'][(traits['ip'], traits['form'], traits['price']['basis'], traits['price']['band'])].append(item)
    result, meta = {}, {}
    for dimension, members in groups.items():
        rows = []
        for key, selected in members.items():
            if dimension == 'ip':
                row = _group_row(key, IP_LABELS[key][0], selected, kind=IP_LABELS[key][1])
            elif dimension == 'form':
                row = _group_row(key, FORM_LABELS[key], selected)
            elif dimension == 'style':
                row = _group_row(key, STYLE_LABELS[key], selected)
                row['evidence_basis'] = 'explicit_title_terms'
            elif dimension == 'price':
                basis, band = key.split(':')
                row = _group_row(key, PRICE_BASIS[basis] + ' · ' + PRICE_BANDS[band], selected)
                row.update(price_basis=basis, price_band=band)
            else:
                ip, form, basis, band = key
                row = _group_row(':'.join(key), ' · '.join((IP_LABELS[ip][0], FORM_LABELS[form], PRICE_BASIS[basis], PRICE_BANDS[band])), selected)
                row.update(ip_key=ip, ip_label=IP_LABELS[ip][0], ip_kind=IP_LABELS[ip][1],
                           form_key=form, form_label=FORM_LABELS[form], price_basis=basis, price_band=band)
            rows.append(row)
        shown, coverage = _limited(rows)
        if full:
            shown = sorted(rows, key=lambda row: (-row['listing_count'], row['key']))
            coverage.update(shown_group_count=len(rows), omitted_group_count=0)
        result[dimension + '_rows'], meta[dimension] = shown, coverage
    return result, meta


def _growth_summary(records):
    comparable = [item for item in records if item['match']['status'] in ('comparable', 'zero_baseline')]
    growth = [item for item in comparable if item['match']['delta'] > 0]
    return dict(listing_count=len(records), comparable_listing_count=len(comparable),
        growth_listing_count=len(growth), rapid_listing_count=sum(item['match']['rapid_growth'] for item in growth),
        growth_share=round(len(growth) / len(comparable), 6) if comparable else None,
        zero_baseline_count=sum(item['match']['status'] == 'zero_baseline' for item in comparable),
        median_delta=_quantile([item['match']['delta'] for item in comparable], .5),
        median_growth_rate=_quantile([item['match']['growth_rate'] for item in comparable
                                    if item['match']['growth_rate'] is not None], .5),
        uncomparable_listing_count=len(records) - len(comparable),
        gaps=dict(Counter(item['match']['status'] for item in records
                          if item['match']['status'] not in ('comparable', 'zero_baseline'))),
        shop_count=len({item['card']['shop_id'] for item in records}),
        comparable_shop_count=len({item['card']['shop_id'] for item in comparable}),
        growth_shop_count=len({item['card']['shop_id'] for item in growth}))


def _growth_row(key, label, records):
    row = dict(key=key, label=label, **_growth_summary(records))
    row['median_population'] = 'all_comparable_original_cards_including_zero_change'
    for channel, basis in (('confirmed', 'confirmed_goods_id'), ('provisional', 'provisional_title_image')):
        row[channel] = _growth_summary([item for item in records if item['match']['match_basis'] == basis])
    matched = [item for item in records if item['match']['delta'] is not None]
    samples = sorted(matched, key=lambda item: (-item['match']['delta'], item['card']['observation_id']))[:3]
    row['source_samples'] = [dict(**_reference(item['card'], item['run']),
        previous_observation_id=item['match']['baseline_observation_id'],
        previous_run_id=item['match']['baseline_run_id'], basis=item['match']['match_basis'],
        previous_value=item['match']['baseline_value'], current_value=_yipin(item['card']),
        delta=item['match']['delta'], growth_rate=item['match']['growth_rate']) for item in samples]
    return row


def _growth_groups(scope, by_shop, by_run, classifications, clock, selected, *, full=False):
    today = clock.date()
    result = []
    for key, days in (('yesterday', 1), ('day_before', 2)):
        baseline_day = (today - timedelta(days=days)).isoformat()
        records, statuses, complete_shops, baseline_shops = [], Counter(), 0, 0
        for sid in scope:
            daily, on_day = by_shop[sid]['daily'], by_shop[sid]['on_day']
            current, baseline = daily.get(today.isoformat()), daily.get(baseline_day)
            complete_shops += bool(current)
            baseline_shops += bool(current and baseline)
            if not current:
                statuses['missing_today'] += 1
                continue
            current_rows = by_run[current['run_id']]
            if baseline:
                old_rows = by_run[baseline['run_id']]
                pairs = _pairs(_safe_pair_rows(current_rows), _safe_pair_rows(old_rows))
                statuses['available'] += 1
                unavailable = None
            else:
                pairs = {}
                unavailable = 'partial_baseline' if any(not _complete(run) for run in on_day.get(baseline_day, [])) else 'missing_baseline'
                statuses[unavailable] += 1
            for card in current_rows:
                traits = classifications[card['observation_id']]
                if not selected(traits):
                    continue
                match = _comparison(card, current, baseline, pairs.get(card['observation_id']), baseline_day, unavailable)
                records.append(dict(card=card, run=current, traits=traits, match=match))
        row = _growth_row(key, '所选原卡展示变化', records)
        row.update(from_date=baseline_day, to_date=today.isoformat(),
            all_records_computed=True, sampled=False, scope_shop_count=len(scope),
            today_complete_shop_count=complete_shops, baseline_complete_shop_count=baseline_shops,
            shop_states=dict(statuses))
        members = {dimension: defaultdict(list) for dimension in ('ip', 'form', 'style', 'intersection')}
        for item in records:
            traits = item['traits']
            for dimension in ('ip', 'form'):
                members[dimension][traits[dimension]].append(item)
            for style in traits['styles']:
                members['style'][style].append(item)
            members['intersection'][(traits['ip'], traits['form'], traits['price']['basis'], traits['price']['band'])].append(item)
        meta = {}
        for dimension, groups in members.items():
            rows = []
            for group, items in groups.items():
                if dimension == 'intersection':
                    ip, form, basis, band = group
                    record = _growth_row(':'.join(group), ' · '.join((IP_LABELS[ip][0], FORM_LABELS[form], PRICE_BASIS[basis], PRICE_BANDS[band])), items)
                    record.update(ip_key=ip, form_key=form, price_basis=basis, price_band=band)
                else:
                    label = IP_LABELS[group][0] if dimension == 'ip' else FORM_LABELS[group] if dimension == 'form' else STYLE_LABELS[group]
                    record = _growth_row(group, label, items)
                rows.append(record)
            shown, coverage = _limited(rows)
            if full:
                shown = sorted(rows, key=lambda row: (-row['growth_listing_count'], -row['listing_count'], row['key']))
                coverage.update(shown_group_count=len(rows), omitted_group_count=0)
            row[dimension + '_rows'], meta[dimension] = shown, coverage
        row['group_coverage'] = meta
        result.append(row)
    return result


def _forecast(scope, by_shop, by_run, clock):
    """Inspect continuity and reliable identity; no fit/backtest is performed."""
    rows = []
    qualified_series = 0
    for sid in scope:
        daily = by_shop[sid]['daily']
        day, consecutive = clock.date(), []
        while day.isoformat() in daily:
            consecutive.append(daily[day.isoformat()])
            day -= timedelta(days=1)
        runs = list(reversed(consecutive))
        current = by_run[runs[-1]['run_id']] if runs else []
        counts = Counter(_goods_id(card) for card in current if _goods_id(card))
        reliable = {goods for card in current if (goods := _goods_id(card)) and counts[goods] == 1
                    and card.get('identity_status') == 'unique_goods_id' and _yipin(card) is not None}
        eligible = set(reliable)
        for previous, new in zip(runs, runs[1:]):
            if not eligible:
                break
            old_rows, new_rows = by_run[previous['run_id']], by_run[new['run_id']]
            pairs = _pairs(_safe_pair_rows(new_rows), _safe_pair_rows(old_rows))
            safe = set()
            for card in new_rows:
                match = _comparison(card, new, previous, pairs[card['observation_id']], _day(previous).isoformat(), None)
                if match['match_basis'] == 'confirmed_goods_id' and match['status'] in ('comparable', 'zero_baseline'):
                    safe.add(_goods_id(card))
            eligible.intersection_update(safe)
        eligible_count = len(eligible) if len(runs) >= 50 else 0
        qualified_series += eligible_count
        rows.append(dict(shop_id=sid, continuous_complete_days=len(runs),
            latest_reliable_display_listing_count=len(reliable),
            identity_qualified_series_count=eligible_count))
    values = [row['continuous_complete_days'] for row in rows]
    history_met = bool(rows) and all(value >= 50 for value in values)
    reliable_current = sum(row['latest_reliable_display_listing_count'] for row in rows)
    identity_met = qualified_series > 0
    return dict(status='insufficient_data' if not (history_met and identity_met) else 'not_run',
        prediction_generated=False, readiness=dict(
            identity='reliable_current_identity_available' if reliable_current else 'insufficient_reliable_identity',
            data_history='minimum_history_met' if history_met else 'insufficient_continuous_history',
            backtest='not_run', fitted_model='not_run'),
        engineering_policy=dict(training_increment_days=28, horizon_days=7,
            required_nonoverlapping_backtest_windows=3, required_increment_days=49,
            required_cumulative_points=50, guarantee=False),
        continuous_complete_days_min=min(values) if values else 0,
        continuous_complete_days_max=max(values) if values else 0,
        shops_with_50_continuous_points=sum(value >= 50 for value in values),
        reliable_current_listing_count=reliable_current,
        identity_qualified_series_count=qualified_series, completed_backtest_windows=0,
        shop_history=rows[:MAX_ROWS], omitted_shop_count=max(0, len(rows) - MAX_ROWS),
        requirements=[
            '同店唯一可靠商品ID、精确展示指标、有序时间；连续完整日，负数重置与缺日不补零。',
            '示例7日预测先有28有效增量日训练和3×7非重叠滚动回测；至少49增量日/50累计点。',
            '样本覆盖、朴素基线、误差与泄漏检查通过后另行拟合；当前未运行回测和预测模型。',
            'StatsForecast/MLForecast可在隔离环境后续比较，当前不安装；门槛不是准确率保证。'])


def build_market_evidence(query, shops, now=None, *, ip=None, form=None, full=False):
    """Aggregate up to 300 explicitly authorized catalogue shops, read-only.

    A catalogue member without observed runs remains a data gap.  A wrong
    existing name/id pair is rejected rather than silently selecting a shop.
    """
    if type(shops) is not list or not 1 <= len(shops) <= MAX_SHOPS:
        raise ValueError('shops must contain 1 to 300 explicit catalogue rows')
    scope = {}
    for row in shops:
        if type(row) is not dict or type(row.get('shop_id')) is not str or not _identifier(row['shop_id']):
            raise ValueError('A catalogue row requires an exact shop_id')
        sid, name = row['shop_id'], row.get('shop_name')
        if type(name) is not str or not name.strip() or len(name) > 256 or sid in scope:
            raise ValueError('A catalogue row requires a unique id and explicit shop_name')
        known = query._shops.get(sid)
        if known and known['shop_name'] != name:
            raise ValueError('Catalogue name conflicts with reviewed shop identity')
        scope[sid] = name
    clock = _clock(now)
    ip_key, form_key = _filter_key(ip, 'ip'), _filter_key(form, 'form')
    def selected(traits):
        return (ip_key is None or traits['ip'] == ip_key) and (form_key is None or traits['form'] == form_key)
    by_shop = {sid: dict(runs=[], daily={}, on_day={}, reference=None) for sid in scope}
    by_run = defaultdict(list)
    # Exactly one pass over each immutable source index, independent of shop
    # count.  Subsequent passes use only the selected per-run lists.
    for run in query._runs.values():
        sid = run['shop_id']
        if sid in scope and _run_time(run)[1] <= clock.timestamp():
            query._check_run(run['run_id'], sid)
            by_shop[sid]['runs'].append(run)
    for card in query._cards.values():
        if card['shop_id'] in scope and card['run_id'] in query._runs and _run_time(query._runs[card['run_id']])[1] <= clock.timestamp():
            query._check_card(card['observation_id'], card['shop_id'])
            by_run[card['run_id']].append(card)
    classifications, references, shop_rows, records = {}, {}, [], []
    for sid, data in by_shop.items():
        data['runs'].sort(key=lambda run: (-_run_time(run)[1], run['run_id']))
        for run in data['runs']:
            date = _day(run).isoformat()
            data['on_day'].setdefault(date, []).append(run)
            if _complete(run):
                data['daily'].setdefault(date, run)
                if data['reference'] is None:
                    data['reference'] = run
        reference = data['reference']
        reference_cards = by_run[reference['run_id']] if reference else []
        for card in reference_cards:
            traits = classifications.setdefault(card['observation_id'], _classify(card))
            if selected(traits):
                records.append(dict(card=card, run=reference, traits=traits))
        references[sid] = reference
        shop_rows.append(dict(shop_id=sid, shop_name=_safe_text(scope[sid]),
            reference_run_id=reference['run_id'] if reference else None,
            reference_date=_day(reference).isoformat() if reference else None,
            listing_count=len(reference_cards), today_complete=clock.date().isoformat() in data['daily'],
            latest_partial=bool(data['runs'] and not _complete(data['runs'][0])),
            state='latest_complete' if reference else 'no_complete_run'))
    descriptive, group_coverage = _descriptive(records, full=full)
    growth = _growth_groups(scope, by_shop, by_run, classifications, clock, selected, full=full)
    refs = {}
    for rows in descriptive.values():
        for row in rows:
            for ref in row['source_samples']:
                refs.setdefault(ref['observation_id'], ref)
    for group in growth:
        for ref in group['source_samples']:
            refs.setdefault(ref['observation_id'], ref)
    report = dict(report_version=REPORT_VERSION, as_of=clock.isoformat(),
        scope=dict(label='所选店铺原卡范围', shop_count=len(scope),
            shops=[dict(shop_id=sid, shop_name=_safe_text(name)) for sid, name in scope.items()],
            filters=dict(ip=ip_key, form=form_key)),
        coverage=dict(source='reviewed_original_cards', snapshot_id=_identifier(query._snapshot.get('id')),
            snapshot_generated_at=_timestamp(query._snapshot.get('generated_at')), sampling='all_selected_complete_run_cards',
            all_records_computed=True, sampled=False, authorized_shop_count=len(scope),
            complete_shop_count=sum(reference is not None for reference in references.values()),
            today_complete_shop_count=sum(row['today_complete'] for row in shop_rows),
            stale_shop_count=sum(row['reference_date'] is not None and not row['today_complete'] for row in shop_rows),
            missing_complete_shop_count=sum(reference is None for reference in references.values()),
            latest_complete_listing_count=sum(row['listing_count'] for row in shop_rows),
            selected_listing_count=len(records), reference_dates=dict(Counter(row['reference_date'] for row in shop_rows if row['reference_date'])),
            unknown_ip_count=sum(item['traits']['ip'] == 'unknown' for item in records),
            multi_ip_count=sum(item['traits']['ip'] == 'multi' for item in records),
            unknown_form_count=sum(item['traits']['form'] == 'unknown' for item in records),
            multi_form_count=sum(item['traits']['form'] == 'multi' for item in records),
            title_style_unknown_count=sum(item['traits']['styles'] == ['unknown'] for item in records),
            price_basis_counts=dict(Counter(item['traits']['price']['basis'] for item in records)),
            shop_rows=shop_rows if full else shop_rows[:MAX_ROWS], omitted_shop_count=0 if full else max(0, len(shop_rows) - MAX_ROWS),
            group_coverage=group_coverage),
        methods=dict(ip='versioned_literal_title_dictionary_v1', form='literal_title_dictionary_v1',
            style='explicit_title_terms_nonexclusive', price='strict_single_scalar_separate_plain_coupon',
            quantiles='linear_interpolation_at_(n-1)*p', growth='original_warehouse_pairs_comparison_all_cards',
            sales='exact_public_yipin_qiang_distribution_not_sum', concentration='original_listing_count_share'),
        **descriptive, growth_groups=growth, forecast=_forecast(scope, by_shop, by_run, clock),
        limitations=LIMITATIONS[:], source_refs=list(refs.values())[:MAX_REFS])
    return report


def _model_ref(ref):
    if type(ref) is not dict:
        return {}
    result = {key: _identifier(ref.get(key)) for key in ('shop_id', 'run_id', 'previous_run_id') if _identifier(ref.get(key))}
    for key in ('observation_id', 'previous_observation_id'):
        value = ref.get(key)
        if type(value) is int and 0 < value < 2**53:
            result[key] = value
    for key in ('previous_value', 'current_value', 'delta', 'growth_rate'):
        value = _finite(ref.get(key))
        if value is not None:
            result[key] = value
    if ref.get('basis') in ('confirmed_goods_id', 'provisional_title_image'):
        result['basis'] = ref['basis']
    if type(ref.get('observed_date')) is str and re.fullmatch(r'\d{4}-\d{2}-\d{2}', ref['observed_date']):
        result['observed_date'] = ref['observed_date']
    return result


def _model_stats(stats):
    return {key: _finite(stats.get(key)) for key in ('count', 'minimum', 'p25', 'median', 'p75', 'maximum',
                                                     'shop_count', 'median_shop_price', 'omitted_shop_count')}


def _model_summary(row):
    numeric = ('listing_count', 'shop_count', 'top_shop_display_share', 'known_price_count', 'unknown_price_count',
        'unknown_display_count', 'comparable_listing_count', 'growth_listing_count', 'rapid_listing_count',
        'growth_share', 'zero_baseline_count', 'median_delta', 'median_growth_rate', 'uncomparable_listing_count',
        'comparable_shop_count', 'growth_shop_count')
    result = {key: _finite(row.get(key)) for key in numeric if key in row}
    known_gaps = ('unmatched', 'ambiguous_identity', 'identity_conflict', 'time_unverified', 'sales_not_comparable',
                  'negative_anomaly', 'missing_baseline', 'partial_baseline')
    result['gaps'] = {key: _finite(value) for key, value in (row.get('gaps') or {}).items() if key in known_gaps}
    return result


def _model_row(row):
    if type(row) is not dict:
        return {}
    result = _model_summary(row)
    for key in ('key', 'label', 'ip_kind', 'ip_key', 'ip_label', 'form_key', 'form_label', 'price_basis', 'price_band', 'evidence_basis', 'median_population'):
        if key in row:
            result[key] = _safe_text(row[key], 180)
    result['price_stats'] = {basis: _model_stats(stats) for basis, stats in (row.get('price_stats') or {}).items()
                             if basis in ('plain_display', 'coupon_display') and type(stats) is dict and stats.get('count')}
    for channel in ('confirmed', 'provisional'):
        if type(row.get(channel)) is dict:
            summary = _model_summary(row[channel])
            result[channel] = {key: value for key, value in summary.items() if key in (
                'listing_count', 'comparable_listing_count', 'growth_listing_count', 'growth_share',
                'median_delta', 'median_growth_rate', 'growth_shop_count')}
    if type(row.get('display_count_distribution')) is dict:
        result['display_count_distribution'] = _model_stats(row['display_count_distribution'])
    result['source_samples'] = [_model_ref(ref) for ref in (row.get('source_samples') or [])[:1]]
    return result


def market_projection(report, dimension='overview'):
    """Explicit bounded model whitelist: no raw titles/prices, URLs or paths."""
    dimensions = ('ip', 'form', 'style', 'price', 'intersection')
    if dimension not in ('overview', 'growth', 'forecast', *dimensions):
        raise ValueError('Unknown market projection dimension')
    scope, coverage, forecast = report.get('scope') or {}, report.get('coverage') or {}, report.get('forecast') or {}
    result = dict(report_version=REPORT_VERSION, as_of=_safe_text(report.get('as_of'), 40),
        scope=dict(label=_safe_text(scope.get('label')), shop_count=_finite(scope.get('shop_count')),
            shop_names=[_safe_text(row.get('shop_name')) for row in (scope.get('shops') or [])[:MAX_ROWS]],
            omitted_shop_count=max(0, len(scope.get('shops') or []) - MAX_ROWS),
            filters={key: _safe_text(value) if value is not None else None for key, value in (scope.get('filters') or {}).items() if key in ('ip', 'form')}),
        coverage={key: _finite(coverage.get(key)) for key in ('authorized_shop_count', 'complete_shop_count',
            'today_complete_shop_count', 'stale_shop_count', 'missing_complete_shop_count', 'latest_complete_listing_count',
            'selected_listing_count', 'unknown_ip_count', 'multi_ip_count', 'unknown_form_count', 'multi_form_count', 'title_style_unknown_count')},
        methods={key: _safe_text(value) for key, value in (report.get('methods') or {}).items()
                 if key in ('ip', 'form', 'style', 'price', 'quantiles', 'growth', 'sales', 'concentration')},
        limitations=[_safe_text(value, 300) for value in LIMITATIONS],
        source_refs=[_model_ref(ref) for ref in (report.get('source_refs') or [])[:MAX_REFS]])
    result['coverage'].update(sampled=False, all_records_computed=True,
        reference_dates={key: _finite(value) for key, value in (coverage.get('reference_dates') or {}).items()
                         if type(key) is str and re.fullmatch(r'\d{4}-\d{2}-\d{2}', key)},
        price_basis_counts={key: _finite(value) for key, value in (coverage.get('price_basis_counts') or {}).items() if key in PRICE_BASIS},
        group_coverage={key: {field: _finite(row.get(field)) for field in ('total_group_count', 'shown_group_count', 'omitted_group_count')}
                        for key, row in (coverage.get('group_coverage') or {}).items() if key in ('ip', 'form', 'style', 'price', 'intersection') and type(row) is dict})
    result['dimension'] = dimension
    # Price has at most eight basis/band buckets. Always include their full
    # population so a truncated intersection table cannot erase a price tier.
    result['price_distribution'] = [{key: _model_row(row).get(key) for key in ('key', 'label', 'listing_count', 'shop_count', 'price_basis', 'price_band')}
                                    for row in (report.get('price_rows') or [])[:8]]
    for current in dimensions:
        limit = (5 if current == 'intersection' else 3) if dimension == 'overview' else MAX_ROWS if dimension == current else 0
        rows = report.get(current + '_rows') or []
        result[current + '_rows'] = [_model_row(row) for row in rows[:limit]]
        result['coverage']['group_coverage'].setdefault(current, {})['model_shown_group_count'] = min(len(rows), limit)
    result['growth_groups'] = []
    for group in (report.get('growth_groups') or [])[:2]:
        row = _model_row(group)
        row.update(from_date=_safe_text(group.get('from_date'), 10), to_date=_safe_text(group.get('to_date'), 10),
            sampled=False, all_records_computed=True,
            scope_shop_count=_finite(group.get('scope_shop_count')), today_complete_shop_count=_finite(group.get('today_complete_shop_count')),
            baseline_complete_shop_count=_finite(group.get('baseline_complete_shop_count')),
            shop_states={key: _finite(value) for key, value in (group.get('shop_states') or {}).items()
                         if key in ('missing_today', 'available', 'partial_baseline', 'missing_baseline')})
        for current in ('ip', 'form', 'style', 'intersection'):
            limit = 2 if dimension in ('overview', 'growth', current) else 0
            row[current + '_rows'] = [_model_row(item) for item in (group.get(current + '_rows') or [])[:limit]]
        result['growth_groups'].append(row)
    result['forecast'] = dict(status=forecast.get('status') if forecast.get('status') in ('insufficient_data', 'not_run') else 'not_run',
        prediction_generated=False, readiness={key: _safe_text(value, 70) for key, value in (forecast.get('readiness') or {}).items()
                                               if key in ('identity', 'data_history', 'backtest', 'fitted_model')},
        engineering_policy={key: value for key, value in (forecast.get('engineering_policy') or {}).items()
                            if key in ('training_increment_days', 'horizon_days', 'required_nonoverlapping_backtest_windows',
                                       'required_increment_days', 'required_cumulative_points', 'guarantee') and (type(value) is bool or _finite(value) is not None)},
        requirements=[_safe_text(value, 260) for value in (forecast.get('requirements') or [])[:4]])
    for key in ('continuous_complete_days_min', 'continuous_complete_days_max', 'shops_with_50_continuous_points',
                'reliable_current_listing_count', 'identity_qualified_series_count', 'completed_backtest_windows'):
        result['forecast'][key] = _finite(forecast.get(key))
    return result
