"""Evidence-first workspace tools and result composition for the agent loop.

The model receives tool-state enums, never the local catalog or product rows.
Each dispatch is bound to one independently resolved shop for the whole turn.
"""
from copy import deepcopy
from datetime import datetime, timezone
import re

from .shop_management import require_active_shop
from .agent_decision import build_decision, selection_intent


BRIEF_FOCUS = {'brief', 'previous', 'yesterday', 'day_before'}


def recommendation_ordinal(message):
    """Return the explicit previous-result ordinal in a reason question only."""
    if type(message) is not str or len(message) > 2000:
        return None
    from .agent_local import _integer as parse_ordinal
    ordinal = r'(?:第)?(?P<ordinal>[0-9一二两三四五六七八九十]+)(?:个|款|张)(?:商品|产品|原卡)?'
    patterns = (
        rf'(?:为什么|为何)(?:你)?(?:推荐|关注|跟踪|重点看|看|选择){ordinal}',
        rf'{ordinal}(?:为什么|为何)(?:值得|要|会)?(?:关注|跟踪|推荐|重点看|看)',
        rf'{ordinal}(?:的)?(?:推荐|关注|跟踪)(?:理由|依据)(?:是什么)?',
    )
    text = message.strip().replace(' ', '').replace('\u3000', '')
    for pattern in patterns:
        match = re.fullmatch(rf'(?:请问)?{pattern}(?:呢|吗)?[?？。！!]?', text)
        if match:
            value = parse_ordinal(match['ordinal'])
            return value if value is not None and 1 <= value <= 20 else None
    return None


def wants_brief(message):
    return selection_intent(message) or bool(re.search(r'近况|数据情况|最近.{0,8}(?:怎么样|情况|表现|数据)|值得.{0,4}(?:跟踪|关注)|(?:昨天|昨日|前天|前日|上次|前次|前一次).{0,12}(?:增长|变化|对比)|(?:增长|变化|对比).{0,12}(?:昨天|昨日|前天|前日|上次|前次|前一次)', message))


def comparison_focus(message, focus=''):
    if re.search(r'上次|前次|前一次|前一(?:个)?采集日', message):
        return 'previous'
    if re.search(r'前天|前日', message) and not re.search(r'昨天|昨日', message):
        return 'day_before'
    if re.search(r'昨天|昨日', message) and not re.search(r'前天|前日', message):
        return 'yesterday'
    if focus in ('previous', 'yesterday', 'day_before'):
        return focus
    return 'recent'


def _brief_result(query, shop_id, arguments):
    from .agent_insights import shop_brief
    insight = shop_brief(query, shop_id, limit=arguments.get('limit', 5), comparison=arguments.get('comparison', 'recent'))
    # The browser maps these references to its own exact reviewed snapshot.
    insight = deepcopy(insight)
    for key in ('candidates', 'top_sales'):
        for row in insight.get(key, []):
            row.pop('anchor_card', None)
    for group in insight.get('comparisons', []):
        for row in group.get('rows', []):
            row.pop('anchor_card', None)
    insight['decision'] = build_decision(insight)
    insight['next_question'] = insight['decision']['next_question']
    return {'status': 'completed', 'answer': insight['decision']['headline'], 'insight': insight,
            'observation_ids': insight.get('observation_ids', [])[:20],
            'scope': {'shop_id': shop_id, 'run_ids': insight.get('run_ids', [])},
            'snapshot': insight['snapshot'], 'references': [],
            'tool_calls': [{'tool': 'shop_brief', 'criteria': arguments}],
            'limitations': insight.get('limitations', []),
            'website_collection_performed': False, 'business_data_written': False,
            'answered_at': datetime.now(timezone.utc).isoformat()}


def _observations(tool, result):
    """Fixed operational abstractions, safe to send to the planning model."""
    signals = []
    if tool == 'card' and result.get('observation_ids'):
        signals.append('card_available')
    insight = result.get('insight')
    if insight:
        signals.append('growth_available' if insight.get('candidates') else 'no_growth')
        freshness = insight.get('freshness', {})
        signals.append('fresh_data' if freshness.get('age_days') == 0 else 'stale_data')
        if freshness.get('latest_partial'):
            signals.append('incomplete_reference')
        if any(group.get('state') in ('missing_today', 'missing_baseline', 'partial_baseline', 'no_complete_run') for group in insight.get('comparisons', [])):
            signals.append('missing_days')
    has_products = bool(result.get('observation_ids'))
    if insight:
        has_products = has_products or bool(insight.get('top_sales')) or any(
            row.get('label') == '完整轮商品' and type(row.get('value')) is int and row['value'] > 0
            for row in insight.get('metrics', []))
    signals.append('products_available' if has_products else 'no_products')
    return signals


