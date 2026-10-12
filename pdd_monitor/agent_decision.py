"""Local selection decisions over an already validated single-shop brief.

This module neither loads business records nor calls a model. It labels the
existing evidence, preserves its ordering and never estimates profitability.
"""
import re


def selection_intent(message):
    """Recognise only whole, unqualified selection requests with no target.

Named shops, filters, date constraints, compound instructions and explanations
stay with the normal planner; no shop name is inferred or stripped here.
"""
    if type(message) is not str or len(message) > 120:
        return False
    text = re.sub(r'[\s\u3000]+', '', message).rstrip('。！!？?')
    prefix = r'(?:请|麻烦)?(?:帮我|给我|帮忙)?(?:先)?'
    patterns = (
        r'(?:选品|跟品|选品与跟品|选品和跟品)(?:一下|下)?',
        r'(?:筛选|筛|找|挑)(?:一下|下)?(?:值得|适合)(?:跟踪|跟进|关注|跟品|跟)(?:的)?(?:商品|产品|款式)?',
        r'(?:哪些|什么)(?:商品|产品|款式)?(?:值得|适合)(?:跟踪|跟进|关注|跟品|跟)',
        r'(?:优先)?(?:看|查|筛)(?:一下|下)?(?:增长|增长线索|增长商品)',
    )
    return any(re.fullmatch(prefix + body + r'(?:吧|呢)?', text) for body in patterns)


def build_decision(insight):
    """Describe what the primary comparison supports, without new rankings."""
    key = insight['comparison']
    primary = next(row for row in insight['comparisons'] if row['key'] == key)
    freshness = insight.get('freshness', {})
    current = (freshness.get('today_complete') is True and freshness.get('age_days') == 0
               and primary.get('to_date') == freshness.get('today') and primary.get('state') == 'available')
    items, gaps = [], []
    # Primary candidates are the only displayed ranking. Other comparisons or
    # cumulative sales cannot quietly fill an explicit date's missing evidence.
    primary_ids = {row['observation_id'] for row in primary.get('rows', [])}
    for row in insight.get('candidates', []):
        if (row.get('observation_id') not in primary_ids or row.get('comparison') != key
                or row.get('from_date') != primary.get('from_date')
                or row.get('to_date') != primary.get('to_date') or row.get('delta', 0) <= 0):
            continue
        verified = row.get('identity_confirmed') is True and row.get('basis') == 'confirmed_goods_id'
        follow = current and verified
        reason = ('可靠商品编号已对应，区间展示数增加；继续观察下一轮是否持续。' if follow else
                  '已有历史增长线索，先更新数据确认近期是否仍增长。' if not current else
                  '当前只是同标题、同原图线索，先核对是否为同一商品。')
        if row.get('zero_baseline'):
            reason += ' 基期为零，不使用百分比判断增速。'
        items.append({'observation_id': row['observation_id'], 'state': 'follow' if follow else 'verify',
                      'label': '值得跟踪' if follow else '先补数据' if not current else '先核验商品',
                      'reason': reason})
    follow_count = sum(row['state'] == 'follow' for row in items)
    first_follow = next((index + 1 for index, candidate in enumerate(insight.get('candidates', []))
                         if any(row['observation_id'] == candidate['observation_id'] and row['state'] == 'follow'
                                for row in items)), None)
    if primary['state'] not in ('available', 'no_growth'):
        state, headline = 'data_needed', '这次还不能判断哪些商品在增长，先补齐比较依据。'
        gaps.append(primary['note'])
    elif items:
        state = 'tracking_candidates' if follow_count else 'verification_needed'
        headline = (f'先看这 {follow_count} 款值得跟踪的增长商品。' if follow_count else
                    f'找到 {len(items)} 款历史增长线索，更新数据后再确认。' if not current else
                    f'找到 {len(items)} 款增长线索，先核验商品身份。')
        if follow_count and follow_count < len(items):
            headline += f'另 {len(items) - follow_count} 款先核验商品身份。'
    else:
        state, headline = 'no_growth', '这次可比记录暂未发现正增长，先不把累计热销当作增长推荐。'
    if not current and items:
        date = primary.get('to_date') or '已有采集日'
        gaps.append(f'增长证据截至 {date}，不能当作今天仍在增长。')
    if any(row.get('basis') == 'provisional_title_image' for row in insight.get('candidates', [])):
        gaps.append('同图线索尚未确认商品身份，不能视为同一规格。')
    if freshness.get('latest_partial'):
        gaps.append('最近一次为部分采集，判断仍使用最近完整轮。')
    if state == 'tracking_candidates':
        ordinal = ('一', '二', '三', '四', '五', '六', '七', '八', '九', '十',
                   '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十')[first_follow - 1]
        question = f'要先看第{ordinal}款的跟踪依据吗？'
    elif items and not current:
        question = '要先核对历史增长线索，还是准备采集这家店的新数据？'
    elif items:
        question = '要先看第一款的原始记录，核对商品身份吗？'
    elif not freshness.get('today_complete'):
        question = '要为这家店准备采集，补齐今天的数据吗？'
    else:
        alternative = next((row for row in insight['comparisons']
                            if row['key'] != key and row['state'] == 'available'), None)
        question = (f'要先看{alternative["label"]}的增长依据吗？' if alternative else
                    '要先看当前有销量的商品，作为下一轮观察对象吗？')
    return {'headline': headline, 'comparison_key': key, 'evidence_state': state,
            'items': items, 'gaps': list(dict.fromkeys(gaps))[:3], 'next_question': question}
