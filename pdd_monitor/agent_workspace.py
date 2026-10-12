"""Goal-driven business tool loop; execution stays in verified local services."""
from copy import deepcopy
import json
import logging
import re
import time

from .agent_workspace_protocol import TOOL_SPECS, tool_catalog, validate_step
from .agent_workspace_data import WorkspaceData
from .agent_workspace_actions import WorkspaceActions


LOG = logging.getLogger(__name__)


def text(value, limit=600):
    value = '' if value is None else str(value)
    value = re.sub(r'https?://\S+|[A-Za-z]:[\\/]\S+|data:image\S+', '（来源保留本机）', value)
    value = re.sub(r'[\x00-\x08\x0b-\x1f]', '', value)
    return value[:limit]


def view(kind, title, columns, rows, summary=''):
    if len(rows) > 200:
        summary = f'{summary} 当前显示前200项，共{len(rows)}项；可指定店铺缩小范围。'.strip()
    return {'kind': kind, 'title': title, 'summary': text(summary),
            'columns': [{'key': key, 'label': label} for key, label in columns],
            'rows': [{'key': str(i), 'cells': {key: text(row.get(key)) for key, _ in columns}} for i, row in enumerate(rows[:200])]}


def reply(answer, workspace_result=None, **extra):
    return {'assistant': True, 'status': 'completed', 'answer': text(answer, 1500),
            **({'workspace_result': workspace_result} if workspace_result else {}), **extra}


def project_shops(result, *, evidence=False):
    rows = []
    for source in result.get('shops', []):
        row = {key: deepcopy(source[key]) for key in ('shop_id', 'shop_name', 'current_category', 'is_deleted',
               'identity_verified', 'status', 'population_count', 'sampled_count', 'sampling_note', 'limitations',
               'related_shop_ids', 'association_review_required') if key in source}
        row['shop_name'] = text(row.get('shop_name'), 200)
        if evidence:
            row['reference'] = {key: value for key, value in (source.get('reference') or {}).items()
                                if key in ('run_id', 'date', 'observed_to', 'complete')}
            row['evidence'] = [{key: text(item[key], 120) if key == 'title' else item[key]
                                for key in ('observation_id', 'title', 'run_id', 'date') if key in item}
                               for item in source.get('evidence', [])]
        rows.append(row)
    return {'shops': rows, **{key: deepcopy(result[key]) for key in ('categories', 'total', 'truncated',
                    'offset', 'next_offset', 'returned_count', 'for_collection',
                    'covered_shop_ids', 'pending_shop_ids', 'raw_shop_record_count', 'associated_entry_count') if key in result}}


