"""Explicit chat operations bridged to the original fixed collection program.

The model never supplies executable plans. Targets come from the user's whole
instruction and the verified directory, independently of the selected UI shop.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import re
import secrets
import threading
import time

from scripts.collection_skill import (ACTIVE, CollectionError, run, select_job, summary,
                                     validate_status_scope)
from .collection_service import atomic
from .shop_management import require_active_shop
from .store import shop_identity_evidence

REQUEST_ID = re.compile(r'[0-9a-f]{48}')
SHOP_ID = re.compile(r'shop_[0-9a-f]{24}')
JOB_ID = re.compile(r'collect_[0-9a-f]{32}')
ONBOARD_ID = re.compile(r'onboard_[0-9a-f]{32}')
OPEN = {'running', 'cancelling'}


def operation_intent(message):
    return isinstance(message, str) and bool(re.search(
        r'采集|补采|^\s*(?:(?:请|帮我|麻烦|我想|我要|我需要)\s*)?更新|查(?:询|看)?(?:采集)?进度|停止任务|取消任务|Agent能做什么|Agent可以做什么|^\s*(?:确认|好的|好|可以|开始吧|就这个|执行|取消)\s*[。！!？?]*$', message, re.I))


def clean_instruction(message):
    value = message.strip().rstrip('。！!？?').strip()
    value = re.sub(r'^(?:请|帮我|麻烦)(?:帮我)?\s*', '', value)
    value = re.sub(r'^我(?:想|要|需要)\s*', '', value)
    return re.sub(r'(?:一下|吧)+$', '', value).strip()


def display_selector(value):
    """Normalize spacing only around the UI's category separator."""
    return re.sub(r'\s*·\s*', ' · ', value.strip())


class FixedClient:
    """In-process equivalent of collection_skill.Client; no HTTP replay/shell."""
    def __init__(self, collection):
        self.collection = collection

    def status(self, shop_id):
        return self.collection.status(shop_id)

    def request(self, path, payload=None):
        action = {'/__pdd_collection_start': self.collection.start,
                  '/__pdd_collection_cancel': self.collection.cancel}.get(path)
        if action is None:
            raise CollectionError('unsupported_action', '此操作尚未接通。')
        code, response = action(payload)
        if code not in (200, 202):
            raise CollectionError('service_rejected', response.get('message') or '采集程序未接受此请求。')
        return response


