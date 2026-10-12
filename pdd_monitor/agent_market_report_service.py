"""Automatically refresh reports for the user's authorized observation scope.

GET only enqueues read-only computation. Snapshot loading and independent
statistics happen on one worker, never on the HTTP request thread.
"""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import threading
import time

from .agent_market_report import build_market_dashboard, annotate_scope_associations, REPORT_VERSION

BEIJING = timezone(timedelta(hours=8))


class AgentMarketReportService:
    def __init__(self, service, *, builder=None, clock=None):
        self.service = service
        self.builder = builder or build_market_dashboard
        self.clock = clock or (lambda: datetime.now(BEIJING))
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.busy = False
        self.report = None
        self.key = None
        self.failed_key = None
        self.retry_at = 0
        self.message = ''

    def _current(self):
        scope = self.service.daily.scope()
        if not scope.get('enabled') or not scope.get('shop_ids'):
            return scope, None
        path = Path(self.service.project) / 'dashboard/src/data.json'
        stat = path.stat()
        value = dict(version=REPORT_VERSION, date=self.clock().astimezone(BEIJING).date().isoformat(),
            source=[stat.st_mtime_ns, stat.st_size], scope=scope)
        management = Path(self.service.project) / 'state/competitors/shop_management.json'
        if management.exists():
            meta = management.stat()
            value['management'] = [meta.st_mtime_ns, meta.st_size]
        key = hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        return scope, key

    def status(self):
        try:
            scope, key = self._current()
        except (OSError, ValueError, KeyError):
            return {'status': 'failed', 'report': None, 'report_current': False,
                'message': '观察清单或正式快照暂不可读，请让Agent核对分类与数据来源。'}
        with self.lock:
            ready = key is not None and key == self.key and self.report is not None
            if key and not ready and not self.busy and (key != self.failed_key or time.monotonic() >= self.retry_at):
                self.busy = True
                try:
                    threading.Thread(target=self._generate, args=(scope, key), name='agent-market-report-worker', daemon=True).start()
                except RuntimeError:
                    self.busy = False
                    self.failed_key, self.retry_at = key, time.monotonic() + 60
                    self.message = '报告后台任务暂未启动，稍后自动重新核对。'
            status = 'needs_scope' if key is None else 'complete' if ready else 'running' if self.busy else 'failed'
            return dict(status=status, report=deepcopy(self.report) if ready else None,
                report_current=ready, scope_label=scope.get('category_label'),
                message='跨店报告已按最新已入库数据更新。' if ready else
                    '正在后台读取全部观察店铺并核对统计；你可以继续与Agent沟通。' if status == 'running' else
                    '请告诉Agent需要持续调研的分类或具体店铺。' if status == 'needs_scope' else self.message,
                retry_after=5 if status == 'running' else 60)

    def _generate(self, scope, key):
        try:
            query = self.service.query()
            shops = [dict(shop_id=sid, shop_name=name) for sid, name in zip(scope['shop_ids'], scope['shop_names'])]
            report = self.builder(query, shops, now=self.clock(), project=self.service.project)
            report['scope_label'] = scope['category_label']
            report['scope']['label'] = scope['category_label']
            report['needs_review'] = scope.get('needs_review', [])
            if self.builder is build_market_dashboard:
                from .agent_workspace_data import WorkspaceData
                annotate_scope_associations(report, WorkspaceData(self.service)._catalog(), query)
            if self._current()[1] != key:
                raise ValueError('资料或观察范围已更新，正在重算。')
            with self.lock:
                self.report, self.key, self.failed_key, self.message = report, key, None, ''
        except Exception as exc:
            with self.lock:
                self.failed_key, self.retry_at = key, time.monotonic() + 60
                self.message = '本轮市场报告未通过核对，原数据保留；稍后自动重查。'
                # Keep a bounded technical diagnostic on the service, never in
                # product copy or the public response.
                self.last_error_type = type(exc).__name__
                self.last_error = str(exc)[:300]
        finally:
            with self.lock:
                self.busy = False

    def start(self):
        if self.thread is None:
            def work():
                while not self.stop.is_set():
                    self.status()
                    self.stop.wait(30)
            self.thread = threading.Thread(target=work, name='agent-market-report-refresh', daemon=True)
            self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)
