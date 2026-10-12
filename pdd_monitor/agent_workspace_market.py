"""Resolve an explicit market scope and present bounded, read-only evidence."""
from copy import deepcopy
import json
import math
import re

from .agent_workspace_data import _category
from .shop_management import SHOP_ID

DIMENSIONS = ('overview', 'sales', 'ip', 'form', 'style', 'price', 'intersection', 'growth', 'forecast')


def market_price_facts(report):
    """Exact full-report price buckets, never arithmetic over model samples."""
    totals = {basis: {band: 0 for band in ('le10', '10to30', 'gt30')}
              for basis in ('plain_display', 'coupon_display')}
    for row in report.get('price_rows', []):
        basis, band, count = row.get('price_basis'), row.get('price_band'), row.get('listing_count')
        if basis in totals and band in totals[basis] and type(count) is int and count >= 0:
            totals[basis][band] += count
    for row in totals.values():
        row.update(gt10=row['10to30'] + row['gt30'], le30=row['le10'] + row['10to30'])
    totals['combined_reference'] = {band: sum(totals[basis][band] for basis in ('plain_display', 'coupon_display'))
                                    for band in ('le10', '10to30', 'gt30', 'gt10', 'le30')}
    totals['combined_gt10_reference_count'] = totals['combined_reference']['gt10']
    totals['note'] = '仅对不同展示价基准的原卡数量计数；普通与券后价格分别统计，不是接受价、同规格成交价或销量。'
    return totals


def verified_market_summary(report):
    totals = market_price_facts(report)
    coverage, scope = report.get('coverage', {}), report.get('scope', {})
    label = report.get('scope_label') or scope.get('label') or '本次范围'
    count = scope.get('registered_identity_count', scope.get('shop_count', len(report.get('shop_rows', []))))
    answer = (f'已核对「{label}」{count}个登记店铺身份、{coverage.get("selected_listing_count", 0)}张所选原卡；'
              f'{coverage.get("today_complete_shop_count", 0)}个身份有今天完整记录，'
              f'{coverage.get("stale_shop_count", 0)}个沿用已标注日期的历史。')
    associations = len(scope.get('source_association_groups', []))
    if associations:
        answer += f'其中{associations}组来源关联仍待核实实际同店，不能据身份数认定独立商家数。'
    filters = scope.get('filters', {})
    if filters.get('ip') or filters.get('form'):
        answer += '价格统计沿用本次已选作品与形态范围，完整筛选条件见报告。'
    for basis, name in (('plain_display', '普通展示价'), ('coupon_display', '券后展示价')):
        row, stats = totals[basis], report.get('price_summary', {}).get(basis, {})
        answer += f'{name}≤10元{row["le10"]}条，>10元{row["gt10"]}条（其中>30元{row["gt30"]}条）。'
        numeric = []
        for key, title in (('mean', '均值'), ('median', '中位数')):
            value = stats.get(key)
            if type(value) in (int, float) and math.isfinite(value):
                numeric.append(f'{title}¥{value:.2f}')
        if numeric:
            answer += name + '、'.join(numeric) + '。'
    answer += (f'两种展示价基准中>10元的原卡数量合计{totals["combined_gt10_reference_count"]}条；'
               '两个价格基准分别统计，数量合计不代表客户接受价、同规格成交价或销量。完整图表与原卡已保留。')
    return answer


_PRICE_PREFIX = r'(?:价格上|价格方面|全范围|总体|本次范围内|其中|合计|两个基准合计|两种展示价|目前|\s|[:：])*'
_PRICE_BASIS = r'(?P<basis>显式券后(?:展示)?价?|券后(?:展示)?价?|普通(?:展示)?价?)'
_PRICE_COMPARISON = r'(?P<op>>|≤|<=|大于|超过|不超过)\s*(?P<threshold>10|30)(?:\.0+)?\s*元?'
_PRICE_COUNT = re.compile(r'^' + _PRICE_PREFIX + '(?:' + _PRICE_BASIS + ')?' + r'(?:展示价|价格|价档)?\s*' +
    _PRICE_COMPARISON + r'(?:\s*(?:且|并且)?\s*(?P<upper_op>≤|<=|不超过)\s*(?P<upper>30)(?:\.0+)?\s*元?)?' +
    r'\s*(?:的)?(?:原卡|记录|商品)?(?:有|共|合计|仅|只有|为|共计|计)?\s*(?P<count>\d+)\s*(?:条|张|款)')
