"""Versioned workspace changes prepared locally and applied after confirmation.

The router retains public rows and a confirmation token. Neither model output nor
client supplied payload is executable: apply accepts only this instance's exact,
unexpired proposal. All mutations reuse existing business services or a separate
source-bound watch list; no source observations or collection jobs are rewritten.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time

from .project_maintenance import maintenance_lock
from .agent_trial_bridge import TrialBridge
from .shop_management import (SHOP_ID, _ordinary, _pairs, category_name,
    load_shop_management, management_categories, management_key,
    rename_shop_category, require_active_shop, set_shop_categories)


TOOLS = frozenset({'category_set_many', 'category_rename', 'schedule_read', 'schedule_prepare',
                   'shop_change', 'watchlist_read', 'watchlist_prepare',
                   'trial_read', 'trial_preview', 'trial_prepare', 'daily_scope_prepare'})
MAX_ITEMS = 500


def _ids(values, maximum=100):
    if (type(values) is not list or not 1 <= len(values) <= maximum
            or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in values)
            or len(set(values)) != len(values)):
        raise ValueError('请提供不重复的准确店铺清单。')
    return values


def _row(key, subject, before, after, reason=''):
    return dict(key=key, subject=subject, before=before, after=after, reason=reason)


class WorkspaceActions:
    def __init__(self, service, *, clock=None):
        self.service, self.ops = service, service.operations
        self.project = Path(service.project)
        self.lock = threading.RLock()
        self.clock = clock or time.monotonic
        self.proposals = {}
        self.trials = TrialBridge(service)

    def _directory(self):
        value = self.ops.collection.shop_directory()
        if type(value) is not dict or value.get('status') != 'ok':
            raise ValueError('店铺目录暂不可用，请重新核对。')
        return value

    @staticmethod
    def _category(directory, selector):
        if type(selector) is not str or not selector:
            raise ValueError('请明确选择分类。')
        rows = [row for row in directory['shop_categories'] if selector in (row['id'], row['label'])]
        if len(rows) != 1:
            raise ValueError('分类不存在或名称不唯一，请从当前分类中选择。')
        return rows[0]

    @staticmethod
    def _target(directory, sid, *, deleted=False):
        _ids([sid])
        rows = [row for row in directory['targets'] if row.get('shop_id') == sid
                and bool(row.get('is_deleted')) == deleted and management_key(row) == sid]
        if not rows:
            raise ValueError('店铺身份或删除状态已变化，请重新选择。')
        if len({row.get('shop_category') for row in rows}) != 1:
            raise ValueError('店铺关联入口分类不一致，请先核对。')
        return sorted(rows, key=lambda row: row['target_id'])[0]

    @staticmethod
    def _name(row):
        return row.get('observed_shop_name') or row.get('display_name') or '所选店铺'

    @staticmethod
    def _identities(directory, shop_ids):
        fields = ('target_id', 'shop_id', 'identity_status', 'identity_kind', 'stable_identifier',
                  'identity_conflict', 'verification_status', 'observed_shop_name', 'display_name')
        return [{key: row.get(key) for key in fields} for row in sorted(directory['targets'], key=lambda row: row['target_id'])
                if row.get('shop_id') in shop_ids]

    def _offer(self, kind, title, rows, payload, proof=None):
        if not rows:
            raise ValueError('没有需要保存的更改。')
        now = self.clock()
        with self.lock:
            self.proposals = {key: row for key, row in self.proposals.items() if now - row['created'] < 900}
            if len(self.proposals) >= 100:
                raise ValueError('待确认事项较多，请先完成或取消已有事项。')
            token = secrets.token_hex(24)
            result = dict(kind=kind, title=title, message='请核对以下更改，确认后保存。',
                          rows=deepcopy(rows), payload=deepcopy(payload), proof=deepcopy(proof or {}), proposal_id=token)
            self.proposals[token] = dict(created=now, proposal=deepcopy(result), result=None, attempted=False)
            return result

    def prepare(self, tool, args, context=None):
        if tool not in TOOLS or type(args) is not dict or context is not None and type(context) is not dict:
            raise ValueError('工作区操作或参数无效。')
        context = context or {}
        if tool == 'daily_scope_prepare':
            daily = getattr(self.service, 'daily', None)
            if daily is None: raise ValueError('每日观察尚未接入。')
            value = daily.prepare_scope(args)
            before, after = daily.scope(value['before']), value['scope']
            old = ('、'.join(before['shop_names']) or '尚未选择') + ('（已暂停）' if not before['enabled'] else '')
            new = ('、'.join(after['shop_names']) or '尚未选择') + ('（已暂停）' if not after['enabled'] else '')
            return self._offer(tool, '保存每日观察范围', [_row('daily_scope', after['category_label'], old, new,
                '只自动分析已有资料；采集时间与采集任务由原计划管理。')], value)
        if tool == 'trial_read': return self.trials.read(args)
        if tool == 'trial_preview': return self.trials.preview(args, context)
        if tool == 'trial_prepare':
            value = self.trials.prepare(args, context)
            return self._offer(tool, value['title'], value['rows'], value['payload'], value['proof'])
        if tool == 'schedule_read':
            if args: raise ValueError('查询计划不需要修改参数。')
            return self.schedule_read()
        if tool == 'watchlist_read':
            if set(args) - {'shop_id'}: raise ValueError('关注查询条件无效。')
            return self.watchlist_read(args.get('shop_id'))
        if tool == 'category_set_many':
            return self._category_prepare(args, context)
        if tool == 'category_rename':
            if set(args) != {'category', 'name'}: raise ValueError('请提供原分类和新的名称。')
            directory = self._directory()
            old = self._category(directory, args['category'])
            if not old['id'].startswith('category_'): raise ValueError('系统分类不能改名，请选择自定义分类。')
            name = category_name(args['name'])
            if any(row['id'] != old['id'] and row['label'].lower() == name.lower() for row in directory['shop_categories']):
                raise ValueError('已有同名分类，请选择其他名称。')
            if old['label'] == name: raise ValueError('分类已经使用这个名称，无需修改。')
            return self._offer(tool, '修改分类名称', [_row(old['id'], '分类名称', old['label'], name)],
                dict(operation='category_rename', category_id=old['id'], category_name=name,
                     expected_revision=directory['management_revision']))
        if tool == 'schedule_prepare': return self._schedule_prepare(args)
        if tool == 'watchlist_prepare': return self._watch_prepare(args, context)
        if set(args) != {'action', 'shop_id'} or args['action'] not in ('delete', 'restore'):
            raise ValueError('请选择要删除或恢复的准确店铺。')
        directory = self._directory()
        target = self._target(directory, args['shop_id'], deleted=args['action'] == 'restore')
        action = args['action']
        return self._offer('shop_change', '删除店铺' if action == 'delete' else '恢复店铺',
            [_row(target['shop_id'], self._name(target), '已删除' if action == 'restore' else '有效店铺',
                  '有效店铺' if action == 'restore' else '已删除', '历史数据保留；恢复不会自动启用采集计划。')],
            dict(operation=action, management_key=target['shop_id'], target_id=target['target_id'],
                 expected_revision=directory['management_revision']),
            dict(identities=self._identities(directory, [target['shop_id']])))

    def _category_prepare(self, args, context):
        directory = self._directory()
        labels = {row['id']: row['label'] for row in directory['shop_categories']}
        supplied = context.get('category_proposal')
        if supplied is not None:
            if args: raise ValueError('审查方案已包含具体更改，不能附加其他分类目标。')
            if type(supplied) is not dict or supplied.get('status') != 'ok' or type(supplied.get('server_payload')) is not dict:
                raise ValueError('分类审查方案无效，请重新审查。')
            raw = deepcopy(supplied['server_payload'])
            proof = {'source_snapshot': raw.pop('source_snapshot', supplied.get('snapshot'))}
            if set(raw) != {'operation', 'expected_revision', 'changes'} or raw['operation'] != 'category_batch':
                raise ValueError('分类审查方案字段无效。')
            source_rows = {row['shop_id']: row for row in supplied.get('rows', [])}
        else:
            if set(args) != {'changes'} or type(args['changes']) is not list or not 1 <= len(args['changes']) <= 100:
                raise ValueError('请提供要修改的店铺与对应分类。')
            raw = dict(operation='category_batch', expected_revision=directory['management_revision'], changes=[])
            proof, source_rows = {}, {}
            for row in args['changes']:
                if type(row) is not dict or set(row) != {'shop_id', 'category'}:
                    raise ValueError('店铺分类更改字段无效。')
                target = self._target(directory, row['shop_id'])
                category = self._category(directory, row['category'])
                raw['changes'].append(dict(management_key=target['shop_id'], target_id=target['target_id'],
                    shop_id=target['shop_id'], shop_category=category['id'], expected_category=target['shop_category'], evidence_ids=[]))
        if raw['expected_revision'] != directory['management_revision']:
            raise ValueError('分类目录已变化，请重新审查。')
        _ids([row['shop_id'] for row in raw['changes']])
        rows = []
        for change in raw['changes']:
            target = self._target(directory, change['shop_id'])
            if (change['management_key'] != target['shop_id'] or change['expected_category'] != target['shop_category']
                    or not any(row['target_id'] == change['target_id'] and row.get('shop_id') == target['shop_id']
                               for row in directory['targets']) or change['shop_category'] not in labels):
                raise ValueError('分类审查目标已变化，请重新核对。')
            if change['expected_category'] == change['shop_category']: continue
            rows.append(_row(change['shop_id'], self._name(target), labels[change['expected_category']],
                labels[change['shop_category']], str(source_rows.get(change['shop_id'], {}).get('reason') or '按本次明确选择调整分类。')[:300]))
        proof['identities'] = self._identities(directory, [row['shop_id'] for row in raw['changes']])
        self._category_evidence(raw['changes'], proof)
        return self._offer('category_set_many', '保存店铺分类', rows, raw, proof)

    def _category_evidence(self, changes, proof):
        if proof.get('identities') != self._identities(self._directory(), [row['shop_id'] for row in changes]):
            raise ValueError('店铺身份已变化，请重新审查分类。')
        if 'source_snapshot' not in proof:
            if any(row.get('evidence_ids') for row in changes): raise ValueError('分类证据缺少来源。')
            return True
        query = self.service.query()
        if not proof.get('source_snapshot') or query._snapshot != proof['source_snapshot']:
            raise ValueError('商品资料已更新，请重新审查分类。')
        for change in changes:
            sid = change['shop_id']
            if not change['evidence_ids']: raise ValueError('审查建议需要真实商品证据。')
            shop = query._shop(sid)
            reference = shop['reference_run_id']
            run = query._check_run(reference, sid)
            if run.get('status') != 'complete' or run.get('end_boundary_observed') is not True:
                raise ValueError('分类证据没有完整采集轮次。')
            for oid in change['evidence_ids']:
                if query._check_card(oid, sid)['run_id'] != reference:
                    raise ValueError('分类证据不是该店当前完整参考轮。')
        return True

    def schedule_read(self):
        if self.ops.batch is None: raise ValueError('每日采集计划尚未接入。')
        value = self.ops.batch.read()
        plan = deepcopy(value['plan'])
        names = '、'.join(row['shop_name'] for row in plan['targets']) or '尚未选择店铺'
        return dict(status='ok', tool='schedule_read', title='每日采集计划', plan=plan,
            message=f"每日 {plan['time']}（北京时间），{'已启用' if plan['enabled'] else '未启用'}。",
            rows=[_row('schedule', names, '', plan['time'], '计划需要处理' if plan.get('blocked') else '')],
            available=value.get('available', False), business_data_written=False)

    def _schedule_prepare(self, args):
        if not args or set(args) - {'time', 'enabled', 'shop_ids'}:
            raise ValueError('请说明要修改的计划时间、店铺或启用状态。')
        current = self.schedule_read()['plan']
        desired = {key: deepcopy(current[key]) for key in ('time', 'enabled', 'targets')}
        if 'time' in args:
            if type(args['time']) is not str or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', args['time']):
                raise ValueError('请使用有效的每日时间，例如 08:30。')
            desired['time'] = args['time']
        if 'enabled' in args:
            if type(args['enabled']) is not bool: raise ValueError('计划启用状态无效。')
            desired['enabled'] = args['enabled']
        if current.get('blocked') and desired['enabled'] and args.get('enabled') is not True:
            raise ValueError('当前计划因异常暂停，请明确是否在修改后重新启用。')
        if 'shop_ids' in args:
            directory = self._directory()
            desired['targets'] = [dict(shop_id=sid, shop_name=self._name(self._target(directory, sid))) for sid in _ids(args['shop_ids'], 50)]
        pause_only = set(args) == {'enabled'} and args['enabled'] is False
        if not desired['targets'] and not pause_only: raise ValueError('请先选择每日采集的店铺。')
        fingerprints = [] if pause_only else self.ops.batch.targets(desired['targets'])
        rows = []
        labels = {'time': '每日时间（北京时间）', 'enabled': '自动采集', 'targets': '采集店铺'}
        def show(key, value):
            return ('启用' if value else '停用') if key == 'enabled' else '、'.join(row['shop_name'] for row in value) if key == 'targets' else value
        for key in ('time', 'enabled', 'targets'):
            if current[key] != desired[key]: rows.append(_row(key, labels[key], show(key, current[key]), show(key, desired[key])))
        if current.get('blocked') and desired['enabled']:
            rows.append(_row('blocked', '计划状态', '异常暂停', '重新启用'))
        payload = dict(action='pause', revision=current['revision']) if pause_only else dict(action='save', revision=current['revision'], **desired)
        return self._offer('schedule_prepare', '保存每日采集计划', rows, payload,
                           dict(current=current, desired=desired, fingerprints=fingerprints))

    def _watch_path(self, create=False):
        project = Path(os.path.abspath(self.project))
        for path in reversed((project, *project.parents)): _ordinary(path, directory=True)
        folder = project
        for name in ('state', 'agent_workspace'):
            folder = folder / name
            if create: folder.mkdir(exist_ok=True)
            if os.path.lexists(folder): _ordinary(folder, directory=True)
        path = folder / 'watchlist.json'
        if os.path.lexists(path): _ordinary(path)
        return path

    def _schedule_apply(self, payload, proof):
        # The scheduler can change blocked/next_at without a revision bump.
        # Keep its lock across the full comparison, original writer and readback
        # so an intervening tick cannot silently reactivate a paused plan.
        with self.ops.collection.lock, maintenance_lock(self.project, blocking=False):
            current = self.schedule_read()['plan']
            if current != proof['current']: raise ValueError('每日计划已变化，请重新核对。')
            if payload['action'] == 'save' and self.ops.batch.targets(payload['targets']) != proof['fingerprints']:
                raise ValueError('计划店铺身份已变化，请重新选择。')
            code, receipt = self.ops.batch.write(payload)
            if code != 200: raise ValueError(receipt.get('message') or '每日计划未保存。')
            saved = self.schedule_read()['plan']
            if (saved['revision'] != payload['revision'] + 1
                    or any(saved[key] != proof['desired'][key] for key in ('time', 'enabled', 'targets'))):
                raise ValueError('每日计划保存结果尚未核对，请刷新检查。')
            return dict(message='每日采集计划已保存并核对。', revision=saved['revision'])

    def _watch_load(self):
        path = self._watch_path()
        if not path.exists(): return dict(version=1, revision=0, items=[], updated_at=None)
        if not 0 < path.stat().st_size <= 1024 * 1024: raise ValueError('关注清单格式无效。')
        raw = path.read_bytes()
        state = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                           parse_constant=lambda value: (_ for _ in ()).throw(ValueError('关注清单含非法数值。')))
        if (type(state) is not dict or set(state) != {'version', 'revision', 'items', 'updated_at'} or type(state['version']) is not int or state['version'] != 1
                or type(state['revision']) is not int or not 0 <= state['revision'] <= 9007199254740991
                or type(state['items']) is not list or len(state['items']) > MAX_ITEMS
                or state['updated_at'] is not None and type(state['updated_at']) is not str):
            raise ValueError('关注清单格式无效，原记录保留。')
        seen = set()
        for item in state['items']:
            if (type(item) is not dict or set(item) != {'shop_id', 'run_id', 'observation_id', 'title', 'added_at', 'source_snapshot'}
                    or type(item['shop_id']) is not str or not SHOP_ID.fullmatch(item['shop_id'])
                    or type(item['run_id']) is not str or not item['run_id']
                    or type(item['observation_id']) is not int or not 1 <= item['observation_id'] <= 9007199254740991
                    or item['observation_id'] in seen or type(item['title']) is not str or len(item['title']) > 500
                    or type(item['source_snapshot']) is not dict or type(item['added_at']) is not str):
                raise ValueError('关注清单来源无效，原记录保留。')
            seen.add(item['observation_id'])
        if path.read_bytes() != raw: raise ValueError('关注清单已变化，请重试。')
        return state

    def watchlist_read(self, shop_id=None):
        if shop_id is not None: _ids([shop_id])
        state = self._watch_load()
        items = [deepcopy(row) for row in state['items'] if shop_id is None or row['shop_id'] == shop_id]
        return dict(status='ok', tool='watchlist_read', title='已关注商品', revision=state['revision'], items=items,
            rows=[_row(str(row['observation_id']), row['title'], '', '已关注', '保留所选原卡，不自动合并跨日商品。') for row in items],
            message=f'已关注 {len(items)} 张商品原卡。', business_data_written=False)

    def _watch_prepare(self, args, context):
        if set(args) != {'action', 'observation_ids'} or args['action'] not in ('add', 'remove'):
            raise ValueError('请选择要加入或移除关注的商品。')
        ids = args['observation_ids']
        if (type(ids) is not list or not 1 <= len(ids) <= 50 or any(type(oid) is not int or oid < 1 for oid in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('商品选择无效。')
        state = self._watch_load()
        existing = {row['observation_id']: row for row in state['items']}
        items, rows, source = [], [], {}
        if args['action'] == 'add':
            sid = context.get('last_query_shop') or context.get('query_shop_id') or context.get('shop_id')
            _ids([sid])
            allowed = context.get('last_observation_ids', [])
            if any(oid not in allowed for oid in ids): raise ValueError('只能关注本次已返回的商品，请先查询。')
            require_active_shop(self.project, sid)
            query = self.service.query()
            source = deepcopy(query._snapshot)
            for oid in ids:
                card = query._check_card(oid, sid)
                query._check_run(card['run_id'], sid)
                if oid in existing:
                    if (existing[oid]['shop_id'], existing[oid]['run_id']) != (sid, card['run_id']):
                        raise ValueError('关注记录与商品来源冲突。')
                    continue
                item = dict(shop_id=sid, run_id=card['run_id'], observation_id=oid,
                    title=str(card.get('title') or card.get('product_title') or '商品原卡')[:500], source_snapshot=source)
                items.append(item)
                rows.append(_row(str(oid), item['title'], '未关注', '已关注'))
        else:
            for oid in ids:
                if oid not in existing: raise ValueError('所选商品不在关注清单中。')
                item = deepcopy(existing[oid])
                items.append(item)
                rows.append(_row(str(oid), item['title'], '已关注', '移出关注'))
        if len(state['items']) + len(items) * (1 if args['action'] == 'add' else -1) > MAX_ITEMS:
            raise ValueError('关注清单已满，请先移除不需要的商品。')
        return self._offer('watchlist_prepare', '保存商品关注', rows,
            dict(action=args['action'], revision=state['revision'], items=items), dict(source_snapshot=source))

    def _watch_apply(self, payload, proof):
        with maintenance_lock(self.project, blocking=False):
            current = self._watch_load()
            if current['revision'] != payload['revision']: raise ValueError('关注清单已更新，请重新核对。')
            items = deepcopy(payload['items'])
            if payload['action'] == 'add':
                query = self.service.query()
                if query._snapshot != proof['source_snapshot']: raise ValueError('商品资料已更新，请重新选择关注项。')
                for item in items:
                    require_active_shop(self.project, item['shop_id'])
                    if query._check_card(item['observation_id'], item['shop_id'])['run_id'] != item['run_id']:
                        raise ValueError('商品来源已变化，未保存关注。')
                    query._check_run(item['run_id'], item['shop_id'])
                stamp = datetime.now(timezone.utc).isoformat()
                for item in items: item['added_at'] = stamp
                result = current['items'] + items
            else:
                ids = {row['observation_id'] for row in items}
                matching = [row for row in current['items'] if row['observation_id'] in ids]
                if len(matching) != len(items) or any(row not in matching for row in items):
                    raise ValueError('关注项已变化，请重新选择。')
                result = [row for row in current['items'] if row['observation_id'] not in ids]
                stamp = datetime.now(timezone.utc).isoformat()
            value = dict(version=1, revision=current['revision'] + 1, items=result, updated_at=stamp)
            path = self._watch_path(create=True)
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
            if len(encoded.encode('utf-8')) > 1024 * 1024:
                raise ValueError('关注清单已达到保存上限，原记录保留。')
            temporary = None
            try:
                with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(encoded)
                    stream.flush(); os.fsync(stream.fileno())
                self._watch_path()
                os.replace(temporary, path)
            finally:
                if temporary is not None: temporary.unlink(missing_ok=True)
            if self._watch_load() != value: raise ValueError('关注保存结果尚未核对，请刷新清单。')
            return dict(message=f"已{'关注' if payload['action'] == 'add' else '移出关注'} {len(items)} 项商品。", revision=value['revision'])

    def apply(self, proposal):
        if type(proposal) is not dict or type(proposal.get('proposal_id')) is not str:
            raise ValueError('保存方案无效，请重新准备。')
        with self.lock:
            record = self.proposals.get(proposal['proposal_id'])
            if record is None or self.clock() - record['created'] >= 900 or record['proposal'] != proposal:
                raise ValueError('保存方案已失效或被修改，请重新准备。')
            if record['result'] is not None: return deepcopy(record['result'])
            if record['attempted']: raise ValueError('保存结果尚未确认，请先查看当前状态；不会重复提交。')
            record['attempted'] = True
            kind, payload, proof = proposal['kind'], proposal['payload'], proposal['proof']
            if kind == 'category_set_many':
                receipt = set_shop_categories(self.project, lambda: self._directory()['targets'], payload,
                    evidence_check=lambda changes: self._category_evidence(changes, proof))
                state, _ = load_shop_management(self.project)
                if state['revision'] != receipt['management_revision']:
                    raise ValueError('分类保存后又有更新，请刷新核对结果。')
                directory = self._directory()
                if any(self._target(directory, row['shop_id'])['shop_category'] != row['shop_category'] for row in payload['changes']):
                    raise ValueError('分类保存结果未核对，请刷新检查。')
                result = dict(message=f"已保存 {receipt['changed_count']} 家店铺的分类。", revision=receipt['management_revision'])
                written = receipt['status'] == 'saved'
            elif kind == 'category_rename':
                receipt = rename_shop_category(self.project, payload)
                state, _ = load_shop_management(self.project)
                if (state['revision'] != receipt['management_revision']
                        or not any(row['id'] == payload['category_id'] and row['label'] == payload['category_name'] for row in management_categories(state))):
                    raise ValueError('分类改名结果尚未核对，请刷新检查。')
                result = dict(message='分类名称已修改，店铺归属保持。', revision=receipt['management_revision'])
                written = receipt['status'] == 'saved'
            elif kind == 'schedule_prepare':
                result, written = self._schedule_apply(payload, proof), True
            elif kind == 'shop_change':
                with maintenance_lock(self.project, blocking=False):
                    directory = self._directory()
                    if self._identities(directory, [payload['management_key']]) != proof['identities']:
                        raise ValueError('店铺身份已变化，请重新选择。')
                    code, receipt = self.ops.collection.manage_shop(payload)
                if code != 200: raise ValueError(receipt.get('message') or '店铺修改未保存。')
                directory = self._directory()
                target = self._target(directory, payload['management_key'], deleted=payload['operation'] == 'delete')
                if directory['management_revision'] != receipt['receipt']['management_revision']:
                    raise ValueError('店铺保存后又有更新，请重新核对。')
                result = dict(message='店铺已删除，历史数据保留。' if target['is_deleted'] else '店铺已恢复，自动采集未启用。')
                written = receipt['receipt']['status'] == 'saved'
            elif kind == 'watchlist_prepare':
                result, written = self._watch_apply(payload, proof), True
            elif kind == 'trial_prepare':
                result = self.trials.apply(payload, proof)
                written = result['business_data_written']
            elif kind == 'daily_scope_prepare':
                result, written = self.service.daily.apply_scope(payload), True
            else:
                raise ValueError('这项事项不能保存。')
            result.update(status='completed', changes=deepcopy(proposal['rows']), business_data_written=written,
                          verified=True, website_collection_performed=False)
            record['result'] = deepcopy(result)
            return result
