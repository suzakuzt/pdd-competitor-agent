"""Daily selected-shop batches through the original single Chrome worker."""
from copy import deepcopy
from datetime import timedelta
import re
import secrets

from .collection_service import BEIJING, TERMINAL, next_due, stamp
from .project_maintenance import maintenance_lock, MaintenanceBusy
from .shop_management import management_fields_for_shop
from scripts.collection_skill import summary


def fingerprint(project, item):
    return {'shop_id': item['shop_id'], 'shop_name': item['shop_name'],
            'identities': [list(value) for value in sorted(item['identities'])],
            'blocked_since': management_fields_for_shop(project, item['shop_id'])['schedule_blocked_since']}


class BatchCollection:
    def __init__(self, collection, operations):
        self.collection, self.operations = collection, operations
        changed = False
        for run in collection.state.get('batch_runs', []):
            if run['status'] in ('running', 'starting', 'starting_next'):
                run.update(status='paused', message='服务重启，本批次已暂停；请核对原任务后明确重新发起。')
                self.halt(run); changed = True
        if changed: collection._save()

    def catalog(self):
        directory, shops = self.operations.catalog()
        labels = {row['id']: row['label'] for row in directory.get('shop_categories', [])}
        return shops, [{'shop_id': item['shop_id'], 'shop_name': item['shop_name'],
                        'categories': [labels[value] for value in sorted(item['categories'], key=str) if value in labels],
                        'eligible': item['has_history'], 'note': '' if item['has_history'] else '先完成首次采集，再设置每日任务'}
                       for item in sorted(shops.values(), key=lambda item: item['shop_name'])]

    def targets(self, requested):
        if not isinstance(requested, list) or not 1 <= len(requested) <= 50:
            raise ValueError('请选择1至50家店铺。')
        shops, _ = self.catalog()
        result, seen = [], set()
        for row in requested:
            if not isinstance(row, dict) or set(row) != {'shop_id', 'shop_name'}:
                raise ValueError('店铺清单无效，请重新选择。')
            sid = row['shop_id']
            if not isinstance(sid, str) or sid in seen or sid not in shops or shops[sid]['shop_name'] != row['shop_name']:
                raise ValueError('店铺清单已变化，请刷新并重新选择。')
            if not shops[sid]['has_history']:
                raise ValueError('新店请先完成一次商品采集，再设置每日自动采集。')
            seen.add(sid)
            result.append(fingerprint(self.collection.project, shops[sid]))
        return result

    def read(self):
        with self.collection.lock:
            _, catalog = self.catalog()
            plan = deepcopy(self.collection.state.get('batch_schedule') or
                            {'revision': 0, 'enabled': False, 'time': '08:00', 'targets': [], 'next_at': None, 'blocked': False})
            plan['targets'] = [{key: row[key] for key in ('shop_id', 'shop_name')} for row in plan['targets']]
            runs = self.collection.state.get('batch_runs', [])[-10:][::-1]
            history = [{key: row.get(key) for key in ('id', 'status', 'message', 'created_at', 'scheduled_at', 'trigger')}
                       for row in runs]
            return {'status': 'ok', 'plan': plan, 'catalog': catalog, 'history': history,
                    'latest': self.result(runs[0]['id'])[1] if runs else None,
                    'timezone': 'Asia/Shanghai', 'available': self.operations.capabilities()['collection_available']}

    def write(self, payload):
        if not isinstance(payload, dict) or payload.get('action') not in ('save', 'pause', 'run'):
            raise ValueError('批量操作无效。')
        with self.collection.lock, maintenance_lock(self.collection.project, blocking=False):
            current = deepcopy(self.collection.state.get('batch_schedule') or {'revision': 0, 'enabled': False, 'time': '08:00', 'targets': [], 'next_at': None, 'blocked': False})
            if type(payload.get('revision')) is not int or payload['revision'] != current['revision']:
                return 409, {'message': '计划已更新，请刷新后核对。'}
            action = payload['action']
            fields = {'action', 'revision'} | ({'enabled', 'time', 'targets'} if action == 'save' else {'targets'} if action == 'run' else set())
            if set(payload) != fields:
                raise ValueError('批量设置字段无效。')
            if action == 'pause':
                old = self.collection.state.get('batch_schedule')
                current.update(enabled=False, next_at=None, revision=current['revision'] + 1)
                self.collection.state['batch_schedule'] = current
                try:
                    self.collection._save()
                except OSError:
                    if old is None: self.collection.state.pop('batch_schedule', None)
                    else: self.collection.state['batch_schedule'] = old
                    raise
                return 200, {'message': '每日采集已停用；已开始的本次任务继续执行。', **self.read()}
            selected = self.targets(payload['targets'])
            if not self.operations.capabilities()['collection_available']:
                return 409, {'message': '请先连接普通Chrome采集程序，再设置批量任务。'}
            if any(row['status'] in ('running', 'starting', 'starting_next') for row in self.collection.state.get('batch_runs', [])):
                return 409, {'message': '已有批量任务正在执行，请先查看或停止本次任务。'}
            if action == 'run':
                if not self.idle():
                    return 409, {'message': '采集程序正在执行其他任务或占用状态待确认，请先查看进度。'}
                run = self.enqueue(selected, 'manual_batch', self.collection.clock())
                return 202, self.result(run['id'])[1]
            if type(payload['enabled']) is not bool or not isinstance(payload['time'], str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', payload['time']):
                raise ValueError('请选择有效的每日北京时间。')
            if any(self.collection.state['schedules'].get(row['shop_id'], {}).get('enabled') for row in selected):
                return 409, {'message': '所选店铺已有单店定时，请先停用旧计划，避免重复采集。'}
            at = self.collection.clock()
            plan = {'revision': current['revision'] + 1, 'enabled': payload['enabled'], 'time': payload['time'],
                    'targets': selected, 'blocked': False, 'updated_at': stamp(at)}
            plan['next_at'] = next_due({'enabled': plan['enabled'], 'mode': 'daily', 'times': [plan['time']]}, at)
            old = self.collection.state.get('batch_schedule')
            self.collection.state['batch_schedule'] = plan
            try:
                self.collection._save()
            except OSError:
                if old is None: self.collection.state.pop('batch_schedule', None)
                else: self.collection.state['batch_schedule'] = old
                raise
            self.collection.wake.set()
            return 200, {'message': '每日计划已保存，按所选顺序执行。' if plan['enabled'] else '批量清单已保存，每日自动采集未启用。', **self.read()}

    def idle(self):
        if any(self.collection._active(job) for job in self.collection.state['jobs']):
            return False
        if any(row.get('status') in ('queued', 'running') for row in self.collection.state.get('onboardings', [])):
            return False
        return self.collection._capture_lock_status().get('status') == 'free'

    def enqueue(self, targets, trigger, due):
        state = self.collection.state
        run = {'id': secrets.token_hex(24), 'targets': deepcopy(targets), 'status': 'starting', 'jobs': [],
               'trigger': trigger, 'scheduled_at': stamp(due), 'created_at': stamp(self.collection.clock()),
               'message': '正在核对并安排所选店铺。'}
        state.setdefault('batch_runs', []).append(run)
        self.collection._save()  # Persist intent before any submission; unknown intent is never replayed.
        try:
            self.submit_next(run)
            run.update(status='running', message='已接收批量任务，店铺按顺序执行。')
        except Exception:
            run.update(status='paused', message='批量启动未完成，请核对本次进度；未自动重新提交。')
            self.halt(run)
        self.collection._save()
        return run

    def submit_next(self, run):
        index = len(run['jobs']); target = run['targets'][index]
        selected = self.targets([{key: target[key] for key in ('shop_id', 'shop_name')}])
        if selected != [target]: raise ValueError('店铺身份或删除记录已变化，后续店铺暂停。')
        code, accepted = self.collection.start({'shop_id': target['shop_id'], 'kind': 'shop'}, run['trigger'],
                                               batch_context=(run['id'], index))
        job = accepted.get('job') or {}
        if code != 202 or job.get('shop_id') != target['shop_id'] or run['jobs'][-1] != job.get('id'):
            raise ValueError('批量提交结果尚未确认，后续店铺暂停。')

    def halt(self, run):
        for job in self.collection.state['jobs']:
            if job.get('batch_run_id') == run['id'] and job['status'] == 'queued':
                job.update(status='cancelled', ended_at=stamp(self.collection.clock()), message='本批次已暂停，未启动此店采集。')
        plan = self.collection.state.get('batch_schedule')
        if plan and run['trigger'] == 'scheduled_batch':
            plan.update(blocked=True, message='自动采集遇到需要处理的问题，修复后请重新保存并启用。')

    def settle(self):
        before = deepcopy(self.collection.state.get('batch_runs', []))
        for run in self.collection.state.get('batch_runs', []):
            if run['status'] not in ('running', 'starting', 'starting_next'): continue
            jobs = [next((job for job in self.collection.state['jobs'] if job['id'] == jid), None) for jid in run['jobs']]
            failed = next((job for job in jobs if job and job['status'] in TERMINAL
                           and (job['status'] != 'complete' or job.get('dashboard_built') is not True)), None)
            if run['status'] != 'running' or not jobs or any(job is None for job in jobs) or failed:
                run.update(status='paused', message='本店未完成或任务需要核对，后续店铺已暂停。')
                self.halt(run)
            elif all(job['status'] == 'complete' and job.get('dashboard_built') is True for job in jobs):
                if len(jobs) == len(run['targets']):
                    run.update(status='completed', message='所选店铺均已完成，商品数据已更新。')
                elif self.idle():
                    try:
                        with maintenance_lock(self.collection.project, blocking=False):
                            run.update(status='starting_next'); self.collection._save()
                            self.submit_next(run)
                            run.update(status='running', message='上一店已完成，正在处理下一家店铺。')
                            self.collection._save()
                    except MaintenanceBusy:
                        continue
                    except (ValueError, OSError, RuntimeError):
                        run.update(status='paused', message='下一家店铺提交未确认，已暂停；未自动重新提交。')
                        self.halt(run)
        return before != self.collection.state.get('batch_runs', [])

    def tick(self, point):
        changed = deepcopy(self.collection.state.get('batch_runs', []))
        self.settle()
        if changed != self.collection.state.get('batch_runs', []): self.collection._save()
        plan = self.collection.state.get('batch_schedule')
        if not plan or not plan.get('enabled') or plan.get('blocked') or not plan.get('next_at'): return
        from datetime import datetime
        due = datetime.fromisoformat(plan['next_at'])
        if point < due: return
        try:
            with maintenance_lock(self.collection.project, blocking=False):
                if (point - due).total_seconds() <= 600 and (not self.idle() or any(run['status'] == 'running' for run in self.collection.state.get('batch_runs', []))): return
                selected = self.targets([{key: row[key] for key in ('shop_id', 'shop_name')} for row in plan['targets']])
                if selected != plan['targets'] or any(self.collection.state['schedules'].get(row['shop_id'], {}).get('enabled') for row in selected):
                    plan.update(blocked=True, message='店铺身份、删除记录或定时设置已变化，请重新选择并保存。')
                    self.collection._save(); return
                # Save the due marker together with the batch intent, before
                # submitting a child. Restart cannot lose/repeat this slot.
                plan.update(last_due_at=stamp(due), next_at=next_due({'enabled': True, 'mode': 'daily', 'times': [plan['time']]}, point))
                if (point - due).total_seconds() > 600:
                    self.collection.state.setdefault('batch_runs', []).append({'id': secrets.token_hex(24), 'targets': selected,
                        'status': 'missed', 'jobs': [], 'trigger': 'scheduled_batch', 'created_at': stamp(point),
                        'scheduled_at': stamp(due), 'message': '错过执行时间超过10分钟，已跳过，不连续补采。'})
                    self.collection._save()
                else: self.enqueue(selected, 'scheduled_batch', due)
        except MaintenanceBusy: return
        except (ValueError, OSError, RuntimeError):
            plan.update(blocked=True, message='自动采集状态暂不能确认，已暂停；请刷新核对。')
            self.collection._save()

    def result(self, request_id):
        with self.collection.lock:
            run = next((row for row in self.collection.state.get('batch_runs', []) if row['id'] == request_id), None)
            if run is None: return 404, {'status': 'failed', 'message': '未找到此批次。'}
            rows = []
            for target, jid in zip(run['targets'], run['jobs']):
                try:
                    state = self.collection.status(target['shop_id'])
                    job = next((job for job in state['jobs'] if job['id'] == jid), None)
                    if job is None:
                        original = next((row for row in self.collection.state['jobs'] if row['id'] == jid and row.get('shop_id') == target['shop_id'] and row.get('batch_run_id') == run['id']), None)
                        if original: job = self.collection._public_job(original)
                    if job: rows.append(summary(target, state, job))
                except (ValueError, OSError):
                    pass
            return 200, {'operation': True, 'request_id': run['id'], 'status': 'paused' if run['status'] in ('starting', 'starting_next', 'missed') else run['status'],
                         'targets': [{key: row[key] for key in ('shop_id', 'shop_name')} for row in run['targets']],
                         'rows': rows, 'message': run['message']}

    def cancel(self, request_id):
        with self.collection.lock:
            run = next((row for row in self.collection.state.get('batch_runs', []) if row['id'] == request_id), None)
            if run is None: return 404, {'message': '未找到此批次。'}
            if run['status'] not in ('running', 'starting', 'starting_next'):
                return self.result(request_id)
            for target, jid in zip(run['targets'], run['jobs']):
                job = next((job for job in self.collection.state['jobs'] if job['id'] == jid and job['shop_id'] == target['shop_id']), None)
                if job and self.collection._active(job): self.collection.cancel({'shop_id': target['shop_id'], 'id': jid})
            run.update(status='cancelled', message='本次批量采集已请求停止，未开始的店铺不再启动。')
            self.halt(run); self.collection._save()
            return self.result(request_id)