class AgentOperations:
    def __init__(self, project, collection, *, skill_runner=run, poll_seconds=3):
        self.project = Path(project).resolve()
        self.collection = collection
        self.client = FixedClient(collection)
        self.skill_runner = skill_runner
        self.poll_seconds = poll_seconds
        self.lock = threading.RLock()
        self.plans = {}
        self.receipts = {}
        self.batch = None
        self.directory = self.project / 'state/agent_operations'
        from .agent_dialogue import AgentDialogue
        self.dialogue = AgentDialogue(self)

    def capabilities(self):
        from .collection_service import browser_mode
        return {'operation_available': True,
                'operation_api_version': 1,
                'collection_available': browser_mode(self.project) == 'local_chrome',
                'operation_capabilities': ['collect_shop', 'collect_category', 'sku_batch', 'collection_status', 'collection_cancel'] + (['batch_collect', 'daily_schedule', 'category_create', 'category_set'] if self.batch is not None else [])}

    def catalog(self):
        value = self.collection.shop_directory()
        if not isinstance(value, dict) or value.get('status') != 'ok':
            raise ValueError('店铺目录暂不可用，请刷新店铺管理。')
        # Aliases of one verified shop form one target, never a second capture.
        shops = {}
        categories = {row['id']: row['label'] for row in value.get('shop_categories', [])}
        for row in value.get('targets', []):
            sid = row.get('shop_id')
            if (not isinstance(sid, str) or not SHOP_ID.fullmatch(sid)
                    or row.get('is_deleted') or row.get('identity_conflict')):
                continue
            onboarding = self.verified_first_collection(row)
            if not row.get('run_count') and onboarding is None:
                continue
            item = shops.setdefault(sid, {'shop_id': sid, 'shop_name': row.get('observed_shop_name') or row.get('display_name'),
                                        'names': set(), 'categories': set(), 'identities': set(),
                                        'has_history': False, 'onboarding_ids': set()})
            item['has_history'] = item['has_history'] or bool(row.get('run_count'))
            if onboarding is not None:
                item['onboarding_ids'].add(onboarding['id'])
            names = [x for x in (row.get('display_name'), row.get('observed_shop_name')) if isinstance(x, str) and x]
            item['names'].update(names + [sid])
            category = categories.get(row.get('shop_category')) if row.get('shop_category') != 'unclassified' else None
            # Recognize only labels actually rendered by the current directory.
            # Never strip an arbitrary suffix or guess a category/name match.
            if category:
                item['names'].update(f'{name} · {category}' for name in names)
            item['categories'].add(row.get('shop_category'))
            if row.get('identity_kind') and row.get('stable_identifier'):
                item['identities'].add((row['identity_kind'], row['stable_identifier']))
        return value, shops

    @staticmethod
    def verified_first_collection(row):
        """A completed identity check is enough; a product run is not required.

        The directory verifies the archived intake. Submission still uses the
        original onboarding action, which checks its exact proof again.
        """
        onboarding = row.get('onboarding')
        if (row.get('verification_status') != 'verified'
                or row.get('identity_status') != 'stable_url'
                or not isinstance(onboarding, dict)
                or not ONBOARD_ID.fullmatch(str(onboarding.get('id', '')))
                or onboarding.get('shop_id') != row.get('shop_id')
                or not onboarding.get('identified_at') or onboarding.get('is_deleted')
                or onboarding.get('child_scope_unconfirmed')
                or onboarding.get('shop_name') != row.get('observed_shop_name')
                or row.get('target_id') not in (onboarding.get('target_id'), onboarding.get('resolved_target_id'))):
            return None
        try:
            identity = shop_identity_evidence({'sourceUrl': row.get('resolved_source_url') or row.get('source_url')})
        except (ValueError, TypeError, KeyError):
            return None
        if (not identity or identity['shop_id'] != row.get('shop_id')
                or (identity['identity_kind'], identity['stable_identifier'])
                != (row.get('identity_kind'), row.get('stable_identifier'))):
            return None
        return onboarding

    @staticmethod
    def public_target(item):
        return {key: item[key] for key in ('shop_id', 'shop_name')}

    @staticmethod
    def clarify(message):
        return 200, {'operation': True, 'status': 'clarify', 'message': message, 'targets': [], 'rows': []}

    def guided(self, action, *args):
        with self.lock:
            try:
                return action(*args)
            except (CollectionError, ValueError) as error:
                return self.clarify(str(error))
            except (OSError, RuntimeError):
                return self.clarify('本机采集状态暂不可读，请刷新核对；没有自动重试提交。')

    def resolve(self, selector, shops):
        selector = selector.strip().strip('“”「」『』"')
        matches = [row for row in shops.values() if display_selector(selector) in {display_selector(name) for name in row['names']}]
        if selector.startswith(('https://', 'http://')):
            try:
                identity = shop_identity_evidence({'sourceUrl': selector})
                matches = [row for row in shops.values() if identity and row['shop_id'] == identity['shop_id']
                           and (identity['identity_kind'], identity['stable_identifier']) in row['identities']]
            except (ValueError, KeyError):
                matches = []
        if len(matches) != 1:
            raise ValueError('请提供唯一的完整店名或编号；新链接请先在「添加店铺」中核验。')
        return self.public_target(matches[0])

    def parse(self, message, directory, shops):
        text = clean_instruction(message)
        if re.search(r'不要|不执行|别采|能否|能不能|怎么|如何|为什么|假设|例如|示例', text):
            return None
        if re.fullmatch(r'(?:Agent|agent)(?:能|可以)做什么', text):
            return 'help', None, None
        # Only a complete instruction is executable; no substring/LLM commands.
        kind = 'shop'
        patterns = [
            ('status', r'(?:查询|查看|查)(?:采集)?进度[：:]?\s*(.+)'),
            ('status', r'(?:查询|查看|查)\s*(.+?)(?:店铺)?(?:的)?采集进度'),
            ('cancel', r'(?:停止|取消)(?:采集|任务)[：:]?\s*(.+)'),
            ('cancel', r'(?:停止|取消)\s*(.+?)(?:店铺)?(?:的)?采集'),
            ('start', r'(?:开始|重新|逐个|依次|一个个)?(?:采集|更新)[：:]?\s*(.+?)(?:店铺)?(?:的)?(?:商品数据|商品和主图|商品|数据|主图)?'),
        ]
        if 'SKU' in text.upper() or '规格' in text:
            progress = re.fullmatch(r'(?:查询|查看|查)\s*(.+?)(?:店铺)?(?:的)?\s*(?:SKU|规格)(?:采集)?进度', text, re.I)
            if progress:
                return 'status', 'sku_batch', [self.resolve(progress[1], shops)]
            # Unqualified SKU requests never turn into shop-wide batches.
            match = re.fullmatch(r'(?:批量补采|批量采集|补采全店)\s*(.+?)(?:店铺)?(?:的)?\s*(?:SKU|规格)', text, re.I)
            if not match:
                match = re.fullmatch(r'(?:补采|采集)\s*(.+?)(?:店铺)?(?:的)?(?:全店|全部商品)\s*(?:SKU|规格)', text, re.I)
            if not match:
                raise ValueError('补采全店规格请说「批量补采 完整店名 SKU」；单个商品请在商品详情中补采，避免误采全店。')
            return 'start', 'sku_batch', [self.resolve(match[1], shops)]
        # Prefer literal exact names, including names ending with 店铺/数据.
        for row in shops.values():
            for name in sorted(row['names'], key=len, reverse=True):
                literal = re.escape(name)
                for action, grammar in (
                    ('start', rf'(?:开始|重新)?(?:采集|更新)\s*{literal}(?:店铺)?(?:的)?(?:商品数据|商品和主图|商品|数据|主图)?'),
                    ('status', rf'(?:查询|查看|查)\s*{literal}(?:店铺)?(?:的)?(?:采集)?进度'),
                    ('cancel', rf'(?:停止|取消)\s*{literal}(?:店铺)?(?:的)?(?:采集|任务)')):
                    if re.fullmatch(grammar, text):
                        return action, kind, [self.resolve(name, shops)]
        # Explicit category scope is reviewed as a concrete shop list first.
        category = re.fullmatch(r'(?:逐个|依次|一个个|批量)?采集\s*(?:分类[：:]?)?(.+?)(?:分类)?(?:的)?店铺(?:商品数据|数据|商品)?(?:[，,\s]*一个个采集)?', text)
        if category:
            candidates = [row for row in directory.get('shop_categories', []) if row['label'] == category[1].strip()]
            if len(candidates) == 1:
                selected = [self.public_target(row) for row in shops.values() if candidates[0]['id'] in row['categories']]
                if not selected:
                    raise ValueError('这个分类还没有可采集的已核验店铺，请先在店铺管理中设置分类。')
                if len(selected) > 50:
                    raise ValueError('本次店铺较多，请拆分为更小的分类后采集。')
                return 'category', kind, sorted(selected, key=lambda row: row['shop_name'])
        for action, grammar in patterns:
            match = re.fullmatch(grammar, text)
            if match:
                return action, kind, [self.resolve(match[1], shops)]
        return None

    def start(self, payload):
        if not isinstance(payload, dict):
            return None
        if set(payload) == {'operation_confirmation'}:
            return self.confirm(payload['operation_confirmation'])
        if set(payload) == {'operation_cancel'}:
            return self.cancel(payload['operation_cancel'])
        if set(payload) == {'operation_choice'}:
            return self.guided(self.dialogue.choose, payload['operation_choice'])
        if set(payload) == {'operation_context', 'message'}:
            if not isinstance(payload['message'], str) or not 0 < len(payload['message'].strip()) <= 2000:
                raise ValueError('请简短回复这次店铺选择。')
            return self.guided(self.dialogue.reply, payload['operation_context'], payload['message'])
        message = payload.get('message')
        if not operation_intent(message):
            return None
        if set(payload) - {'shop_id', 'message', 'history', 'last_observation_ids'} or not message.strip() or len(message) > 2000:
            raise ValueError('操作请求字段不正确。')
        try:
            directory, shops = self.catalog()
            with self.lock:
                guided = self.dialogue.begin(message, directory, shops)
            if guided is not None:
                return guided
            try:
                parsed = self.parse(message, directory, shops)
            except ValueError:
                with self.lock:
                    guided = self.dialogue.unresolved(message, directory, shops)
                if guided is not None:
                    return guided
                raise
            if parsed is None:
                return self.clarify('可以直接说「采集 完整店名」「采集二次元店铺」「查询 完整店名 采集进度」或「停止 完整店名 采集」。请明确操作及店铺。')
            action, kind, targets = parsed
            if action == 'help':
                return self.clarify('我可以查询商品、采集指定店铺、按分类逐店采集、批量补采规格、查询进度及停止采集。管理店铺、添加店铺和选品工具也可以直接打开。')
            if action == 'category':
                token = secrets.token_hex(24)
                with self.lock:
                    self.plans = {key: plan for key, plan in self.plans.items() if time.monotonic() - plan['created'] < 900}
                    if len(self.plans) >= 30:
                        return self.clarify('待确认清单较多，请稍后重试。')
                    self.plans[token] = {'created': time.monotonic(), 'targets': targets, 'kind': kind,
                                         'message': message, 'used': None}
                from .agent_duplicate import duplicate_confirmation
                duplicate = duplicate_confirmation(self.collection, targets) if kind == 'shop' else {}
                return 200, {'operation': True, 'status': 'awaiting_confirmation', 'confirmation_token': token,
                             'message': f'找到 {len(targets)} 家店铺，确认后按下列顺序采集。' + duplicate.get('duplicate_notice', ''),
                             'targets': targets, 'rows': [], **duplicate}
            if action == 'start':
                from .agent_duplicate import duplicate_confirmation
                duplicate = duplicate_confirmation(self.collection, targets) if kind == 'shop' else {}
                if duplicate:
                    choice = {'type': 'shop', 'label': targets[0]['shop_name'],
                              'targets': [self.dialogue.identity(shops[targets[0]['shop_id']])]}
                    with self.lock:
                        token = self.dialogue.new({'phase': 'awaiting_confirmation', 'action': 'start',
                                'choice': choice, 'targets': targets, 'message': '这家店已有记录，请确认是否继续更新。'})
                        return self.dialogue.public(token)
                return self.launch(targets, kind)
            if action == 'status':
                row = self.call('status', targets[0], kind)
                return 200, {'operation': True, 'status': 'completed', 'message': '已读取该店实际采集状态。',
                             'targets': targets, 'rows': [row]}
            target = targets[0]
            state = validate_status_scope(self.collection.status(target['shop_id']), target['shop_id'])
            active = {row['id']: row for row in state['jobs'] if row.get('status') in ACTIVE}
            if len(active) != 1:
                return self.clarify('该店没有唯一的进行中任务，请在采集面板核对具体任务后停止。')
            job = next(iter(active.values()))
            self.call('cancel', target, job.get('kind', 'shop'), job['id'])
            return 200, {'operation': True, 'status': 'completed', 'message': '停止请求已提交；采集将在安全边界结束，已入库记录保留。',
                         'targets': targets, 'rows': [summary(target, state, job)]}
        except (CollectionError, ValueError) as error:
            return self.clarify(str(error))
        except (OSError, RuntimeError):
            return self.clarify('本机采集状态暂不可读，请刷新核对；没有自动重试提交。')

    def confirm(self, token):
        if not isinstance(token, str) or not REQUEST_ID.fullmatch(token):
            raise ValueError('店铺清单无效。')
        with self.lock:
            if token in self.dialogue.sessions:
                return self.guided(self.dialogue.confirm, token)
            plan = self.plans.get(token)
            if not plan or time.monotonic() - plan['created'] >= 900:
                return self.clarify('店铺清单已过期，请重新输入分类采集指令。')
            if plan['used']:
                return 202, self.result(plan['used'])[1]
            # Refresh category membership and identity; never add changed targets.
            directory, shops = self.catalog()
            parsed = self.parse(plan['message'], directory, shops)
            if not parsed or parsed[0] != 'category' or parsed[2] != plan['targets']:
                return self.clarify('分类店铺已变化，请重新生成并核对店铺清单。')
            code, result = self.launch(plan['targets'], plan['kind'])
            if result.get('request_id'):
                plan['used'] = result['request_id']
            return code, result

    def call(self, command, target, kind, job_id=None):
        _, shops = self.catalog()
        current = shops.get(target['shop_id'])
        if current is not None and not current['has_history']:
            return self.call_first_collection(command, target, kind, job_id, current)
        args = SimpleNamespace(project=self.project, command=command, shop=target['shop_id'],
                               kind=kind, job=job_id, port=8878)
        return self.skill_runner(args, client=self.client)

    def call_first_collection(self, command, target, kind, job_id, current):
        """Use the existing verified onboarding queue, never raw new-shop start."""
        if current['shop_name'] != target['shop_name'] or len(current['onboarding_ids']) != 1:
            raise CollectionError('shop_unresolved', '店铺身份或接入记录已变化，请在采集页面核对后再操作。')
        if kind != 'shop':
            raise CollectionError('first_collection_required', '请先采集本店商品和主图，再批量补采规格。')
        state = validate_status_scope(self.client.status(target['shop_id']), target['shop_id'])
        job = select_job(state, job_id, kind)
        if job_id and job is None:
            raise CollectionError('job_unavailable', '当前店铺未找到指定任务，不能判断其结果。')
        if command == 'status':
            result = summary(target, state, job)
            if job is None:
                result['submission_message'] = '店铺已识别，尚未采集商品和主图。'
            return result
        if command == 'cancel':
            if job is None or job.get('shop_id') != target['shop_id']:
                raise CollectionError('job_unavailable', '当前店铺未找到指定任务，不停止其他店铺任务。')
            response = self.client.request('/__pdd_collection_cancel', {'shop_id': target['shop_id'], 'id': job_id})
            return {'shop_id': target['shop_id'], 'job_id': job_id,
                    'message': response.get('message'), 'cancellation_requested': True}
        if command != 'start':
            raise CollectionError('unsupported_action', '此操作尚未接通。')
        # Reuse the exact existing product child, including an unsuccessful one.
        # A failed first scan needs the separate explicit retry action in the UI.
        if job is not None:
            return summary(target, state, job)
        if state.get('browser_mode') != 'local_chrome' or state.get('local_worker_available') is not True:
            raise CollectionError('program_unavailable', '当前未配置普通Chrome后台采集，不能自动换浏览器。')
        onboarding_id = next(iter(current['onboarding_ids']))
        try:
            code, accepted = self.collection.onboard_collect({'id': onboarding_id})
        except (ValueError, KeyError, TypeError) as error:
            raise CollectionError('identity_changed', '店铺核验证据暂不可确认，请在采集页面检查该店铺；未自动重试。') from error
        if code not in (200, 202):
            raise CollectionError('service_rejected', '首次采集尚未被接受，请在采集页面查看该店铺状态。')
        child = accepted.get('job') or {}
        if (accepted.get('id') != onboarding_id or accepted.get('shop_id') != target['shop_id']
                or child.get('shop_id') != target['shop_id'] or child.get('kind') != 'shop'
                or not JOB_ID.fullmatch(str(child.get('id', '')))
                or accepted.get('collection_job_id') != child['id']):
            raise CollectionError('submission_unknown', '首次采集请求结果尚未确认，请查看该店铺进度，不要重复提交。')
        state = validate_status_scope(self.client.status(target['shop_id']), target['shop_id'])
        job = select_job(state, child['id'], kind)
        if job is None or job.get('onboarding_id') != onboarding_id:
            raise CollectionError('submission_unknown', '首次采集子任务尚未确认，请查看该店铺进度，不要重复提交。')
        result = summary(target, state, job)
        result['submission_message'] = accepted.get('message')
        return result

    def save(self, receipt):
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic(self.directory / (receipt['request_id'] + '.json'), receipt)

    def launch(self, targets, kind, *, existing_rows=None):
        with self.lock:
            if len(self.receipts) >= 60:
                self.receipts = {key: receipt for key, receipt in self.receipts.items() if receipt['status'] in OPEN}
            for receipt in self.receipts.values():
                if receipt['status'] in OPEN:
                    if receipt['targets'] == targets and receipt['kind'] == kind:
                        return 202, deepcopy(receipt)
                    return self.clarify('Agent 已有一组店铺正在执行，请先查看进度或停止该组。')
            for target in targets:
                require_active_shop(self.project, target['shop_id'])
            request_id = secrets.token_hex(24)
            receipt = {'operation': True, 'request_id': request_id, 'status': 'running', 'kind': kind,
                       'targets': deepcopy(targets), 'rows': deepcopy(existing_rows or []), 'cancel_requested': False,
                       'message': '已接收操作，正在核对目标店铺与原采集状态。'}
            # Persist intent before calling the original service; unknown results
            # keep this receipt and never automatically replay a submission.
            self.save(receipt)
            self.receipts[request_id] = receipt
            threading.Thread(target=self.work, args=(request_id,), daemon=True, name='pdd-agent-operation').start()
            return 202, deepcopy(receipt)

    def result(self, request_id):
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            return 404, {'status': 'failed', 'message': '未找到此操作。'}
        if self.batch is not None:
            code, batch = self.batch.result(request_id)
            if code == 200:
                return code, batch
        with self.lock:
            receipt = self.receipts.get(request_id)
            if receipt is None:
                path = self.directory / (request_id + '.json')
                if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024 * 1024:
                    return 404, {'status': 'failed', 'message': '未找到此操作。'}
                receipt = json.loads(path.read_text(encoding='utf-8'))
                if receipt.get('request_id') != request_id or receipt.get('operation') is not True:
                    raise ValueError('操作记录无效。')
                if receipt.get('status') in OPEN:
                    receipt.update(status='paused', message='服务已重启，后续店铺暂停；请查询原任务进度，核对后再明确发起。')
                self.receipts[request_id] = receipt
            public = deepcopy(receipt)
            # Old operation receipts predate the small saved-run reference.
            # Read only their exact terminal child; never resume a paused list.
            for row in public.get('rows', []):
                job = row.get('job') or {}
                if (job.get('status') == 'complete' and job.get('reason') == 'dashboard_build_failed'
                        and not job.get('saved_run_id')):
                    try:
                        target = next(t for t in public['targets'] if t['shop_id'] == row['shop_id'])
                        current = self.call('status', target, job.get('kind', 'shop'), job['id'])
                        if (current.get('shop_id') == row['shop_id']
                                and current.get('job', {}).get('id') == job['id']
                                and current['job'].get('saved_run_id')):
                            job['saved_run_id'] = current['job']['saved_run_id']
                    except (CollectionError, ValueError, OSError, KeyError, StopIteration):
                        pass
            return 200, public

    def cancel(self, request_id):
        if self.batch is not None and self.batch.result(request_id)[0] == 200:
            return self.batch.cancel(request_id)
        with self.lock:
            code, receipt = self.result(request_id)
            if code != 200 or receipt['status'] not in OPEN:
                return self.clarify('这一组操作已停止或结束，请查询具体店铺的采集进度。')
            receipt = self.receipts[request_id]
            receipt.update(cancel_requested=True, status='cancelling', message='正在停止当前任务，后续店铺不再启动。')
            self.save(receipt)
            # The worker owns exact child cancellation. Flagging under the same
            # lock as start closes the cancel-before-submit race.
            return 200, deepcopy(receipt)

    def work(self, request_id):
        try:
            receipt = self.receipts[request_id]
            for target in receipt['targets']:
                with self.lock:
                    if receipt['cancel_requested']:
                        break
                    require_active_shop(self.project, target['shop_id'])
                    saved = next((row for row in receipt['rows'] if row['shop_id'] == target['shop_id']), None)
                    row = self.call('status', target, receipt['kind'], saved['job']['id']) if saved else self.call('start', target, receipt['kind'])
                    if (row.get('shop_id') != target['shop_id'] or row.get('job', {}).get('kind') != receipt['kind']
                            or not JOB_ID.fullmatch((row.get('job') or {}).get('id', ''))):
                        raise ValueError('任务与明确指定的店铺不一致，请查询原任务核对。')
                    if saved:
                        receipt['rows'][receipt['rows'].index(saved)] = row
                    else:
                        receipt['rows'].append(row)
                    receipt['message'] = f'正在处理 {target["shop_name"]}；店铺按顺序执行。'
                    self.save(receipt)
                cancel_sent = False
                while row['job']['status'] in ACTIVE:
                    with self.lock:
                        if receipt['cancel_requested'] and not cancel_sent:
                            self.call('cancel', target, receipt['kind'], row['job']['id'])
                            cancel_sent = True
                    time.sleep(self.poll_seconds)
                    row = self.call('status', target, receipt['kind'], row['job']['id'])
                    with self.lock:
                        receipt['rows'][-1] = row
                        self.save(receipt)
                if row['job']['status'] != 'complete' or row['job'].get('dashboard_built') is not True:
                    with self.lock:
                        message = ('商品和主图已保存，页面待更新；后续店铺暂停，无需重新采集。'
                                   if row['job']['status'] == 'complete' and row['job'].get('reason') == 'dashboard_build_failed'
                                   else '本店任务已停止或需要处理，后续店铺暂停；请查看实际结果。')
                        receipt.update(status='cancelled' if receipt['cancel_requested'] else 'paused',
                                       message=message)
                        self.save(receipt)
                    return
            with self.lock:
                receipt.update(status='cancelled' if receipt['cancel_requested'] else 'completed',
                               message='这一组已停止，后续店铺未启动。' if receipt['cancel_requested'] else '指定店铺任务已完成，数据舱已更新。')
                self.save(receipt)
        except Exception as error:
            with self.lock:
                receipt = self.receipts[request_id]
                message = str(error) if isinstance(error, (CollectionError, ValueError)) else '本机状态未确认，请查询原任务核对。'
                receipt.update(status='paused', message=message + ' 后续店铺暂停，未自动重试。')
                self.save(receipt)
