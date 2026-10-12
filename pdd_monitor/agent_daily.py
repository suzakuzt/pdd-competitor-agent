"""Proactive, cached daily research over an explicitly selected shop scope.

This worker reads existing reviewed evidence only. It cannot collect, buy, or
save trials. The native collection plan remains the only collection scheduler.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from .agent_workspace_data import WorkspaceData, _category
from .shop_management import SHOP_ID, _ordinary

BEIJING = timezone(timedelta(hours=8))

def validate_profile(value):
    if (type(value) is not dict or type(value.get('version')) is not int or value.get('version') != 1
            or type(value.get('revision')) is not int or value['revision'] < 0
            or type(value.get('enabled')) is not bool
            or type(value.get('category_id')) is not str or type(value.get('shop_ids')) is not list
            or len(value['shop_ids']) > 50
            or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in value['shop_ids'])
            or len(set(value['shop_ids'])) != len(value['shop_ids'])
            or bool(value['category_id']) == bool(value['shop_ids']) and value['enabled']):
        raise ValueError('观察清单格式无效，请重新选择范围。')
    return value

def atomic_json(path, value):
    for parent in reversed(tuple(path.parent.parents)):
        if parent.exists():
            _ordinary(parent, directory=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    _ordinary(path.parent, directory=True)
    if path.exists():
        _ordinary(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

class DailyAgent:
    def __init__(self, service, *, evidence_builder=None, clock=None):
        self.service = service
        self.folder = Path(service.project) / 'state/agent_daily'
        self.lock = threading.RLock()
        self.clock = clock or (lambda: datetime.now(BEIJING))
        self.evidence_builder = evidence_builder
        self.stop = threading.Event()
        self.thread = None
        self.busy = False
        self.report = None
        self.key = None
        self.failed_key = None
        self.retry_at = 0
        self.message = ''
        try:
            path = self.folder / 'latest.json'
            for parent in reversed((self.folder, *self.folder.parents)):
                if parent.exists():
                    _ordinary(parent, directory=True)
            if path.exists() and not path.is_symlink() and path.stat().st_size <= 512 * 1024:
                _ordinary(path)
                saved = json.loads(path.read_text(encoding='utf-8'))
                if type(saved) is dict and type(saved.get('report')) is dict:
                    self.report, self.key = saved['report'], saved.get('key')
        except (OSError, ValueError):
            self.message = '上次简报未能读取，正在核对新数据。'

    def profile(self):
        path = self.folder / 'profile.json'
        for parent in reversed((self.folder, *self.folder.parents)):
            if parent.exists():
                _ordinary(parent, directory=True)
        if not path.exists():
            return {'version': 1, 'revision': 0, 'enabled': False, 'category_id': '', 'shop_ids': []}
        if self.folder.is_symlink() or path.is_symlink() or path.stat().st_size > 32768:
            raise ValueError('观察清单需要重新核对。')
        _ordinary(path)
        value = json.loads(path.read_text(encoding='utf-8'))
        return validate_profile(value)

    def scope(self, profile=None):
        profile = profile or self.profile()
        validate_profile(profile)
        catalog = WorkspaceData(self.service)._catalog()
        category = _category(profile['category_id'], catalog['categories']) if profile['category_id'] else None
        rows = [row for row in catalog['shops'] if not row['is_deleted']
                and (category in row['categories'] if category else row['shop_id'] in profile['shop_ids'])]
        ids = [row['shop_id'] for row in rows if row['identity_verified']]
        public = {**profile, 'category_label': category['label'] if category else '指定店铺',
                  'shop_ids': ids, 'shop_names': [row['shop_name'] for row in rows if row['identity_verified']],
                  'needs_review': [row['shop_name'] for row in rows if not row['identity_verified']]}
        if not category and profile['enabled'] and set(ids) != set(profile['shop_ids']):
            raise ValueError('观察店铺身份或删除状态已变化，请重新核对清单。')
        return public

    def prepare_scope(self, args):
        if type(args) is not dict or not args or set(args) - {'category', 'shop_ids', 'enabled'}:
            raise ValueError('请说明观察分类或准确店铺清单。')
        current = self.profile()
        desired = {key: deepcopy(current[key]) for key in ('version', 'revision', 'enabled', 'category_id', 'shop_ids')}
        if 'category' in args and 'shop_ids' in args:
            raise ValueError('观察范围请选分类或具体店铺之一。')
        if 'category' in args:
            category = _category(args['category'], WorkspaceData(self.service)._catalog()['categories'])
            if category is None:
                raise ValueError('请选择已有分类。')
            desired.update(category_id=category['id'], shop_ids=[], enabled=True)
        if 'shop_ids' in args:
            ids = args['shop_ids']
            if type(ids) is not list or not 1 <= len(ids) <= 50 or len(set(ids)) != len(ids) or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in ids):
                raise ValueError('观察清单需是不重复的准确店铺编号。')
            desired.update(category_id='', shop_ids=ids[:], enabled=True)
        if 'enabled' in args:
            if type(args['enabled']) is not bool:
                raise ValueError('观察启停状态无效。')
            desired['enabled'] = args['enabled']
        scope = self.scope(desired)
        if desired['enabled'] and not scope['shop_ids']:
            raise ValueError('所选范围暂无已核验店铺，请先核对目录。')
        return {'before': current, 'after': desired, 'scope': scope}

    def apply_scope(self, proposal):
        with self.lock:
            if type(proposal) is not dict or type(proposal.get('before')) is not dict or type(proposal.get('after')) is not dict:
                raise ValueError('观察清单提案无效，请重新核对。')
            if self.profile() != proposal['before']:
                raise ValueError('观察清单已更新，请重新核对。')
            validate_profile(proposal['after'])
            self.scope(proposal['after'])
            value = {**proposal['after'], 'revision': proposal['before']['revision'] + 1,
                     'updated_at': self.clock().isoformat()}
            atomic_json(self.folder / 'profile.json', value)
            if self.profile() != value:
                raise ValueError('观察清单保存结果未核对。')
            self.failed_key = None
            return {'message': '观察清单已保存，Agent会在每天及数据更新后整理简报。', 'revision': value['revision']}

    def _current(self):
        profile = self.scope()
        if not profile['enabled'] or not profile['shop_ids']:
            return profile, None
        query = self.service.query()
        value = {'report_version': 5, 'date': self.clock().astimezone(BEIJING).date().isoformat(),
                 'snapshot': query._snapshot, 'shop_ids': profile['shop_ids'], 'revision': profile['revision'],
                 'needs_review': profile['needs_review'], 'decision_records': self._decision_signature()}
        key = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return profile, key

    def _decision_signature(self):
        paths = []
        watch = Path(self.service.project) / 'state/agent_workspace/watchlist.json'
        if watch.exists():
            paths.append(watch)
        trials = Path(self.service.project) / 'state/profit_lab/trials'
        for folder in (watch.parent, trials):
            for parent in reversed((folder, *folder.parents)):
                if parent.exists():
                    _ordinary(parent, directory=True)
        if trials.exists():
            _ordinary(trials, directory=True)
            for folder in trials.iterdir():
                _ordinary(folder, directory=True)
                paths.extend(folder.glob('*.json'))
        result = []
        for path in sorted(paths):
            _ordinary(path)
            stat = path.stat()
            result.append([str(path.relative_to(self.service.project)), stat.st_mtime_ns, stat.st_size])
        workspace = getattr(getattr(self.service, 'business', None), 'workspace', None)
        if workspace is not None and getattr(self.service.operations, 'batch', None) is not None:
            plan = workspace.actions.schedule_read()['plan']
            result.append(['collection_plan', {key: deepcopy(plan.get(key)) for key in ('enabled', 'time', 'blocked', 'revision', 'targets')}])
        return result

    def _decision_records(self, shop_ids):
        workspace = getattr(getattr(self.service, 'business', None), 'workspace', None)
        if workspace is None:
            return {'followed': [], 'trials': [], 'trial_count': 0}
        watch = workspace.actions.watchlist_read()
        followed = [{key: row.get(key) for key in ('shop_id', 'observation_id', 'run_id', 'title', 'added_at')}
                    for row in watch['items'] if row['shop_id'] in shop_ids][:50]
        bridge = getattr(workspace.actions, 'trials', None)
        trials = []
        unpublished = []
        if bridge is not None:
            from .agent_trial_bridge import model_trial_result
            for sid in shop_ids:
                if sid not in self.service.query()._shops:
                    unpublished.append(sid)
                    continue
                trials.extend(model_trial_result(bridge.read({'shop_id': sid})).get('trials', []))
        result = {'followed': followed, 'trials': trials[:20], 'trial_count': len(trials),
                'record_note': '关注绑定原卡；试卖数字是用户录入的实际结果，不从竞品销量推算。' +
                ('只展示前20份试品，其他记录可向Agent询问。' if len(trials) > 20 else '')}
        result['trial_unavailable_shop_ids'] = unpublished
        if unpublished:
            result['record_note'] += f' {len(unpublished)}家店尚无已发布商品资料，暂未核对其试卖记录。'
        if getattr(self.service.operations, 'batch', None) is not None:
            plan = workspace.actions.schedule_read()['plan']
            result['collection_plan'] = {key: plan.get(key) for key in ('enabled', 'time', 'blocked')}
            result['collection_plan']['shop_ids'] = [row['shop_id'] for row in plan.get('targets', [])]
        return result

    def status(self, *, refresh=True):
        try:
            profile, key = self._current()
        except (OSError, ValueError, KeyError):
            return {'status': 'failed', 'message': '观察清单或商品资料暂不可用，请让Agent核对范围。', 'report': None}
        with self.lock:
            ready = key is not None and self.key == key and self.report is not None
            if (refresh and key and not ready and not self.busy
                    and (key != self.failed_key or time.monotonic() >= self.retry_at)):
                self.busy = True
                try:
                    threading.Thread(target=self._generate, args=(profile, key), name='agent-daily-report', daemon=True).start()
                except RuntimeError:
                    self.busy = False
                    self.failed_key, self.retry_at = key, time.monotonic() + 300
                    self.message = '简报暂未启动，稍后自动重试。'
            status = 'needs_scope' if not key else 'running' if self.busy else 'ready' if ready else 'failed'
            return {'status': status, 'profile': profile, 'report': deepcopy(self.report) if key else None,
                    'report_current': ready, 'message': self.message if status == 'failed' else
                    '正在综合比较观察店铺。' if status == 'running' else
                    '告诉Agent要持续调研哪些店铺，我来整理每日变化。' if status == 'needs_scope' else '今日简报已整理。'}

    def candidate(self, args):
        if type(args) is not dict or set(args) != {'shop_id', 'observation_id'} or type(args['observation_id']) is not int:
            raise ValueError('每日商品选择无效，请从当前简报选择。')
        status = self.status(refresh=False)
        report = status.get('report')
        if not status.get('report_current') or not report or report.get('snapshot') != self.service.query()._snapshot:
            raise ValueError('每日简报已更新，请从当前简报重新选择商品。')
        if args['shop_id'] not in status.get('profile', {}).get('shop_ids', []):
            raise ValueError('商品不在当前已授权观察店铺中。')
        rows = report.get('candidates', []) + report.get('provisional_candidates', [])
        matches = [row for row in rows if row.get('shop_id') == args['shop_id'] and row.get('observation_id') == args['observation_id']]
        if len(matches) != 1:
            raise ValueError('商品不在这次已核对的每日候选中。')
        card = self.service.query()._check_card(args['observation_id'], args['shop_id'])
        if card['run_id'] != matches[0]['run_id']:
            raise ValueError('候选商品来源已变化，请重新选择。')
        return deepcopy(matches[0])

    def _generate(self, profile, key):
        try:
            if self.evidence_builder is None:
                from .agent_daily_data import build_daily_evidence
                builder = build_daily_evidence
            else:
                builder = self.evidence_builder
            evidence = builder(self.service, profile['shop_ids'], now=self.clock())
            if self.evidence_builder is None:
                try:
                    from .agent_market import build_market_evidence
                    evidence['market'] = build_market_evidence(self.service.query(),
                        [dict(shop_id=sid, shop_name=name) for sid, name in zip(profile['shop_ids'], profile['shop_names'])],
                        now=self.clock())
                except Exception:
                    evidence['market_unavailable'] = '跨店市场依据本轮未完成，请重新核对后分析。'
            evidence.update(self._decision_records(profile['shop_ids']))
            report = {**evidence, 'generated_at': self.clock().isoformat(), 'scope_label': profile['category_label'],
                      'needs_review': profile['needs_review'], 'summary': self._summary(evidence),
                      'next_question': '先确认想跟进哪款，再告诉我进货成本、运费和试卖目标，我来核算并跟进。'}
            # A changing snapshot or scope invalidates a late model reply.
            _, current_key = self._current()
            if current_key != key:
                raise ValueError('资料已更新，正在重新核对。')
            with self.lock:
                atomic_json(self.folder / 'latest.json', {'key': key, 'report': report})
                self.report, self.key, self.failed_key, self.message = report, key, None, ''
        except Exception:
            with self.lock:
                self.failed_key, self.retry_at = key, time.monotonic() + 300
                self.message = '本轮简报未完成，已有报告保留原日期；稍后自动重试。'
        finally:
            with self.lock:
                self.busy = False

    def _summary(self, evidence):
        # The optional model synthesizes already-read facts, and has no tools.
        fallback = evidence.get('summary') or f"已核对{len(evidence.get('shops', []))}家观察店铺。候选依据和数据缺口见下方，成本未提供，暂不能判断利润。"
        planner = getattr(self.service.planner, 'plan_workspace', None)
        if not callable(planner):
            return fallback
        from .agent_workspace import text
        try:
            facts = self.model_evidence(evidence)
            step = planner('你已经收到全部观察店铺的本次只读核对结果。直接finish，不调用任何工具。用3到4句、尽量280字内给今日多店综合判断、数据支持、优先决策及缺口。按现有候选顺序，不改排序、不自行编号，不能说已采集/已关注/已盈利。候选是不同区间内的代表样本，不是跨店总榜。昨日与前日等不同时段的增量不能互相排名，不能因两天增量较大就说比一天表现更好。只在growth.rapid_growth为true时称具体商品快速增长；店铺rapid_count是区间全部数量，不意味着每款都快，未显示的原卡不猜商品。单一区间不能称稳定持续增长。今日是否完整严格看各店freshness.today_complete及coverage.today_complete_shop_ids；缺昨日基线不等于缺今天数据，不建议已有今日完整记录的店再次补今日。分类是当前标签，不保证经营内容已审查。若提供market，只把IP和形态的原卡覆盖说成样本陈列，不当成交需求、用户偏好或作品商业价值排名；普通与券后展示价分开，同IP同形态同规格才谈定位；增长按同日期分母，预测准入不足或未回测时不给预测数字。累计销量不是当日销量；成本未知就只请用户补成本。trial的analysis是按用户录入成本/销售测算，不能当平台核验利润；自己实际卖货的结果只看trial.actual，不拿竞品增长替代。', [],
                           {'capabilities': [], 'task': {'goal': '每日跟品决策简报', 'stage': 'verified_evidence'}},
                           [{'tool': 'daily_research', 'result': facts}], timeout=45)
        except Exception:
            return fallback + ' 综合解读暂不可用，以上保留本机核对结果。'
        if type(step) is not dict or step.get('action') != 'finish' or type(step.get('answer')) is not str or not step['answer'].strip():
            return fallback
        return text(step['answer'], 1500)

    @staticmethod
    def model_evidence(evidence):
        from .agent_workspace import text
        from .agent_trial_bridge import model_trial_result
        def fields(row, keys):
            return {key: text(row[key], 1200) if type(row[key]) is str else deepcopy(row[key])
                    for key in keys if key in row}
        comparison_keys = ('key', 'label', 'from_date', 'to_date', 'comparison_days', 'fallback_used', 'state', 'note', 'compared_count', 'growth_count',
                           'rapid_count', 'confirmed_growth_count', 'provisional_growth_count')
        facts = fields(evidence, ('date', 'summary', 'candidate_population', 'provisional_candidate_population', 'truncated',
                                 'source_candidate_limit', 'source_sampled_count', 'sampling_note'))
        if type(evidence.get('coverage')) is dict:
            facts['coverage'] = fields(evidence['coverage'], ('requested_shops', 'covered_shops', 'today_complete',
                'yesterday_comparable', 'previous_comparable', 'day_before_comparable', 'missing_today', 'today_complete_shop_ids',
                'missing_today_shop_ids', 'yesterday_comparable_shop_ids', 'previous_comparable_shop_ids', 'day_before_comparable_shop_ids'))
        facts['shops'] = []
        for row in evidence.get('shops', [])[:50]:
            shop = fields(row, ('shop_id', 'shop_name', 'status', 'summary', 'latest_date', 'reference_date',
                                'source_sampled_count', 'selected_candidate_count'))
            if type(row.get('freshness')) is dict:
                shop['freshness'] = fields(row['freshness'], ('today_complete', 'last_complete_at', 'last_complete_date'))
            shop['comparisons'] = [fields(value, comparison_keys) for value in row.get('comparisons', [])]
            if type(row.get('selected_comparison')) is dict:
                shop['selected_comparison'] = fields(row['selected_comparison'], comparison_keys)
            facts['shops'].append(shop)
        for key in ('candidates', 'provisional_candidates'):
            facts[key] = []
            for row in evidence.get(key, [])[:15]:
                candidate = fields(row, ('shop_id', 'shop_name', 'observation_id', 'run_id', 'title', 'decision', 'cost_status'))
                candidate['growth'] = fields(row.get('growth', row), ('delta', 'growth_rate', 'previous_value', 'current_value',
                    'basis', 'from_date', 'to_date', 'comparison', 'comparison_days', 'interval_days',
                    'daily_delta', 'daily_growth_rate', 'rapid_basis', 'rapid_growth', 'previous_observation_id', 'previous_run_id'))
                facts[key].append(candidate)
        facts['followed'] = [fields(row, ('shop_id', 'title', 'observation_id', 'run_id', 'added_at')) for row in evidence.get('followed', [])[:50]]
        facts['trials'] = model_trial_result({'trials': evidence.get('trials', [])[:20]}).get('trials', [])
        facts.update(fields(evidence, ('record_note', 'trial_unavailable_shop_ids')))
        if type(evidence.get('collection_plan')) is dict:
            facts['collection_plan'] = fields(evidence['collection_plan'], ('enabled', 'time', 'blocked', 'shop_ids'))
        facts['limitations'] = [text(value, 300) for value in evidence.get('limitations', [])[:6] if type(value) is str]
        if type(evidence.get('market')) is dict:
            from .agent_workspace_market import compact_daily_market
            facts['market'] = compact_daily_market(evidence['market'])
        elif evidence.get('market_unavailable'):
            facts['market_unavailable'] = text(evidence['market_unavailable'], 200)
        return facts

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='agent-daily-monitor', daemon=True)
            self.thread.start()

    def _loop(self):
        while not self.stop.is_set():
            self.status()
            self.stop.wait(60)

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