class WorkspaceAgent:
    def __init__(self, business):
        self.business, self.service = business, business.service
        self.data = WorkspaceData(self.service)
        self.actions = WorkspaceActions(self.service)

    def state(self, payload):
        return self.business.conversations.sessions[payload['_conversation_id']]

    def context(self, state):
        if state.get('_workspace_restored') and state.get('snapshot_reference'):
            query = self.service.query()
            if state.get('snapshot_reference') != query._snapshot:
                state['last_observation_ids'] = []
                state.pop('last_insight', None)
                state.setdefault('workspace_state', {}).update(last_products=[], last_result_shop=None)
                state['workspace_state']['last_results'] = [row for row in state['workspace_state'].get('last_results', [])
                    if row.get('tool') not in ('analyze_products', 'select_products', 'market_report')]
            state.pop('_workspace_restored', None)
        _, shops = self.service.operations.catalog()
        sid = state.get('query_shop_id') or state.get('shop_id')
        saved = state.setdefault('workspace_state', {})
        context = {'capabilities': self.capabilities(),
                'current_analysis_shop': {'shop_id': sid, 'shop_name': shops[sid]['shop_name']} if sid in shops else None,
                'task': {'goal': state.get('goal', ''), 'stage': saved.get('stage', 'understanding')},
                'last_products': saved.get('last_products', []),
                'last_result_shop': saved.get('last_result_shop'),
                'last_results': saved.get('last_results', [])[-2:],
                'last_proposal': saved.get('last_proposal')}
        daily = getattr(self.service, 'daily', None)
        if daily is not None:
            status = daily.status(refresh=False)
            report = status.get('report') if status.get('report_current') else None
            # Discovery metadata is enough until the user asks for this report.
            # A narrow/older daily scope must not be mistaken for the full
            # category currently requested, nor crowd its actual tool result.
            context['daily_research'] = {'status': status['status'],
                'scope': status.get('profile', {}).get('category_label'),
                'shop_count': len(status.get('profile', {}).get('shop_ids', [])),
                'date': (report or {}).get('date'), 'report_available': bool(report),
                'note': '仅说明已保存观察报告是否可用；需要具体资料时调用daily_report，不能据此判断其他店铺是否有数据。'}
        return context

    def capabilities(self):
        return [row for row in tool_catalog() if
                (not row['name'].startswith('schedule_') or getattr(self.service.operations, 'batch', None) is not None)
                and (not (row['name'].startswith('daily_') or row['name'] == 'review_daily_candidate') or getattr(self.service, 'daily', None) is not None)
                and (not (row['name'].startswith('trial_') or row['name'] == 'review_trial') or getattr(self.service, 'profit', None) is not None)]

    def run(self, payload, on_event=None):
        state = self.state(payload)
        saved = state.setdefault('workspace_state', {})
        state.update(owner='工作搭档', task_kind='workspace', question='', follow_up='', follow_up_status='')
        # Short messages may start a different task just as longer requests do.
        # Keep verified objects for follow-ups, but never leave an old goal in
        # the model's task context merely because this message is concise.
        state['goal'] = payload['message'][:160]
        state['_trial_user_message'] = payload['message']
        # A new user instruction supersedes an earlier unconfirmed proposal.
        with self.business.lock:
            for pending in self.business.pending.values():
                if pending.get('workspace_cid') == payload['_conversation_id'] and pending['used'] is None:
                    pending['used'] = reply('这项旧方案已被后续沟通替代，请确认最新方案。')
        if saved.get('last_proposal'):
            saved['last_proposal']['status'] = 'superseded'
        observations, seen, events = [], set(), []
        visible = None
        analyzed = {}
        turn_reference = None
        selection_done = False
        deadline = time.monotonic() + 150
        saved['stage'] = 'working'
        if sum(key in payload for key in ('daily_candidate', 'daily_trial', 'market_candidate')) > 1:
            saved['stage'] = 'needs_review'
            return self.finish(reply('请一次选择一个商品或试品记录；没有保存修改。'), saved, events)
        if 'market_candidate' in payload:
            try:
                data, visible, _ = self.review_market_candidate(payload['market_candidate'], state)
                observations.append({'tool': 'review_market_candidate', 'status': 'completed', 'result': data})
                analyzed[data['shop_id']] = data
                events.append({'tool': 'review_market_candidate', 'label': '核对市场商品与来源', 'status': 'completed'})
            except (ValueError, OSError, AttributeError):
                saved['stage'] = 'needs_review'
                return self.finish(reply('市场商品或观察范围已更新，请从最新报告重新选择；没有保存修改。'), saved, events)
        elif 'daily_candidate' in payload:
            try:
                data, visible, _ = self.review_daily_candidate(payload['daily_candidate'], state)
                observations.append({'tool': 'review_daily_candidate', 'status': 'completed', 'result': data})
                analyzed[data['shop_id']] = data
                events.append({'tool': 'review_daily_candidate', 'label': '核对所选每日商品', 'status': 'completed'})
            except (ValueError, OSError, AttributeError):
                saved['stage'] = 'needs_review'
                return self.finish(reply('每日候选已更新或无法核对，请从最新简报重新选择；没有保存修改。'), saved, events)
        elif 'daily_trial' in payload:
            try:
                data, visible, _ = self.review_trial(payload['daily_trial'], state)
                observations.append({'tool': 'review_trial', 'status': 'completed', 'result': data})
                analyzed[data['shop_id']] = data
                events.append({'tool': 'review_trial', 'label': '核对所选试品与原商品', 'status': 'completed'})
            except (ValueError, OSError, AttributeError):
                saved['stage'] = 'needs_review'
                return self.finish(reply('试品版本或商品来源已更新，请读取最新试品记录后重新选择；没有保存修改。'), saved, events)
        for index in range(8):
            remaining = deadline - time.monotonic()
            if remaining <= 0: break
            try:
                context = self.context(state)
                if turn_reference is None:
                    turn_reference = {'shop': deepcopy(context.get('last_result_shop')), 'products': deepcopy(context.get('last_products', []))}
                    state['turn_reference'] = deepcopy(turn_reference)
                context['turn_reference'] = turn_reference
                if observations: context['last_results'] = []
                # Loading the local context can itself consume the turn budget.
                # Do not start a new network request with a stale allowance.
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                step = validate_step(self.service.planner.plan_workspace(payload['message'],
                    payload.get('_model_history', []), context, observations, timeout=min(60, remaining)))
            except (ValueError, RuntimeError, TimeoutError, OSError) as error:
                saved['stage'] = 'partial'
                reason = 'planning_timeout' if isinstance(error, TimeoutError) else 'planning_unavailable'
                LOG.warning('workspace stage=planning reason=%s exception=%s completed_tools=%d',
                            reason, type(error).__name__, sum(row['status'] == 'completed' for row in observations))
                message = ('模型答复等待超时，本轮尚未完成处理。' if reason == 'planning_timeout'
                           else '模型暂未返回可执行的任务步骤，本轮尚未完成处理。')
                result = visible or reply(message)
                result['continuation_notice'] = (message + '已完成的核对结果保留；没有提交新的修改。')
                result['execution_issue'] = {'stage': 'planning', 'reason': reason, 'retry_allowed': True}
                return self.finish(result, saved, events)
            if step['action'] == 'finish':
                answer = step['answer'] or '已核对本次可用信息。'
                if visible is not None and visible.get('market_report'):
                    from .agent_workspace_market import market_price_claims_conflict, verified_market_summary, ground_growth_answer
                    report = visible['market_report']
                    if market_price_claims_conflict(answer, report):
                        answer = verified_market_summary(report)
                        LOG.warning('workspace stage=market_summary reason=price_claim_conflict')
                    answer = ground_growth_answer(answer, report)
                    if market_price_claims_conflict(step['next_question'], report):
                        step['next_question'] = '接下来想先核对哪个作品或商品形态？'
                    if 'next_actions' in step:
                        step['next_actions'] = [row for row in step['next_actions'] if not any(
                            market_price_claims_conflict(row[key], report) for key in ('label', 'message'))]
                if visible is None: visible = reply(answer)
                else: visible['answer' if visible.get('assistant') or not visible.get('operation') else 'message'] = answer
                # These are validated suggestions for the UI's ordinary-message
                # buttons.  They never carry tool args, tokens or authority.
                if 'next_actions' in step:
                    visible['next_actions'] = deepcopy(step['next_actions'])
                if step['next_question']:
                    visible['next_question'] = step['next_question']
                    state['question'] = step['next_question']
                saved['stage'] = 'ready'
                self.business.conversations.append(payload['_conversation_id'], 'assistant', text(answer + '\n' + step['next_question'], 2000))
                return self.finish(visible, saved, events)
            tool, args = step['tool'], step['arguments']
            if tool == 'select_products' and selection_done:
                # One user instruction refers to the order before this turn.
                # Never reinterpret its ordinals after our own presentation changed.
                saved['stage'] = 'ready'
                visible['answer'] = '已整理本次候选商品，顺序见下方。可以继续查看详情或加入关注。'
                self.business.conversations.append(payload['_conversation_id'], 'assistant', visible['answer'])
                return self.finish(visible, saved, events)
            signature = json.dumps([tool, args], ensure_ascii=False, sort_keys=True)
            if signature in seen:
                observations.append({'tool': tool, 'status': 'failed', 'result': {'message': '这项读取已完成，使用已有结果或补问，不重复调用。'}})
                if len(observations) >= 8: break
                continue
            seen.add(signature)
            event = {'tool': tool, 'label': TOOL_SPECS[tool][0], 'status': 'running'}
            events.append(event)
            if on_event: on_event(event)
            try:
                data, candidate, prepared = self.dispatch(tool, args, payload)
                observations.append({'tool': tool, 'status': 'completed', 'result': data})
                event = {**event, 'status': 'completed'}
                if candidate is not None: visible = candidate
                if prepared:
                    saved['stage'] = 'awaiting_confirmation'
                    saved['last_proposal'] = {'tool': tool, 'changes': data.get('changes', []), 'status': 'awaiting_confirmation'}
                    if on_event: on_event(event)
                    events.append(event)
                    self.business.conversations.append(payload['_conversation_id'], 'assistant', '已整理具体修改方案，尚未保存，等待确认。')
                    return self.finish(visible, saved, events)
                if tool == 'select_products':
                    analyzed = {data['shop_id']: data}
                    selection_done = True
                if tool == 'analyze_products':
                    analyzed[data['shop_id']] = data
                    if len(analyzed) > 1:
                        state['last_observation_ids'] = []
                        saved.update(last_products=[], last_result_shop=None)
                        rows = [{'name': row['shop_name'], 'summary': row['summary'],
                                 'products': '；'.join(f"{item['index']}. {item['title']}" for item in row['products'])}
                                for row in analyzed.values()]
                        visible = reply('已分别核对这些店铺；下方汇总保留各店范围，可继续指定一家展开商品。',
                            view('directory', '跨店商品分析', [('name', '店铺'), ('summary', '核心情况'), ('products', '候选商品')], rows))
            except (ValueError, RuntimeError, OSError) as error:
                note = text(error, 240)
                LOG.warning('workspace stage=tool tool=%s exception=%s', tool, type(error).__name__)
                if not re.search(r'[\u3400-\u9fff]', note):
                    note = TOOL_SPECS[tool][0] + '暂未完成，请稍后核对本次结果。'
                data = {'message': note}
                observations.append({'tool': tool, 'status': 'failed', 'result': data})
                event = {**event, 'status': 'failed'}
                visible = reply(note)
            events.append(event)
            if on_event: on_event(event)
            # Keep only safe projections. Proposal payloads never enter this memory.
            saved['last_results'] = [{ 'tool': row['tool'], 'status': row['status'], 'result': deepcopy(row['result'])}
                                     for row in observations[-2:]]
        saved['stage'] = 'partial'
        result = visible or reply('本轮尚未完成全部步骤，已保留核对结果。请告诉我先继续哪一项。')
        result['continuation_notice'] = '本轮尚未完成全部步骤，已保留当前结果。'
        reason = 'time_budget' if time.monotonic() >= deadline else 'step_budget'
        result['execution_issue'] = {'stage': 'working', 'reason': reason, 'retry_allowed': True}
        LOG.warning('workspace stage=working reason=%s completed_tools=%d', reason,
                    sum(row['status'] == 'completed' for row in observations))
        return self.finish(result, saved, events)

    @staticmethod
    def finish(result, saved, events):
        result['execution_mode'] = 'workspace_agent_v2'
        result['agent_trace'] = events[-16:]
        result['workspace_stage'] = saved.get('stage')
        return result

    def proposal(self, proposal, payload):
        rows = [{key: text(row.get(key)) for key in ('subject', 'before', 'after', 'reason')} for row in proposal['rows']]
        result = self.business.prepare('workspace', [], proposal.get('message') or '请核对具体变化，确认后保存。',
                    workspace_cid=payload['_conversation_id'], workspace_proposal=proposal)[1]
        result.update(confirmation_label='确认保存', workspace_result=view('changes', proposal['title'],
             [('subject', '事项'), ('before', '原设置'), ('after', '新设置'), ('reason', '依据')], rows))
        return {'changes': [{**row, 'key': proposal['rows'][index]['key']} for index, row in enumerate(rows)],
                'status': 'awaiting_confirmation', 'saved': False}, result, True

    def dispatch(self, tool, args, payload):
        state = self.state(payload)
        saved = state.setdefault('workspace_state', {})
        if tool == 'market_report':
            from .agent_workspace_market import read_market_report
            return read_market_report(self, args, state)
        if tool == 'review_daily_candidate':
            return self.review_daily_candidate(args, state)
        if tool == 'review_trial':
            return self.review_trial(args, state)
        if tool == 'daily_scope_read':
            if args: raise ValueError('读取观察范围不需要参数。')
            result = self.service.daily.scope()
            rows = [{'name': name, 'scope': result['category_label'], 'status': '持续观察' if result['enabled'] else '已暂停'} for name in result['shop_names']]
            return {key: result[key] for key in ('category_label', 'shop_ids', 'shop_names', 'enabled', 'revision')}, reply('这是每日主动分析的观察清单，采集计划独立保存。',
                view('directory', '持续观察店铺', [('name', '店铺'), ('scope', '观察范围'), ('status', '状态')], rows)), False
        if tool == 'daily_report':
            if args: raise ValueError('每日简报不需要额外条件。')
            result = self.service.daily.status()
            if not result.get('report_current'):
                return {'status': result['status'], 'message': result['message']}, reply(result['message']), False
            report = result['report']
            from .agent_daily import DailyAgent
            facts = DailyAgent.model_evidence(report)
            rows = [{'name': row['shop_name'], 'date': row.get('latest_date') or '待补数据',
                     'comparison': ((row.get('selected_comparison') or {}).get('label', '暂无可比区间') +
                         (f"：{row['selected_comparison']['from_date']} → {row['selected_comparison']['to_date']}"
                          if (row.get('selected_comparison') or {}).get('from_date') and row['selected_comparison'].get('to_date') else '')),
                     'status': row.get('summary') or row.get('note') or row.get('status')}
                    for row in report['shops']]
            return {'summary': text(report['summary'], 1500), 'coverage': report.get('coverage'),
                    'shops': facts['shops'],
                    'candidates': facts['candidates'] + facts['provisional_candidates'], 'trials': facts['trials'],
                    'limitations': facts['limitations']}, reply(report['summary'],
                    view('daily', '今日多店判断', [('name', '店铺'), ('date', '完整数据日期'), ('comparison', '比较口径'), ('status', '核对情况')], rows)), False
        if tool == 'system_capabilities':
            if args: raise ValueError('能力查询不需要参数。')
            rows = [{'name': row['label'], 'mode': {'read': '可查询', 'prepare': '可确认后执行', 'navigate': '打开模块'}[row['mode']],
                     'description': row['description']} for row in self.capabilities()]
            return {'capabilities': self.capabilities()}, reply('我可以查询业务资料、准备并执行已接通的修改，具体能力如下。', view('capabilities', '可以交给我处理的事项',
                  [('name', '功能'), ('mode', '处理方式'), ('description', '范围')], rows)), False
        if tool == 'list_shops':
            result = self.data.directory(args)
            data = project_shops(result)
            saved['directory'] = data
            rows = [{'name': row['shop_name'], 'category': (row.get('current_category') or {}).get('label', '待核验'),
                     'status': '已删除' if row['is_deleted'] else '关联入口 · 同店待核验' if row.get('association_review_required') else '已核验' if row['identity_verified'] else '身份待核验'} for row in result['shops']]
            message = (f'整理了 {result["total"]} 个店铺入口，另有 {result["associated_entry_count"]} 条关联来源已收起展示。'
                       if result.get('associated_entry_count') else f'找到 {result["total"]} 家店铺。')
            if result.get('truncated'):
                message += f'本页第{result["offset"] + 1}至{result["offset"] + result["returned_count"]}项，共{result["total"]}项。'
            if result.get('for_collection'):
                message += '名单保留各个准确来源；关联入口是否同店仍需核对，尚未启动采集。'
            return data, reply(message, view('directory', '店铺目录', [('name', '店铺'), ('category', '当前分类'), ('status', '状态')], rows)), False
        if tool == 'verify_shops':
            result = self.data.verify_shops(args)
            rows = [{'name': row['shop_name'], 'category': row['category'], 'sources': row['source_count'],
                     'status': '来源已核验 · 同店待确认' if row['review_required'] else '身份与分类一致'}
                    for row in result['rows']]
            observation = {key: deepcopy(value) for key, value in result.items() if key != 'rows'}
            observation['rows'] = [{key: deepcopy(row[key]) for key in ('shop_name', 'category', 'source_count',
                 'review_required', 'same_store_identity_verified', 'source_evidence_verified')}
                 for row in result['rows']]
            return observation, reply(result['message'], view('directory', '店铺验证结果',
                [('name', '店铺'), ('category', '分类'), ('sources', '入口数'), ('status', '核验情况')], rows)), False
        if tool == 'inspect_shop_products':
            result = self.data.shop_evidence(args)
            # Allow a second batch to complete the same source-backed review.
            previous = saved.get('category_evidence')
            if previous and previous.get('snapshot') == result.get('snapshot') and previous.get('management_revision') == result.get('management_revision'):
                merged = {row['shop_id']: row for row in previous['shops']}
                merged.update({row['shop_id']: row for row in result['shops']})
                evidence = {**result, 'shops': list(merged.values())}
            else: evidence = result
            saved['category_evidence'] = evidence
            data = project_shops(result, evidence=True)
            rows = [{'name': row['shop_name'], 'category': (row.get('current_category') or {}).get('label', '待核验'),
                     'date': (row.get('reference') or {}).get('date', '无完整记录'),
                     'evidence': '；'.join(text(item['title'], 100) for item in row.get('evidence', [])[:3]) or '缺少可核验的商品记录'} for row in result['shops']]
            return data, reply('已读取代表商品，正在按实际经营内容核对分类。', view('category_review', '分类核查依据',
                [('name', '店铺'), ('category', '当前分类'), ('date', '数据日期'), ('evidence', '代表商品')], rows,
                '依据最近完整记录的商品抽样；混合经营或资料不足的店铺保留待核验。')), False
        if tool == 'propose_category_changes':
            result = self.data.category_proposal(args, saved.get('category_evidence'))
            if not result.get('server_payload'):
                return {'message': result['message'], 'changes': []}, reply(result['message']), False
            proposal = self.actions.prepare('category_set_many', {}, {'category_proposal': result})
            # Surface concise real title evidence along with the model explanation.
            by_shop = {row['shop_id']: row for row in result['rows']}
            public_proposal = deepcopy(proposal)
            for row in public_proposal['rows']:
                source = by_shop.get(row['key'], {})
                row['reason'] = text(row['reason'] + ' 依据：' + '；'.join(item['title'] for item in source.get('evidence', [])[:2]))
            # The action service retains its original signed proposal. Public enrichment is separate.
            result_data, shown, prepared = self.proposal(proposal, payload)
            shown['workspace_result'] = view('changes', proposal['title'], [('subject', '店铺'), ('before', '原分类'), ('after', '建议分类'), ('reason', '商品依据')], public_proposal['rows'])
            evidence = saved['category_evidence'].get('shops', [])
            lacking = [row['shop_name'] for row in evidence if not row.get('evidence')]
            shown['workspace_result']['summary'] = f'已核对{len(evidence)}家店的可用记录；基于代表商品，建议调整{len(public_proposal["rows"])}家，尚未保存。' + (' 缺商品证据待核验：' + '、'.join(lacking) if lacking else '')
            return result_data, shown, prepared
        if tool in ('category_set_many', 'category_rename', 'schedule_prepare', 'watchlist_prepare', 'shop_change', 'daily_scope_prepare', 'trial_prepare'):
            if tool == 'category_set_many':
                # Content-based judgments must use verified evidence, never an invented assignment.
                speech = payload['message'] + '\n' + '\n'.join(row['text'] for row in payload.get('_model_history', []) if row['role'] == 'user')
                directory = self.data.directory({})
                by_id = {row['shop_id']: row for row in directory['shops']}
                for change in args.get('changes', []):
                    shop = by_id.get(change.get('shop_id'))
                    if not shop or shop['shop_name'] not in speech or change.get('category', '') not in speech:
                        raise ValueError('需要判断分类时先读取真实商品并提出有证据的建议；明确归类请说明店铺和目标分类。')
            proposal = self.actions.prepare(tool, args, state)
            return self.proposal(proposal, payload)
        if tool in ('trial_read', 'trial_preview'):
            result = self.actions.prepare(tool, args, state)
            from .agent_trial_bridge import model_trial_result
            return model_trial_result(result), reply(result.get('summary') or result.get('message') or '已核对试卖记录。',
                view('trials', result.get('title') or '成本与试卖判断', [('subject', '事项'), ('before', '原值'), ('after', '当前值'), ('reason', '判断依据')], result.get('rows', []))), False
        if tool in ('schedule_read', 'watchlist_read'):
            result = self.actions.prepare(tool, args, state)
            return self.present_read(tool, result)
        if tool == 'category_create':
            name = args.get('name')
            if type(name) is not str or not name.strip(): raise ValueError('请提供新分类的名称。')
            directory, _ = self.service.operations.catalog()
            result = self.business.prepare('manage', [], f'新增分类「{name}」，请确认。', workspace_cid=payload['_conversation_id'],
                   payload={'operation': 'category_create', 'category_name': name, 'expected_revision': directory['management_revision']})[1]
            result['workspace_result'] = view('changes', '新增分类', [('subject', '事项'), ('before', '原设置'), ('after', '新设置')],
                                             [{'subject': '分类', 'before': '未创建', 'after': name}])
            result['confirmation_label'] = '确认保存'
            return {'changes': [{'subject': '分类', 'before': '未创建', 'after': name}]}, result, True
        if tool == 'analyze_products': return self.analyze(args, state)
        if tool == 'select_products': return self.select_products(args, state)
        if tool == 'prepare_collection':
            ids = args.get('shop_ids')
            if type(ids) is not list or not 1 <= len(ids) <= 50 or len(ids) != len(set(ids)):
                raise ValueError('请选择具体要采集的店铺。')
            _, shops = self.service.operations.catalog()
            if any(sid not in shops for sid in ids): raise ValueError('采集店铺身份需要重新核对。')
            targets = [self.service.operations.public_target(shops[sid]) for sid in ids]
            identities = {sid: sorted(shops[sid]['identities']) for sid in ids}
            result = self.business.prepare('workspace_collect', targets, '准备采集以下店铺的商品和主图，确认后按顺序执行。',
                      workspace_cid=payload['_conversation_id'], identities=identities)[1]
            if not result.get('duplicate_checks'):
                result['confirmation_label'] = '确认采集'
            return {'shops': [row['shop_name'] for row in targets], 'status': 'awaiting_confirmation',
                    'existing_shops': result.get('duplicate_checks', []),
                    'notice': result.get('duplicate_notice', '')}, result, True
        if tool == 'collection_status':
            sid = args.get('shop_id')
            if not sid and state.get('operation_request'):
                result = self.service.operations.result(state['operation_request'])[1]
                return {'status': result['status'], 'message': text(result.get('message'))}, result, False
            _, shops = self.service.operations.catalog()
            if sid not in shops: raise ValueError('请明确要查看进度的店铺。')
            target = self.service.operations.public_target(shops[sid])
            row = self.service.operations.call('status', target, 'shop')
            result = {'operation': True, 'status': 'completed', 'message': '已读取实际采集状态。', 'targets': [target], 'rows': [row]}
            job = row.get('job') or {}
            return {'shop_name': target['shop_name'], 'status': job.get('status'), 'message': text(job.get('message'))}, result, False
        if tool == 'retry_collection':
            result = self.business.retry(state.get('operation_request'))[1]
            token = result.get('confirmation_token')
            if token in self.business.pending:
                self.business.pending[token]['workspace_cid'] = payload['_conversation_id']
            return {'status': result.get('status'), 'message': text(result.get('message', result.get('answer')))}, result, bool(token)
        if tool == 'open_module':
            module = args.get('module')
            if module == 'manage':
                # Compatibility with earlier planner replies: management now
                # stays in this conversation rather than reopening the old modal.
                return self.dispatch('list_shops', {'include_deleted': True}, payload)
            if module not in ('add', 'collection', 'batch', 'products', 'archive', 'trends', 'profit', 'research'):
                raise ValueError('模块尚未接通。')
            if module in ('collection', 'products', 'archive', 'trends', 'profit'):
                sid = state.get('query_shop_id') or state.get('shop_id')
                catalog = self.data._catalog()
                target = next((row for row in catalog['shops'] if row['shop_id'] == sid
                               and row['identity_verified'] and not row['is_deleted']), None)
                if target is None:
                    return {'requested_module': module, 'navigation_ready': False, 'saved': False}, reply(
                        '请先告诉我要查看哪家店铺，或让我列出店铺供你选择。'), False
                # Navigation scope is presentation context only. It is neither
                # a collection target authorization nor a write confirmation.
                navigation = {'navigation_shop_id': target['shop_id']}
                return {'requested_module': module, 'navigation_ready': True, 'saved': False, **navigation}, reply(
                    f'可以从下方打开「{target["shop_name"]}」的对应模块继续处理，这一步尚未保存更改。',
                    tool=module, **navigation), False
            return {'requested_module': module, 'navigation_ready': True, 'saved': False}, reply('可以从下方打开对应模块继续处理，这一步尚未保存更改。', tool=module), False
        raise ValueError('这项工具尚未接通。')

    def present_read(self, tool, result):
        if tool == 'schedule_read':
            plan = result.get('plan', result)
            targets = plan.get('targets', [])
            data = {'time': plan.get('time'), 'enabled': plan.get('enabled'), 'blocked': plan.get('blocked'),
                    'targets': [{key: row.get(key) for key in ('shop_id', 'shop_name')} for row in targets]}
            rows = [{'name': row['shop_name'], 'time': data['time'], 'status': '异常暂停' if data['blocked'] else '已启用' if data['enabled'] else '已暂停'} for row in data['targets']]
            return data, reply('这是当前保存的每日采集计划。' if targets else '还没有保存每日采集店铺清单。',
                view('schedule', '每日采集计划', [('name', '店铺'), ('time', '北京时间'), ('status', '状态')], rows)), False
        entries = result.get('items', result.get('entries', []))
        if isinstance(entries, dict): entries = list(entries.values())
        directory = self.data.directory({'include_deleted': True})
        names = {row['shop_id']: row['shop_name'] + ('（已删除）' if row['is_deleted'] else '') for row in directory['shops']}
        entries = [{**row, 'shop_name': names.get(row.get('shop_id'), '店铺待核验')} for row in entries]
        rows = [{'name': text(row.get('shop_name')), 'product': text(row.get('title')), 'date': text(row.get('created_at', row.get('added_at')))} for row in entries]
        data = {'items': [{key: row.get(key) for key in ('shop_id', 'shop_name', 'observation_id', 'run_id', 'title')} for row in entries]}
        return data, reply(f'当前保存了 {len(entries)} 项商品关注。', view('watchlist', '商品关注', [('name', '店铺'), ('product', '商品'), ('date', '加入时间')], rows)), False

    def analyze(self, args, state):
        from .agent_assistant import _brief_result
        from .agent_service import execute_plan
        from .agent_local import _plan
        from .shop_management import require_active_shop
        sid, focus = args.get('shop_id'), args.get('focus', 'brief')
        _, shops = self.service.operations.catalog()
        if sid not in shops: raise ValueError('请从真实目录选择要分析的店铺。')
        require_active_shop(self.service.project, sid)
        query = self.service.query()
        limit = args.get('limit', 5)
        if type(limit) is not int or not 1 <= limit <= 10: raise ValueError('商品数量应为一到十项。')
        if focus in ('brief', 'previous', 'yesterday', 'day_before'):
            result = _brief_result(query, sid, {'comparison': 'recent' if focus == 'brief' else focus, 'limit': limit})
        elif focus in ('sales', 'search'):
            result = execute_plan(query, sid, {**_plan('search', sales_min=args.get('sales_min'),
                 sales_max=args.get('sales_max'), limit=limit), 'terms': args.get('terms', [])})
        elif focus == 'card':
            index = args.get('index')
            ids = state.get('last_observation_ids', []) if state.get('last_query_shop') == sid else []
            if type(index) is not int or not 1 <= index <= len(ids): raise ValueError('这款商品不在上一答中，请先查询商品。')
            result = execute_plan(query, sid, _plan('card', observation_id=ids[index-1]))
        else: raise ValueError('请选择近况、昨日、前日、销量筛选或商品详情。')
        products = []
        insight = result.get('insight', {})
        candidates = {row['observation_id']: row for row in insight.get('candidates', [])}
        for index, oid in enumerate(result.get('observation_ids', [])):
            card = query.card(sid, oid)['card']
            product = {'index': index + 1, 'observation_id': oid, 'title': text(card.get('title'), 200),
                       'sales': text(card.get('sales_raw')), 'price': text(card.get('price_raw'))}
            if oid in candidates:
                product['growth'] = {key: candidates[oid].get(key) for key in ('delta', 'growth_rate', 'reason', 'identity_confirmed', 'previous_value', 'current_value', 'previous_observation_id', 'from_date', 'to_date', 'basis')}
            products.append(product)
        data = {'shop_id': sid, 'shop_name': shops[sid]['shop_name'], 'summary': text(result['answer'], 1200),
                'products': products, 'comparison': insight.get('comparison'),
                'top_sales': [{key: text(row.get(key), 240) if key == 'title' else row.get(key)
                               for key in ('observation_id', 'title', 'value', 'reason')} for row in insight.get('top_sales', [])[:limit]],
                'limitations': insight.get('limitations', [])[:4],
                'comparisons': [{key: row.get(key) for key in ('label', 'from_date', 'to_date', 'state', 'note')} for row in insight.get('comparisons', [])]}
        state.update(query_shop_id=sid, last_query_shop=sid, last_observation_ids=result.get('observation_ids', []), snapshot_reference=query._snapshot)
        if insight: state['last_insight'] = deepcopy(insight)
        state['workspace_state'].update(last_products=products, last_result_shop={'shop_id': sid, 'shop_name': shops[sid]['shop_name']})
        state['_workspace_product_result'] = deepcopy(result)
        return data, result, False

    def review_daily_candidate(self, args, state):
        daily = getattr(self.service, 'daily', None)
        if daily is None:
            raise ValueError('每日观察尚未接入。')
        candidate = daily.candidate(args)
        sid, oid = candidate['shop_id'], candidate['observation_id']
        state.update(query_shop_id=sid, last_query_shop=sid, last_observation_ids=[oid])
        data, result, prepared = self.analyze({'shop_id': sid, 'focus': 'card', 'index': 1}, state)
        if data['products']:
            data['products'][0]['growth'] = deepcopy(candidate.get('growth', {}))
            state['workspace_state']['last_products'] = deepcopy(data['products'])
        return data, result, prepared

    def review_market_candidate(self, args, state):
        from .agent_workspace_market import verify_market_candidate
        reference = verify_market_candidate(self, args, state)
        sid, oid = reference['shop_id'], reference['observation_id']
        # Validate into an isolated state first so failed/stale clicks cannot
        # replace the current product or acquire any operation authority.
        bound = deepcopy(state)
        bound.update(query_shop_id=sid, last_query_shop=sid, last_observation_ids=[oid])
        data, result, prepared = self.analyze({'shop_id': sid, 'focus': 'card', 'index': 1}, bound)
        if (result.get('observation_ids') != [oid] or result.get('snapshot') != reference['snapshot']
                or self.service.query()._snapshot != reference['snapshot']):
            raise ValueError('商品资料已变化，请从最新市场报告重新选择。')
        # Recheck scope too: a category/profile change during card construction
        # must not turn a stale report click into an accepted business object.
        if verify_market_candidate(self, args, state) != reference:
            raise ValueError('商品范围已变化，请重新选择。')
        workspace = bound.pop('workspace_state', {})
        state.setdefault('workspace_state', {}).clear()
        state['workspace_state'].update(workspace)
        state.update(bound)
        data['market_source'] = {'scope_label': text(reference['scope_label'], 80), 'run_id': reference['run_id']}
        return data, result, prepared

    def review_trial(self, args, state):
        reference = self.actions.trials.review_reference(args)
        sid, oid = reference['shop_id'], reference['observation_id']
        # Validate and construct the exact original card in a private copy.
        # A stale/foreign trial must not replace the conversation's references.
        bound = deepcopy(state)
        bound.update(query_shop_id=sid, last_query_shop=sid, last_observation_ids=[oid])
        data, result, prepared = self.analyze({'shop_id': sid, 'focus': 'card', 'index': 1}, bound)
        if (result.get('observation_ids') != [oid] or result.get('snapshot') != reference['snapshot']
                or self.service.query()._snapshot != reference['snapshot']):
            raise ValueError('原商品资料已变化，请重新核对试品记录。')
        # Keep the run loop's existing workspace_state reference alive.
        # Replacing it here would leave the loop writing results to an old dict.
        workspace = bound.pop('workspace_state', {})
        state.setdefault('workspace_state', {}).clear()
        state['workspace_state'].update(workspace)
        state.update(bound)
        data['trial'] = deepcopy(reference['trial'])
        data['summary'] = reference['trial']['summary']
        result['answer'] = '已核对这份试品及原商品。' + reference['trial']['summary'] + '。实际结果来自你的录入，不代表平台核验；尚未保存修改。'
        return data, result, prepared

    def select_products(self, args, state):
        from .agent_decision import build_decision
        from .shop_management import require_active_shop
        sid, ids = args.get('shop_id'), args.get('observation_ids')
        original = state.get('_workspace_product_result')
        if (sid != state.get('last_query_shop') or not original
                or type(ids) is not list or not 1 <= len(ids) <= 20
                or any(type(oid) is not int for oid in ids) or len(ids) != len(set(ids))
                or any(oid not in state.get('last_observation_ids', []) for oid in ids)):
            raise ValueError('请先查询这家店的真实商品，再从已返回的商品中选择。')
        require_active_shop(self.service.project, sid)
        query = self.service.query()
        if original.get('snapshot') != query._snapshot:
            raise ValueError('商品资料已更新，请重新查询后整理候选。')
        for oid in ids: query.card(sid, oid)
        result = deepcopy(original)
        result.update(observation_ids=ids[:], selection_applied=True)
        result.pop('next_actions', None)
        insight = result.get('insight')
        if insight:
            candidates = {row['observation_id']: row for row in insight['candidates']}
            insight['candidates'] = [candidates[oid] for oid in ids if oid in candidates]
            insight['observation_ids'] = ids[:]
            insight['decision'] = build_decision(insight)
            insight['next_question'] = insight['decision']['next_question']
            result['next_question'] = insight['next_question']
            result['answer'] = insight['decision']['headline']
            state['last_insight'] = deepcopy(insight)
        saved = state['workspace_state']
        products = {row['observation_id']: row for row in saved['last_products']}
        saved['last_products'] = [{**products[oid], 'index': index + 1} for index, oid in enumerate(ids)]
        state['last_observation_ids'] = ids[:]
        state['_workspace_product_result'] = deepcopy(result)
        data = {'shop_id': sid, 'shop_name': saved['last_result_shop']['shop_name'],
                'summary': text(result['answer'], 1200), 'products': deepcopy(saved['last_products']),
                'selection_applied': True}
        return data, result, False

    def apply(self, proposal, cid):
        result = self.actions.apply(proposal)
        state = self.business.conversations.sessions.get(cid)
        if state:
            saved = state.setdefault('workspace_state', {})
            saved['last_proposal'] = None
            saved['stage'] = 'saved' if result.get('verified') else 'needs_review'
            saved['last_results'] = [{'tool': proposal['kind'], 'result': {'message': text(result.get('message')), 'verified': bool(result.get('verified'))}}]
            self.business.conversations.append(cid, 'assistant', text(result.get('message'), 1000))
        rows = [{key: text(row.get(key)) for key in ('subject', 'before', 'after', 'reason')} for row in proposal['rows']]
        return reply(result.get('message') or '保存状态尚未核实。', view('changes', '已核实保存结果' if result.get('verified') else '保存结果待核实',
             [('subject', '事项'), ('before', '原设置'), ('after', '已保存' if result.get('verified') else '原计划设置'), ('reason', '说明')], rows),
             business_data_written=bool(result.get('business_data_written')), verified=result.get('verified') is True)
