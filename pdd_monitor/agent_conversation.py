"""Ephemeral, server-owned dialogue memory; never a source of tool authority."""
from copy import deepcopy
import re
import secrets
import threading
import time

TOKEN = re.compile(r'[0-9a-f]{48}')
OWNERS = {'chat': '工作搭档', 'collect': '采集助手', 'status': '采集助手', 'retry': '采集助手',
          'query': '选品助手', 'batch': '采集助手', 'category_create': '店铺管家',
          'category_set': '店铺管家', 'directory': '店铺管家', 'open': '工作搭档', 'workspace': '工作搭档'}


class Conversations:
    def __init__(self, memory=None):
        self.lock = threading.RLock()
        self.sessions = {}
        self.references = {}
        self.tasks = {}
        self.plans = {}
        self.memory = memory

    def open(self, token=None, shop_id=None):
        with self.lock:
            now = time.monotonic()
            self.sessions = {key: row for key, row in self.sessions.items() if now - row['updated'] < 1800}
            self.references = {key: cid for key, cid in self.references.items() if cid in self.sessions}
            self.tasks = {key: row for key, row in self.tasks.items() if row['conversation_id'] in self.sessions}
            self.plans = {key: row for key, row in self.plans.items() if row['conversation_id'] in self.sessions}
            if token is not None:
                if type(token) is not str or not TOKEN.fullmatch(token):
                    raise ValueError('对话已失效，请开始新对话。')
                if token not in self.sessions:
                    restored = self.memory.load(token) if self.memory else None
                    if restored is None:
                        raise ValueError('对话已过期或服务已更新，请开始新对话。')
                    self.sessions[token] = {'shop_id': None, 'updated': now, 'history': [],
                        'goal': '', 'owner': '工作搭档', 'status': 'waiting', 'follow_up': '',
                        'follow_up_status': '', 'operation_request': None, **restored, '_workspace_restored': True}
                state = self.sessions[token]
                if shop_id is not None and state['shop_id'] not in (None, shop_id):
                    raise ValueError('已切换店铺，请开始新对话。')
                if state['shop_id'] is None and shop_id is not None:
                    state['shop_id'] = shop_id
                state['updated'] = now
                return token
            if len(self.sessions) >= 60:
                raise ValueError('对话较多，请稍后再试。')
            token = secrets.token_hex(24)
            self.sessions[token] = {'shop_id': shop_id, 'updated': now, 'history': [],
                                    'goal': '', 'owner': '工作搭档', 'status': 'waiting',
                                    'follow_up': '', 'follow_up_status': '', 'operation_request': None}
            return token

    def append(self, token, role, text):
        with self.lock:
            state = self.sessions.get(token)
            if state is None or not text:
                return
            state['history'].append({'role': role, 'text': text[:2000]})
            state['history'] = state['history'][-12:]
            state['updated'] = time.monotonic()

    def history(self, token):
        with self.lock:
            return deepcopy(self.sessions[token]['history'])

    def persist(self, token):
        if self.memory is None: return
        with self.lock:
            state = self.sessions.get(token)
            if state is not None:
                try: self.memory.save(token, state)
                except (OSError, ValueError):
                    # A failed memory save cannot change a completed business action.
                    state['memory_unavailable'] = True

    def bind(self, token, result):
        with self.lock:
            state = self.sessions[token]
            existing_task = result.get('request_id') in self.tasks
            existing_reference = result.get('request_id') in self.references
            for key in ('request_id', 'dialogue_token', 'confirmation_token'):
                reference = result.get(key)
                if type(reference) is str and TOKEN.fullmatch(reference):
                    self.references[reference] = token
                    if key != 'request_id' and reference not in self.plans:
                        self.plans[reference] = {key: deepcopy(state.get(key)) for key in
                            ('goal', 'owner', 'follow_up', 'follow_up_status', 'question', 'task_kind')}
                        self.plans[reference]['conversation_id'] = token
            if result.get('operation') and result.get('request_id'):
                if result['request_id'] not in self.tasks:
                    state['operation_request'] = result['request_id']
                    state['active_query_request'] = None
                    self.tasks[result['request_id']] = {key: deepcopy(state.get(key)) for key in
                        ('goal', 'owner', 'follow_up', 'follow_up_status', 'question', 'operation_request')}
                    self.tasks[result['request_id']].update(conversation_id=token, task_kind=state.get('task_kind', 'collect'))
            elif result.get('request_id') and result.get('status') == 'running' and not existing_reference:
                state['active_query_request'] = result['request_id']
            if result.get('dialogue_token'):
                state['dialogue_token'] = result['dialogue_token']
            if result.get('confirmation_token'):
                state['confirmation_token'] = result['confirmation_token']
            targets = result.get('targets', [])
            if result.get('operation') and len(targets) == 1 and not existing_task and state.get('task_kind') != 'workspace':
                state['query_shop_id'] = targets[0].get('shop_id')

    def restore_plan(self, token, reference):
        with self.lock:
            saved = self.plans.get(reference)
            if saved and saved['conversation_id'] == token:
                self.sessions[token].update({key: deepcopy(value) for key, value in saved.items() if key != 'conversation_id'})

    def record_query(self, token, result, reference=None):
        with self.lock:
            scope, ids = result.get('scope') or {}, result.get('observation_ids')
            if (result.get('status') != 'completed' or result.get('assistant') or type(ids) is not list
                    or len(ids) > 20 or any(type(oid) is not int for oid in ids)
                    or type(scope.get('shop_id')) is not str):
                return
            state = self.sessions[token]
            state.update(query_shop_id=scope['shop_id'], last_query_shop=scope['shop_id'], last_observation_ids=list(ids))
            if result.get('insight'):
                state['last_insight'] = deepcopy(result['insight'])
            elif state.get('last_insight', {}).get('shop_id') != scope['shop_id']:
                state.pop('last_insight', None)
            question = result.get('next_question')
            if reference and state.get('remembered_query') != reference:
                state['remembered_query'] = reference
                state['question'] = question if type(question) is str else ''
                if state['question']:
                    # Only the question and a fixed completion abstraction go
                    # into dialogue memory. Product evidence stays local.
                    self.append(token, 'assistant', '已核对本店已有记录并返回实际结果。' + state['question'])

    def owner_of(self, reference):
        with self.lock:
            return self.references.get(reference)

    def decorate(self, token, result):
        with self.lock:
            state = self.sessions.get(token)
            if not state:
                return result
            value = deepcopy(result)
            self.bind(token, value)
            if value.get('operation') and value.get('request_id') in self.tasks:
                state = self.tasks[value['request_id']]
            status = value.get('status', 'completed')
            stage = {'awaiting_choice': 'waiting', 'awaiting_confirmation': 'waiting',
                     'running': 'running', 'cancelling': 'running', 'paused': 'blocked',
                     'clarify': 'waiting', 'failed': 'blocked', 'cancelled': 'cancelled'}.get(status, 'completed')
            if state.get('question') and not value.get('operation') and status == 'completed': stage = 'waiting'
            follow = state.get('follow_up') if value.get('operation') else ''
            steps = [{'label': '确认需求与目标', 'status': 'waiting' if stage == 'waiting' else 'completed'}]
            if value.get('operation') and value.get('targets'):
                label = {'status': '查看实际任务进度', 'category_set': '保存店铺分类',
                         'category_create': '新增店铺分类'}.get(state.get('task_kind'),
                         '采集商品与主图' if value.get('kind', 'shop') == 'shop' else '执行已确认事项')
                steps.append({'label': label,
                              'status': 'completed' if status == 'completed' else 'running' if stage == 'running' else 'waiting'})
            if follow:
                follow_status = state.get('follow_up_status') or 'waiting'
                value['follow_up_status'] = follow_status
                steps.append({'label': '查看热销商品' if follow == 'sales' else '查看增长线索',
                              'status': 'completed' if follow_status == 'completed' else 'running' if follow_status == 'running' else 'blocked' if follow_status == 'blocked' else 'waiting'})
                if follow_status == 'running': stage = 'running'
                if follow_status == 'blocked': stage = 'blocked'
                if state.get('analysis_result'):
                    value['analysis_result'] = deepcopy(state['analysis_result'])
            value['conversation_id'] = token
            value['task_brief'] = {'goal': state['goal'] or '一起明确这次要完成的工作',
                                   'owner': state['owner'], 'status': stage, 'steps': steps}
            if value.get('agent_trace') and not value.get('operation'):
                traced = [{'label': row['label'], 'status': row['status'] if row['status'] in ('running', 'completed') else 'blocked'}
                          for row in value['agent_trace'] if type(row) is dict and type(row.get('label')) is str and row.get('status') in ('running', 'completed', 'failed')]
                latest_steps = {}
                for step in traced:
                    latest_steps[step['label']] = step
                value['task_brief']['steps'] = list(latest_steps.values())[-6:]
                value['task_brief']['status'] = ('running' if value.get('status') == 'running' else
                    'blocked' if value.get('agent_run', {}).get('status') == 'partial' or value.get('workspace_stage') == 'partial'
                    else 'waiting' if state.get('question') else 'completed')
            if state.get('question') and not value.get('operation'):
                value['task_brief']['next_question'] = state['question'][:240]
            if value.get('operation') and status in ('running', 'paused', 'cancelling'):
                value['next_actions'] = [{'label': '查看进度', 'message': '查看采集进度'}]
            return value