_PRICE_STAT = re.compile(r'^' + _PRICE_PREFIX + _PRICE_BASIS +
    r'\s*(?P<stat>均价|均值|平均价|平均展示价|中位数|中位价|中位)\s*(?:为|是)?\s*(?:约)?[¥￥]?\s*(?P<value>\d+(?:\.\d+)?)\s*元?')


def market_price_claims_conflict(answer, report):
    """Check only unambiguous full-scope price claims against their exact field.

    Unrecognized subgroup, future/hypothetical and inherited-basis prose is
    left to interpretation; a number existing elsewhere is never evidence.
    """
    if type(answer) is not str:
        return False
    totals = market_price_facts(report)
    normalized = answer.replace('**', '').replace('`', '')
    for sentence in re.split(r'[。！？!?；;\n]', normalized):
        bases = set('coupon_display' if '券后' in found else 'plain_display'
                    for found in re.findall(r'显式券后(?:展示)?价?|券后(?:展示)?价?|普通(?:展示)?价?', sentence))
        for clause in re.split(r'[，,]', sentence):
            clause = clause.strip()
            match = _PRICE_COUNT.match(clause)
            if match:
                basis = ('coupon_display' if '券后' in match['basis'] else 'plain_display') if match['basis'] else 'combined_reference'
                # With one basis earlier in the same sentence, a bare follow-up
                # may inherit it. Do not reinterpret an ambiguous local claim.
                if not match['basis'] and len(bases) == 1:
                    continue
                greater = match['op'] in ('>', '大于', '超过')
                band = ('gt' if greater else 'le') + match['threshold']
                if match['upper_op']:
                    if not greater or match['threshold'] != '10':
                        continue
                    band = '10to30'
                if int(match['count']) != totals[basis][band]:
                    return True
            match = _PRICE_STAT.match(clause)
            if match:
                basis = 'coupon_display' if '券后' in match['basis'] else 'plain_display'
                field = 'median' if match['stat'].startswith('中位') else 'mean'
                expected = report.get('price_summary', {}).get(basis, {}).get(field)
                if type(expected) not in (int, float) or not math.isfinite(expected):
                    return True
                precision = len(match['value'].split('.')[1]) if '.' in match['value'] else 0
                if abs(float(match['value']) - expected) > .5 * 10 ** -precision + 1e-9:
                    return True
    return False


