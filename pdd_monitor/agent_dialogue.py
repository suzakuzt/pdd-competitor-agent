"""Bounded guided conversation; choices never execute until explicitly confirmed."""
from copy import deepcopy
import re
import secrets
import time

TOKEN = re.compile(r'[0-9a-f]{48}')
CHOICE = re.compile(r'[0-9a-f]{24}')
YES = {'确认', '确认采集', '确认更新', '确认执行', '好的', '好', '可以', '开始', '开始吧', '就这个', '执行', '开始采集'}
NO = {'取消', '先不采集', '不采集了', '暂时不要', '不了', '算了'}


class AgentDialogue:
    def __init__(self, operations):
        self.operations = operations
        self.sessions = {}

    def new(self, value):
        now = time.monotonic()
        self.sessions = {key: row for key, row in self.sessions.items() if now - row['created'] < 900}
        if len(self.sessions) >= 60:
            raise ValueError('待处理对话较多，请稍后再试。')
        token = secrets.token_hex(24)
        self.sessions[token] = dict(value, created=now, used=None)
        return token

    def public(self, token, message=None):
        session = self.sessions[token]
        value = {'operation': True, 'status': session['phase'], 'dialogue_token': token,
                 'message': message or session['message'], 'targets': deepcopy(session.get('targets', [])), 'rows': []}
        if session['phase'] == 'awaiting_choice':
            value['choices'] = [{key: row[key] for key in ('id', 'label', 'note', 'type')} for row in session['choices']]
            if session.get('allow_multiple'):
                value['allow_multiple'] = True
        elif session['phase'] == 'awaiting_confirmation':
            value.update(confirmation_token=token, confirmation_label='确认采集' if len(value['targets']) == 1
                         else f'确认采集 {len(value["targets"])} 家', scope_note='采集商品和主图，核验保存后更新页面。')
            from .agent_duplicate import duplicate_confirmation
            duplicate = duplicate_confirmation(self.operations.collection, value['targets'])
            value.update(duplicate)
            if duplicate:
                value['message'] += ' ' + duplicate['duplicate_notice']
        return 200, value

    @staticmethod
    def identity(item):
        return {'shop_id': item['shop_id'], 'shop_name': item['shop_name'],
                'identities': sorted(item['identities']),
                'onboardings': sorted(item['onboarding_ids']) if not item['has_history'] else []}

    def offer(self, directory, shops, *, action='start', candidates=None, allow_multiple=False,
              scope_category_id=None, message=None, notes=None):
        if type(allow_multiple) is not bool or allow_multiple and action != 'start':
            raise ValueError('本次操作不支持多选店铺。')
        if message is not None and (type(message) is not str or not message.strip() or len(message) > 1000):
            raise ValueError('店铺选择说明无效。')
        if notes is not None and (type(notes) is not dict or len(notes) > 50 or any(
                type(key) is not str or type(value) is not str or len(value) > 400 for key, value in notes.items())):
            raise ValueError('店铺选择摘要无效。')
        if scope_category_id is not None and (type(scope_category_id) is not str or scope_category_id not in
                {row['id'] for row in directory.get('shop_categories', [])}):
            return self.operations.clarify('该分类已变化，请重新核对店铺分类。')
        items = list(shops.values()) if candidates is None else list(candidates)
        if scope_category_id is not None:
            items = [row for row in items if scope_category_id in row['categories']]
        # All rendered choices derive from this same resolved catalog. Reject
        # duplicate aliases instead of allowing two choices for one collection.
        if allow_multiple or scope_category_id is not None:
            if len({row['shop_id'] for row in items}) != len(items) or any(
                    row['shop_id'] not in shops or self.identity(shops[row['shop_id']]) != self.identity(row)
                    for row in items):
                return self.operations.clarify('店铺清单已变化，请重新核对后选择。')
        if not items:
            return self.operations.clarify('还没有可选的已核验店铺，先在「添加店铺」完成店铺识别，我再帮你安排采集。')
        if len(items) > 50:
            return self.operations.clarify('可选店铺较多，请先说具体分类，我再列出店铺供你确认。')
        choices = []
        if candidates is None and action == 'start' and not allow_multiple:
            for category in directory.get('shop_categories', [])[:50]:
                selected = sorted([row for row in items if category['id'] in row['categories']], key=lambda row: row['shop_name'])
                if selected and len(selected) <= 50:
                    choices.append({'id': secrets.token_hex(12), 'type': 'category', 'label': category['label'],
                                    'note': f'{len(selected)} 家店 · 逐店采集', 'category_id': category['id'],
                                    'targets': [self.identity(row) for row in selected]})
        for item in sorted(items, key=lambda row: row['shop_name']):
            labels = [row['label'] for row in directory.get('shop_categories', []) if row['id'] in item['categories']]
            note = ' · '.join(labels + ['已有商品记录' if item['has_history'] else '已核验 · 首次采集'])
            if notes and notes.get(item['shop_id']):
                note = ' · '.join(labels + [notes[item['shop_id']].strip()])
            choice = {'id': secrets.token_hex(12), 'type': 'shop', 'label': item['shop_name'],
                      'note': note, 'targets': [self.identity(item)]}
            if scope_category_id is not None:
                choice['scope_category_id'] = scope_category_id
            choices.append(choice)
        message = message or ('选择这次要采集的店铺，我会先给你确认清单。' if allow_multiple else
                   '这次想采集哪家店？选一家，或按分类逐店采集，我会先给你确认清单。' if action == 'start' else '想查看哪家店的采集进度？')
        token = self.new({'phase': 'awaiting_choice', 'action': action, 'choices': choices,
                          'message': message, 'allow_multiple': allow_multiple})
        return self.public(token)

    def begin(self, message, directory, shops):
        from .agent_operations import clean_instruction
        text = clean_instruction(message)
        if re.fullmatch(r'(?:我想|我要|我需要)?(?:开始|先)?(?:采集|采集店铺|采集商品|采集数据|更新|更新店铺|更新数据|更新店铺数据)', text):
            return self.offer(directory, shops)
        if re.fullmatch(r'(?:查|查看|查询)(?:采集)?进度|采集进度', text):
            return self.offer(directory, shops, action='status')
        return None

    def unresolved(self, message, directory, shops):
        from .agent_operations import clean_instruction, display_selector
        text = clean_instruction(message)
        match = re.fullmatch(r'(?:开始|先)?采集\s*([\w\u4e00-\u9fff ·-]{1,80})', text)
        if not match or re.search(r'当前|其他|第[一二三四五六七八九十\d]|不要|不执行|删除|并|例如|示例', match[1]):
            return None
        selector = display_selector(match[1])
        candidates = [row for row in shops.values()
                      if any(selector in display_selector(name) for name in row['names'])]
        return self.offer(directory, shops, candidates=candidates) if candidates else None

    def choose(self, payload):
        if (type(payload) is not dict or set(payload) not in ({'token', 'option'}, {'token', 'options'})
                or type(payload['token']) is not str or not TOKEN.fullmatch(payload['token'])):
            raise ValueError('店铺选项无效，请重新选择。')
        multiple = 'options' in payload
        option_ids = payload['options'] if multiple else [payload['option']]
        if (type(option_ids) is not list or not 1 <= len(option_ids) <= 50
                or any(type(option) is not str or not CHOICE.fullmatch(option) for option in option_ids)
                or len(set(option_ids)) != len(option_ids)):
            raise ValueError('请选择一到五十家不同的店铺。')
        selection = sorted(option_ids)
        token = payload['token']
        session = self.sessions.get(token)
        if not session or time.monotonic() - session['created'] >= 900:
            return self.operations.clarify('这次选择已过期，请重新说「采集」，我会更新店铺清单。')
        if session['phase'] == 'cancelled':
            return self.operations.clarify('这次选择已取消，请重新选择店铺。')
        if multiple and (not session.get('allow_multiple') or session['action'] != 'start'):
            return self.operations.clarify('这次对话不支持多选，请按当前店铺选项重新选择。')
        if session['used']:
            if session.get('selected_options', [session.get('selected_option')]) != selection:
                return self.operations.clarify('这次选择已结束，请重新说「采集」选择另一家店。')
            if session['action'] == 'status':
                return deepcopy(session['used'])
            selected = self.sessions.get(session['used'])
            if not selected or selected['phase'] == 'cancelled':
                return self.operations.clarify('这次采集准备已结束，请重新选择店铺。')
            if selected and selected['used']:
                return self.operations.result(selected['used'])
            return self.public(session['used'])
        if session['phase'] != 'awaiting_choice':
            return self.operations.clarify('先选择本次要处理的店铺。')
        selected_choices = [row for row in session['choices'] if row['id'] in selection]
        if len(selected_choices) != len(selection) or multiple and any(row['type'] != 'shop' for row in selected_choices):
            return self.operations.clarify('这个选项不属于本次对话，请重新选择。')
        if multiple:
            selected_choices.sort(key=lambda row: (row['label'], row['id']))
            choice = {'type': 'shops', 'label': f'{len(selected_choices)} 家店铺',
                      'targets': [target for row in selected_choices for target in row['targets']],
                      'choices': deepcopy(selected_choices)}
            if len({row['shop_id'] for row in choice['targets']}) != len(choice['targets']):
                return self.operations.clarify('店铺清单包含重复目标，请重新选择。')
        else:
            choice = selected_choices[0]
        directory, shops = self.operations.catalog()
        if not self.matches(choice, shops, directory):
            return self.operations.clarify('店铺或分类已变化，请重新说「采集」核对最新清单。')
        targets = [{key: row[key] for key in ('shop_id', 'shop_name')} for row in choice['targets']]
        if session['action'] == 'status':
            row = self.operations.call('status', targets[0], 'shop')
            result = 200, {'operation': True, 'status': 'completed', 'message': '已读取该店实际采集状态。',
                           'targets': targets, 'rows': [row]}
            session.update(used=deepcopy(result), selected_option=choice['id'], selected_options=selection)
            return result
        next_token = self.new({'phase': 'awaiting_confirmation', 'action': 'start', 'choice': choice,
                               'targets': targets, 'message': f'已选 {choice["label"]}。确认后开始采集，完成后更新商品数据。'})
        session.update(used=next_token, selected_options=selection)
        return self.public(next_token)

    def matches(self, choice, shops, directory=None):
        if choice['type'] == 'shops':
            return all(self.matches(row, shops, directory) for row in choice['choices'])
        saved = choice['targets']
        category = choice.get('scope_category_id')
        if category is not None and (directory is None or category not in
                {row['id'] for row in directory.get('shop_categories', [])} or any(
                    row['shop_id'] not in shops or category not in shops[row['shop_id']]['categories'] for row in saved)):
            return False
        if choice['type'] == 'category':
            current = sorted([self.identity(row) for row in shops.values() if choice['category_id'] in row['categories']],
                             key=lambda row: row['shop_name'])
            return current == saved
        return all(row['shop_id'] in shops and self.identity(shops[row['shop_id']]) == row for row in saved)

    def confirm(self, token):
        session = self.sessions.get(token)
        if not session or time.monotonic() - session['created'] >= 900:
            return self.operations.clarify('确认清单已过期，请重新说「采集」选择店铺。')
        if session['phase'] == 'cancelled':
            return self.operations.clarify('这次采集准备已取消；需要采集时重新选择店铺。')
        if session['phase'] != 'awaiting_confirmation':
            return self.public(token, '先选择店铺，我再给你采集确认清单。')
        if session['used']:
            return 202, self.operations.result(session['used'])[1]
        directory, shops = self.operations.catalog()
        if not self.matches(session['choice'], shops, directory):
            return self.operations.clarify('店铺或分类已变化，请重新选择并核对后采集。')
        code, result = self.operations.launch(session['targets'], 'shop')
        if result.get('request_id'):
            session['used'] = result['request_id']
        return code, result

    def reply(self, token, message):
        from .agent_operations import clean_instruction
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError('对话选项无效，请重新选择店铺。')
        session = self.sessions.get(token)
        if not session or time.monotonic() - session['created'] >= 900:
            return self.operations.clarify('上一次对话选项已过期，重新说「采集」即可。')
        text = clean_instruction(message)
        if session['phase'] == 'awaiting_choice' and isinstance(session['used'], str):
            return self.reply(session['used'], message)
        if text in NO:
            if session['phase'] == 'awaiting_confirmation' and session['used']:
                return self.operations.cancel(session['used'])
            session.update(phase='cancelled')
            return 200, {'operation': True, 'status': 'cancelled', 'message': '好的，这次先不采集。', 'targets': [], 'rows': []}
        if text in YES:
            return self.confirm(token)
        if session['phase'] == 'awaiting_choice':
            selected = [row for row in session['choices'] if row['label'] == text]
            if len(selected) == 1:
                return self.choose({'token': token, 'option': selected[0]['id']})
            return self.public(token, '勾选这次要采集的店铺，再核对确认清单。' if session.get('allow_multiple') else
                               '选一家店铺或分类即可；同名店请点对应的店铺选项。')
        return self.operations.clarify('清单已准备好，你可以确认采集，或取消后重新选择。')
