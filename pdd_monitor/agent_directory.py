"""Read-only directory intent and freshness summaries from the lightweight catalog.

The supplied `shops` is the verified active catalog from AgentOperations.catalog.
No filesystem, browser, model, collection or settings APIs are called here.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re


BEIJING = timezone(timedelta(hours=8), 'Asia/Shanghai')
_SHOP = r'(?:店铺|商家|店)'


def _clean_selector(value):
    return value.strip().strip('“”「」『』\"\' ').strip() if isinstance(value, str) else ''


def _aliases(label):
    return [label, label[:-2]] if label.endswith('分类') and len(label[:-2]) >= 2 else [label]


def _categories(directory):
    return [dict(id=row['id'], label=row['label']) for row in directory.get('shop_categories', [])
            if isinstance(row, dict) and isinstance(row.get('id'), str) and isinstance(row.get('label'), str)
            and row['id'] and row['label'].strip()]


def _selector_from_message(text, directory):
    text = text.translate(str.maketrans('', '', '“”「」『』\"\''))
    text = re.sub(r'分类(?:中|内)(?:的)?', '分类的', text)
    found = []
    for category in _categories(directory):
        for label in _aliases(category['label']):
            if re.search(re.escape(label) + r'(?:分类)?(?:的)?(?:全部|所有)?(?:店铺|商家|店|有哪些|有哪几|有多少|目录|名单|和|及|、|[，。？?]|$)', text):
                if label not in found:
                    found.append(label)
                break
    # Preserve multiple scopes as an unresolved selector, never silently pick
    # one or widen them to the entire catalog.
    if found:
        return '、'.join(found)
    prefix = re.split(_SHOP, text, maxsplit=1)[0]
    prefix = re.sub(r'^(?:(?:请问|请|麻烦|帮我|给我|先|再|我想|想|我|能不能|能否|可以|把|将|查一下|查下|查|看一下|看看|看下|看|查看|查询|找一下|找|列一下|列出来|列出|列|显示|展示|整理一下|整理|一下|一份|所有的|全部的|全部|所有|已登记的|已登记|已添加的|已添加|已连接的|已连接|我的|我这边|目前|现在|有哪些|有哪几家|哪几家|哪几个|哪些|有|分类为|分类是|分类[：:])+)', '', prefix)
    prefix = re.sub(r'(?:有)?(?:哪些|哪几家|哪几个|多少家|多少)$', '', prefix)
    prefix = re.sub(r'(?:的|全部|所有)$', '', prefix)
    return _clean_selector(prefix)


def directory_intent(message, directory):
    """Recognize high-confidence shop-list reads, never direct collection."""
    if type(message) is not str or not message.strip() or len(message) > 2000:
        return None
    text = message.strip()
    if not re.search(_SHOP, text):
        return None
    if re.search(r'(?:不要|别|不用|无需|不需要|不想)(?:再|先|给我|帮我|把)?(?:列|看|查|显示|展示|整理)', text):
        return None
    if re.search(r'采集进度|任务进度|执行进度|停止采集|取消采集', text):
        return None
    # Product-analysis questions must retain their own routing, even when a
    # store/category name is present in the same sentence.
    if re.search(r'商品|产品|款式|单品|SKU|规格', text, re.I) and re.search(r'增长|销量|销售|价格|热销|哪些|推荐|选品', text):
        return None
    list_read = bool(re.search(r'列(?:一下|出来|出)?|名单|清单|目录|有哪些|有哪几|哪几家|哪些(?:店铺|商家|店)', text))
    preview = bool(re.search(r'(?:先)?(?:看看|看下|查看|看一下|查询).{0,40}' + _SHOP +
                             r'(?:的)?(?:列表|名单|目录|清单)?(?:吧|吗|呢)?[?？。]?$' , text))
    needs_read = bool(re.search(r'哪些.{0,20}(?:需要|该|还没|未).{0,8}(?:采集|更新)|' + _SHOP + r'.{0,16}哪些.{0,16}(?:采集|更新)', text))
    if not (list_read or preview or needs_read):
        return None
    all_first = bool(re.search(r'列|名单|清单|目录|全部|所有|都', text))
    return dict(category_selector=_selector_from_message(text, directory),
                needs_collection_only=needs_read and not all_first and not re.search(r'不需要(?:采集|更新)', text))


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.astimezone(BEIJING) if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _clock(now):
    if now is None:
        return datetime.now(BEIJING)
    if isinstance(now, str):
        now = _time(now)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now requires a timezone-aware date and time')
    return now.astimezone(BEIJING)


def _count(value):
    return value if type(value) is int and 0 <= value <= 2 ** 53 - 1 else None


def _directory_fact(row, kind, clock):
    complete = row.get('has_complete_run') is True if kind == 'reference' else row.get('latest_is_complete') is True
    stamp = _time(row.get(kind + '_observed_to') or (row.get('latest_observed_at') if kind == 'latest' else None))
    run_id = row.get(kind + '_run_id')
    if not isinstance(run_id, str) or not run_id or stamp is None or stamp > clock:
        return None
    return dict(run_id=run_id, observed_to=stamp.isoformat(), epoch=stamp.timestamp(), date=stamp.date().isoformat(),
                count=_count(row.get(kind + '_row_count', row.get('latest_card_count') if kind == 'latest' else None)),
                complete=complete)


def _facts(rows, shop_id, clock, query):
    facts = []
    for row in rows:
        for kind in ('reference', 'latest'):
            fact = _directory_fact(row, kind, clock)
            if fact and (kind != 'reference' or fact['complete']):
                facts.append(fact)
    # Optional already-loaded query only supplements absent directory fields.
    # Calling a query factory/from_path here would violate the lightweight path.
    if not facts and query is not None:
        own_runs = [run for run in query._runs.values() if run.get('shop_id') == shop_id]
        for run in own_runs:
            stamp = _time(run.get('observed_to'))
            if stamp and stamp <= clock:
                facts.append(dict(run_id=run['run_id'], observed_to=stamp.isoformat(), epoch=stamp.timestamp(),
                                  date=stamp.date().isoformat(), count=sum(card.get('run_id') == run['run_id'] for card in query._cards.values()),
                                  complete=run.get('status') == 'complete' and run.get('end_boundary_observed') is True))
    # Aliases must agree on an identical run's facts.  Do not arbitrarily select
    # an apparent newer timestamp/count from conflicting copies.
    by_id = defaultdict(list)
    for fact in facts:
        by_id[fact['run_id']].append(fact)
    valid, conflict = [], False
    for aliases in by_id.values():
        signatures = {(row['observed_to'], row['count'], row['complete']) for row in aliases}
        if len(signatures) > 1:
            conflict = True
        else:
            valid.append(aliases[0])
    return sorted(valid, key=lambda row: (-row['epoch'], row['run_id'])), conflict


def directory_brief(directory, shops, *, category_selector='', needs_collection_only=False, now=None, query=None):
    """Summarize verified catalog shops without querying the large snapshot."""
    if not isinstance(directory, dict) or directory.get('status') != 'ok' or not isinstance(shops, dict):
        raise ValueError('店铺目录暂不可用，请刷新后核对。')
    if type(category_selector) is not str or len(category_selector) > 120 or type(needs_collection_only) is not bool:
        raise ValueError('店铺目录筛选条件无效。')
    clock = _clock(now)
    categories = _categories(directory)
    labels = {row['id']: row['label'] for row in categories}
    grouped = defaultdict(list)
    for row in directory.get('targets', []):
        sid = row.get('shop_id') if isinstance(row, dict) else None
        if sid in shops and not row.get('is_deleted') and not row.get('identity_conflict') and row.get('status') != 'needs_identity':
            grouped[sid].append(row)
    rows = []
    for sid, members in grouped.items():
        shop = shops[sid]
        category_ids = sorted({row.get('shop_category') for row in members if row.get('shop_category') in labels})
        facts, conflict = _facts(members, sid, clock, query)
        latest = facts[0] if facts else None
        reference = next((row for row in facts if row['complete']), None)
        has_history = bool(shop.get('has_history') or any(_count(row.get('run_count')) for row in members) or facts)
        today_complete = bool(reference and reference['date'] == clock.date().isoformat() and not conflict)
        if len(category_ids) > 1:
            state, note = 'needs_review', '关联入口的分类不一致，需先核对分类。'
        elif conflict:
            state, note = 'needs_review', '记录摘要不一致，需先核对。'
        elif today_complete:
            state, note = 'current', '今天已有完整数据；后续一轮为部分采集。' if latest and not latest['complete'] else '今天已有完整数据。'
        elif not has_history:
            state, note = 'never_collected', '尚未采集，建议首次采集。'
        elif latest and not latest['complete']:
            state, note = 'partial', '最近一次为部分采集，建议补齐完整数据。'
        elif reference:
            state, note = 'stale', '今天尚无完整数据，建议更新。'
        else:
            state, note = 'unknown', '暂无可核实的完整采集日期，请先核对。'
        if reference and not conflict and state != 'needs_review':
            _, month, day = reference['date'].split('-')
            count_text = f"{reference['count']}项" if reference['count'] is not None else '数量待核对'
            status_text = {'current': '今天已完整', 'stale': '今天待更新', 'partial': '最新采集未完整'}.get(state)
            if status_text:
                note = f'{int(month)}月{int(day)}日 · {count_text} · {status_text}'
                if state == 'current' and latest and not latest['complete']:
                    note += '，后续一轮未完整'
        rows.append(dict(shop_id=sid, shop_name=shop.get('shop_name') or members[0].get('observed_shop_name') or members[0].get('display_name') or sid,
                         categories=[dict(id=key, label=labels[key]) for key in category_ids],
                         has_history=has_history, last_complete_at=reference['observed_to'] if reference else None,
                         last_complete_date=reference['date'] if reference else None,
                         last_complete_count=reference['count'] if reference else None,
                         latest_at=latest['observed_to'] if latest else None,
                         today_complete=today_complete, needs_collection=state in ('never_collected', 'partial', 'stale'),
                         state=state, note=note,
                         source_target_ids=sorted({row['target_id'] for row in members if isinstance(row.get('target_id'), str)}),
                         source_run_ids=[fact['run_id'] for fact in facts]))
    choices = [dict(row, count=sum(any(item['id'] == row['id'] for item in shop['categories']) for shop in rows)) for row in categories]
    selector = _clean_selector(category_selector)
    selected = None
    if selector and selector not in ('全部', '所有', '全部店铺', '所有店铺'):
        exact = [row for row in categories if row['label'] == selector]
        matches = exact or [row for row in categories if selector in _aliases(row['label'])]
        if len(matches) != 1:
            return dict(status='choose_category', message=(f'“{selector}”对应多个分类，请选择准确分类。' if len(matches) > 1 else
                        f'没有找到明确的“{selector}”分类，请从现有分类中选择。'), category=None, categories=choices,
                        rows=[], counts=dict(total=0, today_complete=0, needs_collection=0), as_of=clock.isoformat(),
                        management_revision=directory.get('management_revision'),
                        website_collection_performed=False, business_data_written=False)
        selected = matches[0]
        rows = [row for row in rows if any(category['id'] == selected['id'] for category in row['categories'])]
    total = len(rows)
    today_count = sum(row['today_complete'] for row in rows)
    needs_count = sum(row['needs_collection'] for row in rows)
    review_count = sum(row['state'] in ('unknown', 'needs_review') for row in rows)
    if needs_collection_only:
        rows = [row for row in rows if row['needs_collection']]
    order = {'never_collected': 0, 'partial': 1, 'stale': 2, 'unknown': 3, 'needs_review': 4, 'current': 5}
    rows.sort(key=lambda row: (order[row['state']], row['shop_name'], row['shop_id']))
    scope = selected['label'] if selected else '已核验'
    message = f'{scope}共 {total} 家店，今天已有完整数据 {today_count} 家，建议采集或更新 {needs_count} 家。'
    if review_count:
        message += f'另有 {review_count} 家摘要需核对。'
    if not total:
        message = f'{scope}分类中暂时没有可用的已核验店铺。' if selected else '暂时没有可用的已核验店铺。'
    return dict(status='ok', message=message, category=selected, categories=choices, rows=rows,
                counts=dict(total=total, today_complete=today_count, needs_collection=needs_count),
                as_of=clock.isoformat(), management_revision=directory.get('management_revision'),
                website_collection_performed=False, business_data_written=False)
