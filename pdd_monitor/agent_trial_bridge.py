"""Source-bound Agent access to the original user-entered trial workflow.

Public competitor counts never become owned orders or costs. Trial persistence
is the original append-only profit_lab history, and publication uses the exact
ProfitService instance already owned by the dashboard service.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
import uuid

from .profit_lab import (ACTUAL_FIELDS, PLAN_FIELDS, CHECK_FIELDS, TRIAL_FIELDS,
                         evaluate_trial, load_trials, _trial)
from .project_maintenance import maintenance_lock
from .shop_management import SHOP_ID, require_active_shop


TOOLS = frozenset({'trial_read', 'trial_preview', 'trial_prepare'})
DRAFT_FIELDS = frozenset({'shop_id', 'observation_id', 'trial_id', 'expected_revision',
    'name', 'channel', 'own_product_ref', 'status', 'plan', 'actual', 'checks', 'notes', 'input_evidence'})
LABELS = {
    'name': '试品名称', 'channel': '销售渠道', 'own_product_ref': '自家商品编号',
    'status': '试品状态', 'notes': '记录说明', 'shop_id': '参考店铺', 'observation_id': '参考商品原卡',
    'plan.price': '计划每单售价', 'plan.goods_cost': '进货成本/单', 'plan.packaging_cost': '包装成本/单',
    'plan.shipping_cost': '运费/单', 'plan.platform_fee_rate_pct': '平台百分费率',
    'plan.platform_fee_fixed': '平台固定费/单', 'plan.refund_allowance': '售后损耗准备/单',
    'plan.ad_cost_per_order': '投放成本/单', 'plan.other_cost_per_order': '其他成本/单',
    'plan.tax_cost_per_order': '税费/单', 'plan.fixed_test_cost': '固定测试费用',
    'plan.max_loss_budget': '止损预算', 'plan.target_orders': '目标订单',
    'plan.review_after_orders': '复核样本订单', 'actual.period_start': '累计期间起始',
    'actual.period_end': '累计期间结束', 'actual.paid_orders': '实际支付订单',
    'actual.settled_orders': '实际结算订单', 'actual.net_receipts': '实际净回款',
    'actual.goods_cost': '累计进货成本', 'actual.packaging_cost': '累计包装费',
    'actual.shipping_cost': '累计运费', 'actual.platform_fees': '累计平台费',
    'actual.ad_spend': '累计投放费', 'actual.refund_extra_cost': '累计额外售后成本',
    'actual.tax_cost': '累计税费', 'actual.other_cost': '累计其他成本',
    'actual.fixed_cost': '累计固定成本', 'actual.settlement_complete': '是否全部结清',
    'actual.evidence_reference': '自填结算依据', 'checks.supply_confirmed': '供货已核验',
    'checks.rights_confirmed': '授权已核验', 'checks.spec_confirmed': '规格已核验',
}


def display(value):
    if value is None: return '待补充'
    if type(value) is bool: return '是' if value else '否'
    return str(value)[:240]


def expectation(trial, analysis):
    paid = analysis['actual_result']['paid_orders']
    target = trial['plan']['target_orders']
    result = dict(paid_orders=paid, target_orders=target,
        remaining_to_target=max(0, target - paid) if paid is not None and target is not None else None,
        target_met=paid >= target if paid is not None and target is not None else None,
        planned_surplus=analysis['plan_result']['planned_surplus'],
        actual_profit=analysis['actual_result']['actual_profit'], surplus_difference=None,
        comparison_state='needs_matching_order_count', platform_verified=False)
    if paid is not None and paid == target and result['planned_surplus'] is not None and result['actual_profit'] is not None:
        difference = Decimal(result['actual_profit']) - Decimal(result['planned_surplus'])
        result.update(surplus_difference=format(difference, 'f'),
            comparison_state='user_record_settled' if analysis['actual_result']['profit_is_final'] else 'user_record_provisional')
    return result


def _model_text(value, maximum=600):
    value = '' if value is None else str(value)
    value = re.sub(r'https?://\S+|[A-Za-z]:[\\/]\S+|(?:\\\\|//)[^\s，；]+|data:image\S+', '（来源保留本机）', value)
    value = re.sub(r'[\x00-\x08\x0b-\x1f]', '', value)
    return value[:maximum]


def _model_number(value):
    if type(value) not in (str, int, float, Decimal): return None
    if not re.fullmatch(r'-?\d{1,32}(?:\.\d{1,24})?', str(value)): return None
    return value if type(value) in (str, int, float) else str(value)


def _model_expectation(value):
    result = {key: _model_number(value.get(key)) for key in ('paid_orders', 'target_orders', 'remaining_to_target',
        'planned_surplus', 'actual_profit', 'surplus_difference')}
    result.update(target_met=value.get('target_met') if type(value.get('target_met')) is bool else None,
        comparison_state=_model_text(value.get('comparison_state'), 80), platform_verified=False)
    return result


def _model_analysis(analysis):
    if type(analysis) is not dict: return {}
    plan = analysis.get('plan_result') or {}
    actual = analysis.get('actual_result') or {}
    readiness = analysis.get('readiness') or {}
    recommendation = analysis.get('recommendation') or {}
    plan_result = {key: _model_number(plan.get(key)) for key in (
        'contribution_per_order', 'before_ad_contribution', 'max_ad_cost_per_order',
        'max_ad_after_fixed_per_order', 'variable_cost_per_order', 'platform_fee_per_order',
        'planned_surplus', 'break_even_orders')}
    plan_result.update(calculation_complete=plan.get('calculation_complete') is True, guaranteed_profit=False)
    actual_result = {key: _model_number(actual.get(key)) for key in ('actual_profit', 'cost_total',
            'net_receipts', 'paid_orders', 'settled_orders')}
    actual_result.update(settlement_complete=actual.get('settlement_complete') if type(actual.get('settlement_complete')) is bool else None,
        profit_is_final=actual.get('profit_is_final') is True, evidence_status=_model_text(actual.get('evidence_status'), 80), platform_verified=False)
    return dict(plan_result=plan_result, actual_result=actual_result,
        readiness=dict(ready=readiness.get('ready') is True,
            missing_fields=[_model_text(value, 80) for value in readiness.get('missing_fields', [])[:30]],
            unconfirmed_checks=[_model_text(value, 80) for value in readiness.get('unconfirmed_checks', [])[:3]]),
        recommendation=dict(code=_model_text(recommendation.get('code'), 60),
            label=_model_text(recommendation.get('label'), 80),
            reasons=[_model_text(value, 240) for value in recommendation.get('reasons', [])[:4]]),
        user_input_only=True, automatic_action=False)


def model_trial_result(result):
    """Bounded model packet; no saved-file paths, arbitrary notes or receipts."""
    value = {key: _model_text(result.get(key), 800) for key in ('status', 'tool', 'title', 'message', 'summary') if key in result}
    for key in ('shop_id', 'observation_id', 'total', 'truncated', 'business_data_written', 'website_collection_performed'):
        if key in result: value[key] = deepcopy(result[key])
    if 'analysis' in result: value['analysis'] = _model_analysis(result['analysis'])
    if 'expectation' in result:
        value['expectation'] = _model_expectation(result['expectation'])
    if 'missing_fields' in result:
        value['missing_fields'] = [_model_text(field, 80) for field in result['missing_fields'][:40]]
    if 'trials' in result:
        value['trials'] = []
        for row in result['trials'][:20]:
            item = {key: deepcopy(row.get(key)) for key in ('trial_id', 'revision', 'shop_id', 'observation_id')}
            item.update({key: _model_text(row.get(key), 240) for key in ('name', 'channel', 'own_product_ref', 'status')})
            item['plan'] = {key: _model_number(row.get('plan', {}).get(key)) for key in PLAN_FIELDS}
            # The source declaration may contain a report path or arbitrary
            # notes. Only its present/absent evidence status enters the model.
            item['actual'] = {key: _model_number(row.get('actual', {}).get(key)) for key in ACTUAL_FIELDS
                              if key not in ('evidence_reference', 'period_start', 'period_end', 'settlement_complete')}
            for key in ('period_start', 'period_end'):
                item['actual'][key] = _model_text(row.get('actual', {}).get(key), 80) or None
            item['actual']['settlement_complete'] = row.get('actual', {}).get('settlement_complete') if type(row.get('actual', {}).get('settlement_complete')) is bool else None
            item['checks'] = {key: row.get('checks', {}).get(key) if type(row.get('checks', {}).get(key)) is bool else None for key in CHECK_FIELDS}
            item.update(analysis=_model_analysis(row.get('analysis')), summary=_model_text(row.get('summary'), 800),
                        user_input_only=True, platform_verified=False)
            if 'expectation' in row:
                item['expectation'] = _model_expectation(row['expectation'])
            value['trials'].append(item)
        value.update(model_record_limit=20, model_records_truncated=len(result['trials']) > 20 or result.get('truncated') is True)
    return value


def summary(trial, analysis):
    plan, actual = analysis['plan_result'], analysis['actual_result']
    missing = analysis['readiness']['missing_fields']
    chunks = [analysis['recommendation']['label']]
    if plan['contribution_per_order'] is not None:
        chunks.append(f"计划每单贡献 {plan['contribution_per_order']} 元")
    if trial['plan']['max_loss_budget'] is not None:
        chunks.append(f"止损预算 {trial['plan']['max_loss_budget']} 元")
    paid, target = actual['paid_orders'], trial['plan']['target_orders']
    if paid is not None:
        chunks.append(f"自填支付订单 {paid}" + (f"/{target} 目标" if target else ''))
    if actual['actual_profit'] is not None:
        chunks.append(f"{actual['profit_label']} {actual['actual_profit']} 元")
    comparison = expectation(trial, analysis)
    if comparison['surplus_difference'] is not None:
        chunks.append(f"相同目标订单数下，比计划结余相差 {comparison['surplus_difference']} 元" +
                      ('（暂列，未结清）' if not actual['profit_is_final'] else '（用户记录）'))
    if missing:
        chunks.append('待补：' + '、'.join(LABELS.get(key, '订单归属资料') for key in missing[:5]))
    return '；'.join(chunks)


class TrialBridge:
    def __init__(self, service):
        self.service = service
        self.project = service.project

    def _query_reference(self, sid, oid):
        if type(sid) is not str or not SHOP_ID.fullmatch(sid) or type(oid) is not int or oid < 1:
            raise ValueError('请选择已核验店铺和真实商品原卡。')
        require_active_shop(self.project, sid)
        query = self.service.query()
        card = query._check_card(oid, sid)
        query._check_run(card['run_id'], sid)
        return query, card

    def read(self, arguments):
        if type(arguments) is not dict or set(arguments) - {'shop_id', 'observation_id'}:
            raise ValueError('试品查询只接受准确店铺或原卡条件。')
        sid, oid = arguments.get('shop_id'), arguments.get('observation_id')
        if sid is not None:
            if type(sid) is not str or not SHOP_ID.fullmatch(sid): raise ValueError('试品查询店铺无效。')
            require_active_shop(self.project, sid)
            self.service.query()._shop(sid)
        if oid is not None:
            if sid is None: raise ValueError('查询商品试品时须同时说明准确店铺。')
            self._query_reference(sid, oid)
        saved, _ = load_trials(self.project)
        matched = [row for row in saved if (sid is None or row['shop_id'] == sid)
                   and (oid is None or row['observation_id'] == oid)]
        trials, rows = [], []
        for row in matched[:100]:
            # An immutable trial history validates its own lineage, but not
            # cross-shop observation ownership; validate that independently.
            query = self.service.query()
            query._check_card(row['observation_id'], row['shop_id'])
            analysis = evaluate_trial(row)
            value = {key: deepcopy(row.get(key)) for key in ('trial_id', 'revision', 'name', 'shop_id',
                'observation_id', 'channel', 'own_product_ref', 'status', 'plan', 'actual', 'checks')}
            value.update(analysis=analysis, summary=summary(row, analysis), user_input_only=True,
                         expectation=expectation(row, analysis), platform_verified=False)
            trials.append(value)
            rows.append(dict(key=row['trial_id'], subject=row['name'], before='用户录入试品',
                             after=analysis['recommendation']['label'], reason=value['summary']))
        return dict(status='ok', tool='trial_read', title='成本与试卖进度', trials=trials, rows=rows,
            total=len(matched), truncated=len(matched) > 100,
            message=f'找到 {len(matched)} 份试品记录。' if matched else '尚无试品成本和自家实卖记录；竞品增长不能代表你的订单或利润。',
            business_data_written=False, website_collection_performed=False)

    def review_reference(self, arguments):
        """Resolve an exact saved trial independently of today's candidates."""
        if (type(arguments) is not dict or set(arguments) != {'trial_id', 'revision', 'shop_id', 'observation_id'}
                or type(arguments['trial_id']) is not str
                or type(arguments['revision']) is not int or arguments['revision'] < 1):
            raise ValueError('请选择有准确版本和商品来源的试品记录。')
        try:
            if str(uuid.UUID(arguments['trial_id'])) != arguments['trial_id']: raise ValueError()
        except (ValueError, AttributeError):
            raise ValueError('试品记录编号无效，请重新读取记录。')
        saved = next((row for row in load_trials(self.project)[0] if row['trial_id'] == arguments['trial_id']), None)
        if (saved is None or saved['revision'] != arguments['revision']
                or (saved['shop_id'], saved['observation_id']) != (arguments['shop_id'], arguments['observation_id'])):
            raise ValueError('试品版本或商品来源已变化，请读取最新记录后重新选择。')
        query, card = self._query_reference(saved['shop_id'], saved['observation_id'])
        analysis = evaluate_trial(saved)
        value = {key: deepcopy(saved.get(key)) for key in ('trial_id', 'revision', 'name', 'shop_id',
            'observation_id', 'channel', 'own_product_ref', 'status', 'plan', 'actual', 'checks')}
        value.update(analysis=analysis, summary=summary(saved, analysis), expectation=expectation(saved, analysis),
                     user_input_only=True, platform_verified=False)
        return dict(trial=model_trial_result({'trials': [value]})['trials'][0],
            snapshot=deepcopy(query._snapshot), run_id=card['run_id'],
            shop_id=saved['shop_id'], observation_id=saved['observation_id'])

    @staticmethod
    def _binding(sid, oid, state):
        workspace = state.get('workspace_state') or {}
        contexts = [state.get('turn_reference') or {},
                    dict(shop=workspace.get('last_result_shop'), products=workspace.get('last_products', []))]
        for reference in contexts:
            shop = reference.get('shop') or {}
            if shop.get('shop_id') == sid and any(type(row) is dict and row.get('observation_id') == oid
                                                for row in reference.get('products', [])):
                return True
        return False

    @staticmethod
    def _user_evidence(arguments, trial, old, state):
        proof = arguments.get('input_evidence', {})
        if type(proof) is not dict or len(proof) > 50 or set(proof) - set(LABELS):
            raise ValueError('成本和实卖数据需要对应的本次用户原话。')
        speech = [row.get('text', '') for row in state.get('history', [])
                  if type(row) is dict and row.get('role') == 'user']
        speech.extend(str(state.get(key) or '') for key in ('goal', 'message', '_trial_user_message'))
        for key in ('channel', 'own_product_ref'):
            value, previous = trial.get(key), (old or {}).get(key)
            if value == previous: continue
            quote = proof.get(key)
            if (type(quote) is not str or not 1 <= len(quote) <= 240
                    or not any(quote in line for line in speech)
                    or value is not None and value not in quote
                    or value is None and not any(word in quote for word in ('未知', '不清楚', '清空', '待补', '取消'))):
                raise ValueError(f'{LABELS[key]}需要明确提供，不能用竞品店铺或编号替代。')
        for group, fields in (('plan', PLAN_FIELDS), ('actual', ACTUAL_FIELDS), ('checks', CHECK_FIELDS)):
            for field in fields:
                value = trial[group][field]
                previous = (old or {}).get(group, {}).get(field)
                if value == previous: continue
                key = group + '.' + field
                quote = proof.get(key)
                if (type(quote) is not str or not 1 <= len(quote) <= 240
                        or not any(quote in line for line in speech)):
                    raise ValueError(f'{LABELS[key]}需要你明确提供；不从竞品数据推算。')
                if value is None:
                    if not any(word in quote for word in ('未知', '不清楚', '清空', '待补', '取消')):
                        raise ValueError(f'请明确是否清空{LABELS[key]}。')
                elif type(value) is bool:
                    positive = any(word in quote for word in ('已确认', '已核验', '已结清', '全部结清'))
                    negative = any(word in quote for word in ('未确认', '未核验', '未结清', '没结清'))
                    if (value and (not positive or negative)) or (not value and not negative):
                        raise ValueError(f'{LABELS[key]}需要明确核验状态。')
                elif field in ('period_start', 'period_end', 'evidence_reference'):
                    # Period normalization may convert the user's explicit
                    # timezone to UTC; provenance binds their submitted form.
                    submitted = arguments.get(group, {}).get(field, value)
                    if str(submitted) not in quote: raise ValueError(f'{LABELS[key]}需要完整用户原值。')
                else:
                    tokens = re.findall(r'(?<![\d.])-?\d+(?:\.\d+)?', quote)
                    try: has_value = any(Decimal(token) == Decimal(str(value)) for token in tokens)
                    except InvalidOperation: has_value = False
                    if not has_value: raise ValueError(f'{LABELS[key]}与用户提供的数值不一致。')

    def _draft(self, arguments, state, *, prepare=False):
        if type(arguments) is not dict or set(arguments) - DRAFT_FIELDS or type(state) is not dict:
            raise ValueError('试品输入字段无效。')
        if not prepare and 'expected_revision' in arguments:
            raise ValueError('预览不需要保存版本。')
        trial_id = arguments.get('trial_id')
        old = None
        if trial_id is not None:
            old = next((row for row in load_trials(self.project)[0] if row['trial_id'] == trial_id), None)
            if old is None: raise ValueError('试品记录不存在，请先读取当前记录。')
        sid = arguments.get('shop_id', (old or {}).get('shop_id'))
        oid = arguments.get('observation_id', (old or {}).get('observation_id'))
        if old and (sid, oid) != (old['shop_id'], old['observation_id']):
            raise ValueError('原试品队列不能改绑到另一店铺或商品。')
        if not self._binding(sid, oid, state):
            raise ValueError('先查看要跟进的商品；试品仅绑定本轮或上一答已展示的真实原卡。')
        query, card = self._query_reference(sid, oid)
        reference = state.get('snapshot_reference') or (state.get('_workspace_product_result') or {}).get('snapshot')
        if not reference or reference != query._snapshot:
            raise ValueError('商品资料已更新或未绑定来源，请重新查看候选。')
        trial = deepcopy(old) if old else dict(name=str(card.get('title') or '商品试卖')[:240],
            shop_id=sid, observation_id=oid, status='draft', plan={}, actual={}, checks={})
        for field in ('name', 'channel', 'own_product_ref', 'status', 'notes'):
            if field in arguments: trial[field] = deepcopy(arguments[field])
        for group in ('plan', 'actual', 'checks'):
            if group in arguments:
                if type(arguments[group]) is not dict: raise ValueError('成本、实卖和核验资料需要明确字段。')
                trial[group] = {**trial.get(group, {}), **deepcopy(arguments[group])}
        trial['trial_id'] = (old or {}).get('trial_id') or (str(uuid.uuid4()) if prepare else None)
        try:
            normal = _trial(trial, require_identity=prepare)
        except ValueError as error:
            field = str(error).split(':', 1)[0]
            raise ValueError(f"{LABELS.get(field, '试品资料')}填写无效，请核对金额、订单数和累计期间；未知值请留空。") from error
        self._user_evidence(arguments, normal, old, state)
        expected = arguments.get('expected_revision')
        if prepare:
            if type(expected) is not int or expected < 0 or expected != (old or {}).get('revision', 0):
                raise ValueError('试品原版本已变化，请读取最新记录后重新确认。')
            normal['revision'] = expected
        return normal, old, deepcopy(query._snapshot)

    def preview(self, arguments, state):
        trial, _, _ = self._draft(arguments, state)
        analysis = evaluate_trial(trial)
        missing = analysis['readiness']['missing_fields'] + analysis['readiness']['unconfirmed_checks']
        return dict(status='ok', tool='trial_preview', title='试品测算预览', analysis=analysis,
            shop_id=trial['shop_id'], observation_id=trial['observation_id'],
            summary=summary(trial, analysis), missing_fields=missing, expectation=expectation(trial, analysis),
            message=summary(trial, analysis) + '。预览尚未保存；竞品增长不是自家订单或利润。',
            rows=[dict(key='trial_preview', subject=trial['name'], before='尚未保存',
                after=analysis['recommendation']['label'], reason=summary(trial, analysis))],
            business_data_written=False, website_collection_performed=False)

    def prepare(self, arguments, state):
        if getattr(self.service, 'profit', None) is None:
            raise ValueError('试品保存尚未接入，当前不能保存。')
        trial, old, snapshot = self._draft(arguments, state, prepare=True)
        analysis = evaluate_trial(trial)
        rows = []
        if old is None:
            rows.append(dict(key='source', subject='参考商品', before='没有试品记录',
                after=trial['name'], reason='只保存试品计划；不会下单、投放或增加预算。'))
        for field in ('name', 'channel', 'own_product_ref', 'status', 'notes'):
            before, after = (old or {}).get(field), trial.get(field)
            if before != after:
                rows.append(dict(key=field, subject=LABELS[field], before=display(before), after=display(after), reason='本次试品资料'))
        for group, fields in (('plan', PLAN_FIELDS), ('actual', ACTUAL_FIELDS), ('checks', CHECK_FIELDS)):
            for field in fields:
                before, after = (old or {}).get(group, {}).get(field), trial[group][field]
                if before == after: continue
                key = group + '.' + field
                rows.append(dict(key=key, subject=LABELS[key], before=display(before), after=display(after), reason='按你明确提供的信息'))
        if not rows: raise ValueError('试品记录没有需要保存的变化。')
        return dict(kind='trial_prepare', title='保存试品决策记录', rows=rows,
            payload=dict(trial=trial, expected_revision=arguments['expected_revision']),
            proof=dict(source_snapshot=snapshot, previous_trial=deepcopy(old)), analysis=analysis)

    def apply(self, payload, proof):
        profit = getattr(self.service, 'profit', None)
        if profit is None: raise ValueError('试品保存尚未接入。')
        trial = payload['trial']
        with maintenance_lock(self.project, blocking=False):
            query, _ = self._query_reference(trial['shop_id'], trial['observation_id'])
            if query._snapshot != proof['source_snapshot']:
                raise ValueError('商品来源已更新，请重新核对试品方案。')
            current = next((row for row in load_trials(self.project)[0] if row['trial_id'] == trial['trial_id']), None)
            if current != proof['previous_trial']:
                raise ValueError('试品原版本已更新，未覆盖保存。')
            code, result = profit.start(payload)
            if code == 409: raise ValueError('原试品服务正在同步，请稍后重新准备。')
            receipt = result.get('receipt') or {}
            if code not in (202, 503) or receipt.get('status') not in ('saved', 'duplicate', 'unchanged'):
                raise ValueError('未取得试品原保存回执，请读取记录核对，不重复提交。')
            saved = next((row for row in load_trials(self.project)[0] if row['trial_id'] == trial['trial_id']), None)
            fields = [key for key in TRIAL_FIELDS if key not in ('revision', 'created_at', 'updated_at')]
            if not saved or saved['revision'] != receipt.get('revision') or any(saved.get(key) != trial.get(key) for key in fields):
                raise ValueError('试品保存回读尚未确认，请读取原记录核对，不重复提交。')
        publication = profit.status()
        published_receipt = publication.get('receipt') or {}
        bound = (type(receipt.get('record_sha256')) is str and re.fullmatch(r'[a-f0-9]{64}', receipt['record_sha256']) is not None
                 and all(published_receipt.get(key) == receipt.get(key) for key in ('trial_id', 'revision', 'record_sha256')))
        built = bound and publication.get('status') == 'succeeded' and published_receipt.get('dashboard_built') is True
        publication_status = publication.get('status') if bound else 'unconfirmed'
        message = '试品记录已保存并回读核对。' + ('面板已同步。' if built else '面板同步失败，记录已保留。' if publication_status == 'failed' else '面板同步结果待核对。' if not bound else '面板正在同步。')
        return dict(message=message, trial_id=saved['trial_id'], revision=saved['revision'],
            analysis=evaluate_trial(saved), dashboard_built=built, publication_status=publication_status,
            saved=True, verified=True, business_data_written=receipt['status'] == 'saved')