def _prior_recommendation(query, shop_id, prior, observation_id):
    """Recompute a prior reason from the same source, never trust stored prose."""
    if (not isinstance(prior, dict) or prior.get('shop_id') != shop_id
            or prior.get('snapshot') != query._snapshot
            or not isinstance(prior.get('candidates'), list)
            or not isinstance(prior.get('freshness'), dict)
            or not isinstance(prior['freshness'].get('as_of'), str)
            or observation_id not in [row.get('observation_id') for row in prior.get('candidates', []) if isinstance(row, dict)]):
        return None
    from .agent_insights import shop_brief
    try:
        refreshed = shop_brief(query, shop_id, now=prior.get('freshness', {}).get('as_of'),
                               comparison=prior.get('comparison', 'recent'), limit=20)
    except (TypeError, ValueError):
        return None
    return next((row for row in refreshed['candidates'] if row['observation_id'] == observation_id), None)


def _next_actions(insight, observation_ids):
    if not insight:
        return []
    actions = []
    # The shortcut's ordinal always refers to the displayed card order.
    candidate_ids = {row['observation_id'] for row in insight.get('candidates', [])}
    if observation_ids and observation_ids[0] in candidate_ids:
        followed = next((row['observation_id'] for row in insight.get('decision', {}).get('items', [])
                         if row['state'] == 'follow' and row['observation_id'] in observation_ids), observation_ids[0])
        ordinal = observation_ids.index(followed) + 1
        actions.append({'label': f'看第{ordinal}款的依据', 'message': f'为什么推荐第{ordinal}个商品'})
    if not insight.get('freshness', {}).get('today_complete'):
        name = insight.get('shop_name') or ''
        actions.append({'label': '准备采集这家店', 'message': f'我想采集{name}'})
    for group in insight.get('comparisons', []):
        if group.get('state') not in ('available', 'no_growth') or group.get('key') == insight.get('comparison'):
            continue
        label, message = {
            'yesterday': ('看昨天对比', '帮我对比昨天的增长'),
            'day_before': ('看前天对比', '帮我对比前天的增长'),
            'previous': ('看前次数据对比', '帮我对比前次完整采集的增长'),
            'recent': ('看最近两轮', '查看最近两轮的增长情况'),
        }.get(group.get('key'), (None, None))
        if label:
            actions.append({'label': label, 'message': message})
    if not actions:
        actions.append({'label': '看当前有销量商品', 'message': '帮我查看已拼大于0件的商品'})
    return actions[:2]