def resolve_market_scope(workspace, args, *, catalog=None):
    if type(args) is not dict or set(args) - {'category', 'shop_ids', 'dimension', 'ip', 'form', 'top_per_shop', 'growth_top_n', 'growth_rank_by'}:
        raise ValueError('市场分析条件无效。')
    if args.get('dimension', 'overview') not in DIMENSIONS:
        raise ValueError('请选择作品、商品形态、风格、价格、增长或预测分析。')
    from .agent_market_growth import validate_ranking
    validate_ranking(args.get('growth_top_n', 10), args.get('growth_rank_by', 'growth_rate'))
    top = args.get('top_per_shop', 5)
    if type(top) is not int or not 1 <= top <= 20:
        raise ValueError('每店商品数量须为1至20款。')
    if 'category' in args and 'shop_ids' in args:
        raise ValueError('市场范围请选择分类或具体店铺之一。')
    for key in ('ip', 'form'):
        if key in args and (type(args[key]) is not str or not args[key].strip() or len(args[key]) > 80):
            raise ValueError('请指定准确的作品或商品形态标签。')
    catalog = workspace.data._catalog() if catalog is None else catalog
    eligible = [row for row in catalog['shops'] if row['identity_verified'] and not row['is_deleted']]
    if 'category' in args:
        category = _category(args['category'], catalog['categories'])
        if category is None:
            raise ValueError('请选择实际分类，不默认分析全部店铺。')
        shops = [row for row in eligible if category in row['categories']]
        label = category['label']
    elif 'shop_ids' in args:
        ids = args['shop_ids']
        if (type(ids) is not list or not 1 <= len(ids) <= 300
                or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('请选择1至300家不重复的准确已核验店铺。')
        by_id = {row['shop_id']: row for row in eligible}
        if not set(ids) <= set(by_id):
            raise ValueError('部分店铺已删除或身份待核验，请重新确认研究范围。')
        shops = [by_id[sid] for sid in ids]
        label = '指定店铺'
    else:
        daily = getattr(workspace.service, 'daily', None)
        scope = daily.scope() if daily is not None else None
        if not scope or not scope.get('enabled') or not scope.get('shop_ids'):
            raise ValueError('请先告诉我研究的分类或准确店铺清单，不默认当前页面店铺。')
        by_id = {row['shop_id']: row for row in eligible}
        if not set(scope['shop_ids']) <= set(by_id):
            raise ValueError('观察店铺身份或目录已变化，请先重新核对范围。')
        shops = [by_id[sid] for sid in scope['shop_ids']]
        label = scope['category_label']
    if not shops or len(shops) > 300:
        raise ValueError('该范围暂无可分析店铺，或超过300家，请先确认范围。')
    return [{'shop_id': row['shop_id'], 'shop_name': row['shop_name']} for row in shops], label, catalog['management_revision']


def read_market_report(workspace, args, state):
    from .agent_market import market_projection
    from .agent_market_report import build_market_dashboard, annotate_scope_associations
    from .agent_workspace import reply, text, view
    implicit_scope = 'category' not in args and 'shop_ids' not in args
    daily = getattr(workspace.service, 'daily', None)
    initial_profile = daily.scope() if implicit_scope and daily is not None else None
    catalog = workspace.data._catalog()
    shops, label, revision = resolve_market_scope(workspace, args, catalog=catalog)
    query = workspace.service.query()
    report = build_market_dashboard(query, shops, ip=args.get('ip', ''), form=args.get('form', ''),
                                    top_per_shop=args.get('top_per_shop', 5), project=workspace.service.project,
                                    growth_top_n=args.get('growth_top_n', 10), growth_rank_by=args.get('growth_rank_by', 'growth_rate'))
    annotate_scope_associations(report, catalog, query)
    # The pure engine's facts must still belong to the source and scope read.
    if query._snapshot != workspace.service.query()._snapshot:
        raise ValueError('商品快照已更新，请重新核对市场分析。')
    if (shops, label, revision) != resolve_market_scope(workspace, args):
        raise ValueError('店铺身份或分类已更新，请重新核对研究范围。')
    if implicit_scope and initial_profile != workspace.service.daily.scope():
        raise ValueError('观察清单已更新，请重新核对研究范围。')
    report['scope_label'] = label
    report['scope']['label'] = label
    dimension = args.get('dimension', 'overview')
    report['requested_dimension'] = dimension
    data = market_projection(report, dimension='overview' if dimension == 'sales' else dimension)
    data['scope_label'] = text(label, 80)
    data['dimension'] = dimension
    data['report_version'] = report['report_version']
    data['price_band_totals'] = market_price_facts(report)
    data['verified_market_summary'] = verified_market_summary(report)
    data.update(growth_ranking_projection(report))
    data['price_summary_rule'] = '价格阈值数量直接引用price_band_totals，不自行加减抽样行；均值与中位数分别引用对应普通/券后基准，不能混用。'
    data['scope']['association_group_count'] = len(report['scope'].get('source_association_groups', []))
    data['scope']['registered_identity_count'] = report['scope'].get('registered_identity_count', len(shops))
    data['scope']['independent_merchant_count'] = report['scope'].get('independent_merchant_count')
    data['scope']['identity_note'] = '统计单位为已登记店铺身份；来源关联组尚待核实实际同店，不能称为同等数量的独立商家。'
    data['per_shop_sales'] = []
    shop_rows = report.get('shop_rows', [])
    for row in shop_rows[:50]:
        products = row.get('top_products', [])
        data['per_shop_sales'].append({
            'shop_id': row['shop_id'], 'shop_name': text(row['shop_name'], 200),
            'reference_date': text(row.get('reference_date'), 30),
            'listing_count': row.get('listing_count'), 'state': row.get('state'),
            'reported_product_count': len(products),
            'top_product_examples': [{key: text(item.get(key), 100) if key in ('title', 'sales_label', 'ip_label', 'form_label')
                                     else deepcopy(item.get(key))
                                     for key in ('observation_id', 'run_id', 'title', 'sales_value', 'sales_label',
                                                 'price_value', 'price_basis', 'ip_label', 'form_label')}
                                    for item in products[:2]],
            'omitted_product_detail_count': max(0, len(products) - 2)})
    while len(json.dumps(data['per_shop_sales'], ensure_ascii=False).encode('utf-8')) > 24000:
        detailed = next((row for row in reversed(data['per_shop_sales']) if row['top_product_examples']), None)
        if detailed is not None:
            detailed['top_product_examples'].pop()
            detailed['omitted_product_detail_count'] += 1
        else:
            data['per_shop_sales'].pop()
    data['sales_coverage'] = {
        'computed_shop_count': len(shop_rows), 'model_shown_shop_count': len(data['per_shop_sales']),
        'model_omitted_shop_count': len(shop_rows) - len(data['per_shop_sales']),
        'reported_product_count': sum(len(row.get('top_products', [])) for row in shop_rows),
        'top_per_shop': args.get('top_per_shop', 5), 'complete_report_available': True,
        'note': '完整各店结果已在本机报告呈现；这里只给部分明细供总结。省略明细不代表该店没数据。'}
    rows = []
    selections = [('ip', '作品/IP'), ('form', '商品形态'), ('price', '展示价档位'), ('style', '标题风格线索'), ('intersection', '作品×形态×价档')]
    for key, name in selections:
        if dimension not in ('overview', key):
            continue
        values = data.get(key + '_rows', [])
        for row in values[:3 if dimension == 'overview' else 20]:
            price_parts = []
            for basis, price_label in (('plain_display', '普通'), ('coupon_display', '券后')):
                median = row.get('price_stats', {}).get(basis, {}).get('median_shop_price')
                if median is not None:
                    price_parts.append(f'{price_label}店内中位再取中位 ¥{median:g}')
            price = '；'.join(price_parts) or '未形成同口径参考价'
            rows.append({'dimension': name, 'subject': row.get('label', ''),
                         'coverage': f"{row.get('listing_count', 0)}张原卡 · {row.get('shop_count', 0)}家店",
                         'price': price,
                         'basis': '前台陈列与展示价；同作品、形态及规格需另核对，不等于成交或偏好'})
    forecast = data.get('forecast', {})
    if dimension in ('overview', 'forecast'):
        readiness = '历史或商品身份不足' if forecast.get('status') == 'insufficient_data' else '尚待拟合及真实回测'
        rows.append({'dimension': '预测准备', 'subject': '预测数据与验证', 'coverage': readiness,
                     'price': '不输出未经回测的预测数值',
                     'basis': f"最长连续完整记录{forecast.get('continuous_complete_days_max', 0):g}天；可靠编号{forecast.get('reliable_current_listing_count', 0):g}张；真实回测未运行"})
    if dimension == 'growth':
        for group in data.get('growth_groups', [])[:2]:
            rows.append({'dimension': '同日期增长', 'subject': group.get('label') or group.get('comparison') or '比较区间',
                         'coverage': f"{group.get('comparable_listing_count', 0):g}张可比 · {group.get('growth_listing_count', 0):g}张正增长",
                         'price': f"编号确认{group.get('confirmed', {}).get('comparable_listing_count', 0):g}张；同图标题线索{group.get('provisional', {}).get('comparable_listing_count', 0):g}张",
                         'basis': f"{group.get('from_date', '')} → {group.get('to_date', '')}，{group.get('baseline_complete_shop_count', 0):g}家店有基线；缺数不补零"})
    if dimension == 'intersection':
        for row in data['price_distribution']:
            rows.append({'dimension': '全量价档', 'subject': row['label'],
                'coverage': f"{row['listing_count']:g}张原卡 · {row['shop_count']:g}家店",
                'price': '全范围按展示价基准分别统计', 'basis': '含未进入前20条交叉组合的原卡；不代表同规格或成交'})
    coverage = data.get('coverage', {})
    summary = f"已核对「{label}」{len(shops)}个登记店铺身份、{coverage.get('selected_listing_count', 0):g}张所选原卡。其中{coverage.get('today_complete_shop_count', 0):g}个身份有今天完整记录，{coverage.get('stale_shop_count', 0):g}个沿用历史并标明日期。这里提供陈列与变化依据，真实接受价、偏好和利润仍需订单及试卖验证。"
    if dimension == 'growth':
        summary = growth_delivery_summary(report)
        rows = []
        for group in report.get('growth_top_groups', []):
            for item in group['products']:
                rows.append({'period': f"{group['from_date']} → {group['to_date']}",
                    'basis': group['basis_label'], 'shop': item['shop_name'], 'rank': item['rank'],
                    'title': item['title'], 'delta': f"{item['sales_label']} +{item['delta']}件",
                    'rate': f"{item['growth_rate']:.2%}" if item['growth_rate'] is not None else '零基期，不计算百分比',
                    'price': item.get('price_raw') or '未显示'})
    if dimension == 'sales':
        count = sum(len(row.get('top_products', [])) for row in shop_rows)
        summary = (f'已逐项核对「{label}」{len(shops)}个登记店铺身份，按各店已有完整参考记录分别整理各销量口径前{args.get("top_per_shop", 5)}款，'
                   f'共{count}张商品原卡。各店日期与缺数分别标明；展示销量不是实际成交，也不是跨店总榜。')
        rows = []
        for shop in shop_rows:
            groups = shop.get('top_groups') or [{'sales_label': '', 'products': shop.get('top_products') or [None]}]
            for group in groups:
                for index, item in enumerate(group['products'], 1):
                    metric = (item.get('sales_label') or group.get('sales_label') or '未显示') if item else '—'
                    sales = '待补资料'
                    if item:
                        fallback = f"{metric}{item['sales_value']}件" if type(item.get('sales_value')) is int else '未显示'
                        sales = item.get('sales_raw') or fallback
                    rows.append({'shop': shop['shop_name'], 'metric': metric, 'rank': index if item else '—',
                                 'title': item.get('title') if item else '暂无完整参考商品',
                                 'sales': sales,
                                 'price': (item.get('price_raw') or '未显示') if item else '—',
                                 'date': shop.get('reference_date') or '无完整记录'})
    if dimension == 'intersection':
        groups = coverage['group_coverage']['intersection']
        summary += f" 交叉组合显示{groups['model_shown_group_count']:g}/{groups['total_group_count']:g}组；价档总数另列，未展示组合不是零。"
    state.setdefault('workspace_state', {}).update(last_products=[], last_result_shop=None)
    state['workspace_state']['market_reference'] = {
        'snapshot': deepcopy(query._snapshot), 'arguments': {key: deepcopy(args[key]) for key in ('category', 'shop_ids') if key in args},
        'shops': deepcopy(shops), 'label': label, 'revision': revision, 'profile': deepcopy(initial_profile),
        'candidates': [{key: deepcopy(item[key]) for key in ('shop_id', 'observation_id', 'run_id')}
                       for item in ([p for row in shop_rows for p in row.get('top_products', [])] +
                                    [p for group in report.get('growth_top_groups', [])
                                     for ranking in group['rankings'].values() for p in ranking])]}
    state['last_observation_ids'] = []
    state.pop('last_insight', None)
    columns = ([('shop', '店铺'), ('metric', '销量口径'), ('rank', '口径内序号'), ('title', '商品'), ('sales', '展示销量'), ('price', '展示价'), ('date', '参考日期')]
               if dimension == 'sales' else [('dimension', '分析维度'), ('subject', '对象'), ('coverage', '样本覆盖'), ('price', '价格/预测口径'), ('basis', '依据与限制')])
    if dimension == 'growth':
        columns = [('period', '比较日期'), ('basis', '身份依据'), ('shop', '店铺'), ('rank', '排名'),
                   ('title', '商品'), ('delta', '区间增量'), ('rate', '区间涨幅'), ('price', '展示价')]
    return data, reply(summary, view('market', f'各店各口径 TOP{args.get("top_per_shop", 5)}' if dimension == 'sales' else f'跨店增长 TOP{args.get("growth_top_n", 10)}' if dimension == 'growth' else '跨店市场分析',
        columns, rows, summary=summary), market_report=report), False


def growth_delivery_summary(report):
    """A computed delivery receipt; missing coverage does not erase results."""
    ranking = report.get('growth_ranking') or {}
    groups = report.get('growth_top_groups') or []
    top = ranking.get('requested_top_n', 10)
    by = '区间增长率' if ranking.get('rank_by') == 'growth_rate' else '区间新增件数'
    parts = [f'已按{by}对全部可比正增长原卡排序，分别提供 TOP{top} 商品图、完整标题、价格和对照数据。']
    for period in ranking.get('periods', []):
        scoped = [g for g in groups if g['comparison_key'] == period['key']]
        counts = {basis: sum(len(g['products']) for g in scoped if g['basis'] == basis) for basis in ('confirmed', 'provisional')}
        zero = sum(g['zero_baseline_count'] for g in scoped)
        parts.append(f"{period['from_date']}→{period['to_date']}：{period['baseline_complete_shop_count']}/{period['scope_shop_count']}个登记身份有两日完整记录；已列编号确认{counts['confirmed']}条、同图标题待核线索{counts['provisional']}条。" +
                     (f'零基期{zero}条按增量另列，不计算涨幅。' if zero and ranking.get('rank_by') == 'growth_rate' else ''))
    parts.append('各日期、已拼/已抢和身份依据分榜；快速增长门槛不限制本榜，缺数按实际说明，不补齐虚构商品。')
    return ''.join(parts)


def growth_ranking_projection(report):
    """Bounded facts for the model; full images and titles stay in local report."""
    from .agent_market import _safe_text
    ranking = report.get('growth_ranking') or {}
    result = dict(growth_ranking={key: deepcopy(ranking.get(key)) for key in
        ('version', 'requested_top_n', 'rank_by', 'all_candidates_computed', 'sampled', 'rapid_filter_applied')},
        growth_top_groups=[], verified_growth_summary=growth_delivery_summary(report),
        growth_delivery_rule='完整图卡报告已生成；只向模型展示每个分榜前3项，不是候选截断，不以快速增长数少拒绝结果。')
    fields = ('shop_id', 'observation_id', 'run_id', 'previous_observation_id', 'previous_run_id',
              'rank', 'rank_by', 'previous_value', 'current_value', 'delta', 'growth_rate',
              'from_date', 'to_date', 'comparison_days', 'identity_confidence', 'sales_label', 'rapid_growth')
    for group in report.get('growth_top_groups', []):
        row = {key: deepcopy(group[key]) for key in ('key', 'comparison_key', 'from_date', 'to_date', 'basis',
            'basis_label', 'sales_label', 'rank_by', 'requested_top_n', 'candidate_count', 'rankable_count',
            'returned_count', 'zero_baseline_count', 'all_candidates_computed', 'sampled', 'rapid_filter_applied')}
        row['top_product_examples'] = [dict({k: deepcopy(p[k]) for k in fields},
            title=_safe_text(p['title'], 120), shop_name=_safe_text(p['shop_name'], 100)) for p in group['products'][:3]]
        row['model_omitted_product_count'] = len(group['products']) - len(row['top_product_examples'])
        result['growth_top_groups'].append(row)
    return result


def ground_growth_answer(answer, report):
    if report.get('requested_dimension') != 'growth' or not report.get('growth_top_groups'):
        return answer
    summary = growth_delivery_summary(report)
    delivered = any(g['products'] or g['zero_baseline_products'] for g in report['growth_top_groups'])
    refusal = re.search(r'(?:无法|不能|不足以|不够|暂不|出不了|没有).{0,20}(?:生成|提供|列出|排|榜|推荐)|(?:仅|只有).{0,8}(?:快速增长|快增).{0,15}(?:所以|因此)', answer)
    # A model cannot negate a completed deterministic product deliverable.
    # Do not erase independent, qualitative interpretation when it is usable.
    return summary if delivered and refusal else answer or summary


def verify_market_candidate(workspace, args, state):
    """Bind a click to current, scoped source evidence; never collect or write."""
    import time
    from .history import _complete, _run_time
    if (type(args) is not dict or set(args) != {'shop_id', 'observation_id', 'run_id'}
            or type(args['shop_id']) is not str or not SHOP_ID.fullmatch(args['shop_id'])
            or type(args['observation_id']) is not int or not 0 < args['observation_id'] <= 2 ** 53 - 1
            or type(args['run_id']) is not str or not 0 < len(args['run_id']) <= 200):
        raise ValueError('市场商品引用无效，请从最新报告选择。')
    sid, oid, rid = args['shop_id'], args['observation_id'], args['run_id']
    query = workspace.service.query()
    snapshot = deepcopy(query._snapshot)
    catalog = workspace.data._catalog()
    eligible = {row['shop_id'] for row in catalog['shops'] if row['identity_verified'] and not row['is_deleted']}
    if sid not in eligible:
        raise ValueError('店铺身份或目录已变化，请从最新报告重新选择。')
    binding = state.get('workspace_state', {}).get('market_reference')
    profile = None
    matched_report = bool(binding and binding.get('snapshot') == snapshot and args in binding.get('candidates', []))
    if matched_report:
        try:
            scope = resolve_market_scope(workspace, binding['arguments'])
            matched_report = scope == (binding['shops'], binding['label'], binding['revision'])
            if matched_report and binding.get('profile') is not None:
                daily = getattr(workspace.service, 'daily', None)
                profile = daily.scope() if daily is not None else None
                matched_report = profile == binding['profile']
        except ValueError:
            matched_report = False
    if matched_report:
        label = binding['label']
    else:
        # The proactively loaded report may not belong to a chat yet. Its
        # exact user-selected reference can also supersede a different chat
        # report, but only within the current saved observation scope.
        daily = getattr(workspace.service, 'daily', None)
        profile = daily.scope() if daily is not None else None
        if (not profile or not profile.get('enabled') or sid not in profile.get('shop_ids', [])
                or not set(profile.get('shop_ids', [])) <= eligible):
            raise ValueError('商品不在当前已授权观察范围，请先读取对应市场报告。')
        if profile.get('category_id'):
            category = _category(profile['category_id'], catalog['categories'])
            classified = {row['shop_id'] for row in catalog['shops'] if category in row['categories']}
            if category is None or not set(profile['shop_ids']) <= classified:
                raise ValueError('观察分类或店铺归属已变化，请从最新报告重新选择。')
        label = profile['category_label']
    try:
        card = query._check_card(oid, sid)
        run = query._runs[rid]
        if (card['run_id'] != rid or query._shops[sid]['reference_run_id'] != rid
                or not _complete(run) or _run_time(run)[1] > time.time()):
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise ValueError('商品不属于该店当前完整参考记录，请从最新报告重新选择。') from None
    if query._snapshot != workspace.service.query()._snapshot or catalog != workspace.data._catalog():
        raise ValueError('商品或店铺资料刚刚更新，请重新选择。')
    if profile is not None and profile != workspace.service.daily.scope():
        raise ValueError('观察清单已变化，请从最新报告重新选择。')
    return {**deepcopy(args), 'snapshot': snapshot, 'scope_label': label}


def compact_daily_market(report):
    """Small safe market context keeps daily synthesis and follow-up bounded."""
    from .agent_market import market_projection
    data = market_projection(report)
    result = {key: data[key] for key in ('scope', 'coverage', 'forecast', 'price_distribution')}
    for key in ('ip_rows', 'form_rows', 'price_rows', 'style_rows', 'intersection_rows'):
        result[key] = [{field: row[field] for field in ('label', 'listing_count', 'shop_count', 'price_stats') if field in row}
                       for row in data.get(key, [])[:3]]
    result['growth_groups'] = [{key: row[key] for key in ('from_date', 'to_date', 'comparable_listing_count',
        'growth_listing_count', 'rapid_listing_count', 'confirmed', 'provisional', 'baseline_complete_shop_count') if key in row}
        for row in data.get('growth_groups', [])[:2]]
    result['limitations'] = data['limitations'][:4]
    return result