def run_assistant(service, shop_id, message, *, history=None, focus='', ids=None, prior_insight=None, on_event=None):
    from .agent_runtime import AgentRuntime
    from .agent_local import local_plan, _plan
    from .agent_service import execute_plan
    require_active_shop(service.project, shop_id)
    query = service.query()
    query.context(shop_id)
    references = list(ids or [])
    if len(references) > 20 or len(set(references)) != len(references):
        raise ValueError('上一答商品引用无效，请重新查询。')
    for observation_id in references:
        query.card(shop_id, observation_id)
    turn_references = []
    locked_comparison = comparison_focus(message, focus)
    initial_plan = None
    explanation = recommendation_ordinal(message)
    if explanation is not None and explanation <= len(references):
        initial_plan = _plan('card', observation_id=references[explanation - 1])
    if initial_plan is None and (focus in BRIEF_FOCUS or wants_brief(message)):
        initial = {'tool': 'shop_brief', 'arguments': {'comparison': comparison_focus(message, focus), 'limit': 5}}
    else:
        initial_plan = initial_plan or local_plan(message, references)
        if initial_plan is None and focus in ('sales', 'growth'):
            initial_plan = _plan('search' if focus == 'sales' else 'trends', limit=5)
        if initial_plan is None:
            initial_plan = service.planner.plan(message, {'data_selection': 'current_shop', 'available_actions': ['search', 'card', 'new_arrivals', 'trends', 'context']}, history or [], references)
        action = initial_plan['action']
        if action in ('clarify', 'new_arrivals') or initial_plan['limit'] > 10 or len(initial_plan['terms']) > 5:
            return execute_plan(query, shop_id, initial_plan)
        if action == 'card':
            # A local validated query can explicitly name an observation. The
            # iterative planner itself only uses indices into returned results.
            query.card(shop_id, initial_plan['observation_id'])
            references = [initial_plan['observation_id']]
            initial = {'tool': 'card', 'arguments': {'index': 1}}
        elif action == 'search':
            initial = {'tool': 'search', 'arguments': {key: initial_plan[key] for key in ('terms', 'sales_min', 'sales_max', 'limit')}}
        else:
            initial = {'tool': action, 'arguments': {'limit': initial_plan['limit']} if action == 'trends' else {}}

    def dispatch(tool, arguments):
        require_active_shop(service.project, shop_id)
        arguments = deepcopy(arguments)
        if tool in ('shop_brief', 'compare_growth'):
            if locked_comparison in ('previous', 'yesterday', 'day_before'):
                arguments['comparison'] = locked_comparison
            result = _brief_result(query, shop_id, arguments)
            result['tool_calls'][0]['tool'] = tool
        else:
            if tool == 'card':
                index = arguments['index'] - 1
                ordinal_refs = turn_references or references
                if index >= len(ordinal_refs):
                    raise ValueError('这项商品不在刚才的结果中，请说明要核对哪一项。')
                plan = _plan('card', observation_id=ordinal_refs[index])
            elif tool == 'search':
                plan = _plan('search', **{key: value for key, value in arguments.items() if key != 'terms'})
                plan['terms'] = arguments.get('terms', [])
                if initial_plan and tool == initial_plan['action']:
                    plan.update(scope=initial_plan['scope'], artists_only=initial_plan['artists_only'])
                    # A model evidence check must not widen the user's search.
                    if initial_plan['terms']:
                        plan['terms'] = initial_plan['terms'][:]
                    for key, combine in (('sales_min', max), ('sales_max', min)):
                        if initial_plan[key] is not None:
                            plan[key] = initial_plan[key] if plan[key] is None else combine(initial_plan[key], plan[key])
                    plan['limit'] = min(plan['limit'], initial_plan['limit'])
            else:
                plan = _plan(tool, **arguments)
            result = execute_plan(query, shop_id, plan)
        require_active_shop(service.project, shop_id)
        if result.get('observation_ids') and not turn_references:
            turn_references.extend(result['observation_ids'])
        return result

    runner = AgentRuntime(service.planner, dispatch, observe=_observations, on_event=on_event)
    run = runner.run(message, history=history or [], initial_tools=[initial])
    require_active_shop(service.project, shop_id)
    results = [step['result'] for step in run['results'] if step.get('result', {}).get('status') == 'completed']
    if not results:
        raise ValueError('尚未取得可核对的店铺结果，请保留问题重试。')
    # The first result answers the actual request.  Additional reads supplement
    # its evidence; they cannot change its candidate order or calendar meaning.
    result = deepcopy(results[0])
    insight = result.get('insight')
    run_ids = set()
    evidence_ids = []
    calls, refs = [], []
    for checked in results:
        if checked.get('snapshot') != result['snapshot'] or checked.get('scope', {}).get('shop_id') != shop_id:
            raise ValueError('查询来源发生变化，请重新核对。')
        for run_id in checked.get('scope', {}).get('run_ids', []):
            query._check_run(run_id, shop_id)
            run_ids.add(run_id)
        for observation_id in checked.get('observation_ids', []):
            card = query._check_card(observation_id, shop_id)
            run_ids.add(card['run_id'])
            if observation_id not in evidence_ids:
                evidence_ids.append(observation_id)
        calls.extend(deepcopy(checked.get('tool_calls', [])))
        for ref in checked.get('references', []):
            if ref not in refs:
                refs.append(deepcopy(ref))
    result['scope']['run_ids'] = sorted(run_ids)
    result['tool_calls'] = calls
    result['references'] = refs[:15]
    result['evidence_observation_ids'] = evidence_ids
    if initial['tool'] == 'card' and prior_insight:
        recommendation = _prior_recommendation(query, shop_id, prior_insight, result['observation_ids'][0])
        if recommendation:
            result['answer'] = '刚才将它列入关注项，是因为：' + recommendation['reason'] + '\n' + result['answer']
            result['scope']['run_ids'] = sorted(set(result['scope']['run_ids']) | {recommendation['run_id'], recommendation['previous_run_id']})
            result['evidence_observation_ids'] = list(dict.fromkeys([*evidence_ids, recommendation['previous_observation_id']]))
    # Local availability outranks a model follow-up that has not seen dates.
    question = (insight or {}).get('next_question') or run.get('next_question') or '要继续核对其中一款，还是调整筛选条件？'
    if insight and not insight.get('decision') and not insight.get('freshness', {}).get('today_complete'):
        question = '今天还缺完整数据，要为这家店准备采集吗？'
    result.update(next_question=question, agent_trace=run['events'],
                  execution_mode='agent_loop', model_requests=run.get('model_requests', 0),
                  agent_run={'status': run['status'], 'stop_reason': run.get('stop_reason'), 'tool_count': len(run['results'])})
    if run.get('status') not in ('completed', 'complete'):
        result['continuation_notice'] = '已有数据结果已保留，后续智能判断尚未完成；可以接着补充要求。'
    if result.get('insight'):
        result['next_actions'] = _next_actions(insight, result['observation_ids'])
    return result
