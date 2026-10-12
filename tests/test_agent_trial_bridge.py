"""Agent trial work uses only disposable original-store fixtures."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_trial_bridge import TrialBridge, model_trial_result
from pdd_monitor.agent_workspace_actions import WorkspaceActions
from pdd_monitor.dashboard_data import build_dashboard_snapshot
from pdd_monitor.profit_lab import load_trials, save_trial
from pdd_monitor.profit_service import ProfitService
from pdd_monitor.store import import_snapshot


class AgentTrialBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pdd_agent_trial_isolated_')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        for mall in (101, 202):
            source = dict(synthetic=True, shopName=f'SYNTHETIC shop {mall}',
                sourceUrl=f'https://mobile.yangkeduo.com/mall_page.html?mall_id={mall}',
                observedFrom='2026-10-04T01:00:00Z', observedTo='2026-10-04T01:05:00Z',
                status='complete', endBoundaryObserved=True,
                rows=[dict(viewOrder=1, title='SYNTHETIC product', goodsId=str(mall),
                    goodsUrl=f'https://mobile.yangkeduo.com/goods.html?goods_id={mall}',
                    salesRaw='已拼900件', priceRaw='¥4.5', imageUrl='https://example.invalid/test.png',
                    observedAt='2026-10-04T01:02:00Z', observedAtPrecision='batch_read')])
            path = self.project / f'{mall}.json'
            path.write_text(json.dumps(source), encoding='utf-8')
            import_snapshot(self.project / 'data', path)
        data = build_dashboard_snapshot(self.project / 'data', self.project / 'dashboard/data.json')
        self.query = AgentQuery(data)
        cards = sorted(self.query._cards.values(), key=lambda row: row['observation_id'])
        self.sid, self.oid = cards[0]['shop_id'], cards[0]['observation_id']
        self.other_sid, self.other_oid = cards[1]['shop_id'], cards[1]['observation_id']
        self.published = []
        self.publisher_release = threading.Event()
        self.publisher_release.set()
        def publisher(root):
            self.publisher_release.wait(2)
            self.published.append(root)
            return {'status': 'built'}
        self.service = SimpleNamespace(project=self.project, query=lambda: self.query,
            operations=SimpleNamespace(), profit=ProfitService(self.project, publisher))
        self.bridge = TrialBridge(self.service)
        self.state = dict(snapshot_reference=deepcopy(self.query._snapshot), history=[],
            workspace_state=dict(last_result_shop={'shop_id': self.sid},
                                 last_products=[{'observation_id': self.oid}]))

    def done(self):
        for _ in range(200):
            result = self.service.profit.status()
            if result['status'] != 'running': return result
            time.sleep(.005)
        self.fail('isolated publisher did not finish')

    def draft(self, **extra):
        return dict(shop_id=self.sid, observation_id=self.oid, **extra)

    def add_inputs(self, draft, values, group='plan'):
        draft[group] = values
        evidence = draft.setdefault('input_evidence', {})
        lines = []
        for key, value in values.items():
            quote = f'{group}.{key}为{value}'
            if type(value) is bool: quote += '，已确认已核验全部结清' if value else '，未确认未核验未结清'
            if value is None: quote += '，未知清空'
            evidence[group + '.' + key] = quote
            lines.append(quote)
        self.state['history'].append({'role': 'user', 'text': '；'.join(lines)})
        return draft

    def db_hashes(self):
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (self.project / 'data').glob('*.sqlite3')}

    def test_read_and_preview_do_not_save_or_publish_or_infer_public_sales(self):
        before = self.db_hashes()
        self.assertEqual(self.bridge.read({'shop_id': self.sid})['trials'], [])
        result = self.bridge.preview(self.draft(), self.state)
        self.assertIsNone(result['analysis']['plan_result']['contribution_per_order'])
        self.assertIsNone(result['analysis']['actual_result']['paid_orders'])
        self.assertIsNone(result['analysis']['actual_result']['actual_profit'])
        self.assertIn('竞品增长不是', result['message'])
        self.assertIn('plan.goods_cost', result['missing_fields'])
        self.assertEqual(self.published, [])
        self.assertFalse((self.project / 'state/profit_lab').exists())
        self.assertEqual(self.db_hashes(), before)

    def test_plan_preserves_unknown_and_explicit_zero_and_decimal(self):
        draft = self.add_inputs(self.draft(), {'price': '10', 'goods_cost': '2.55', 'shipping_cost': '0'})
        result = self.bridge.preview(draft, self.state)
        normalized = result['analysis']['plan_result']['normalized_plan']
        self.assertEqual(normalized['goods_cost'], '2.55')
        self.assertEqual(normalized['shipping_cost'], '0')
        self.assertIsNone(normalized['packaging_cost'])
        self.assertIsNone(result['analysis']['plan_result']['contribution_per_order'])

    def test_invalid_negative_nan_boolean_blank_and_unknown_cost_fields_reject(self):
        for value in ('-1', 'NaN', True, ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.bridge.preview(self.add_inputs(self.draft(), {'goods_cost': value}), self.state)
        with self.assertRaises(ValueError):
            self.bridge.preview(self.draft(plan={'guessed_margin': '20'}), self.state)

    def test_model_cannot_invent_cost_actual_or_check_or_use_assistant_quote(self):
        for draft in (self.draft(plan={'goods_cost': '4.5'}), self.draft(actual={'paid_orders': 900}),
                      self.draft(checks={'rights_confirmed': True})):
            with self.assertRaises(ValueError): self.bridge.preview(draft, self.state)
        draft = self.draft(plan={'goods_cost': '2'}, input_evidence={'plan.goods_cost': '进货成本2元'})
        self.state['history'] = [{'role': 'assistant', 'text': '进货成本2元'}]
        with self.assertRaises(ValueError): self.bridge.preview(draft, self.state)
        self.state['history'] = [{'role': 'user', 'text': '进货成本3元'}]
        with self.assertRaises(ValueError): self.bridge.preview(draft, self.state)

    def test_numeric_quote_after_chinese_is_accepted_but_wrong_value_rejected(self):
        self.state['goal'] = '进货成本3元，运费2元'
        draft = self.draft(plan={'goods_cost': '3', 'shipping_cost': '2'},
            input_evidence={'plan.goods_cost': '进货成本3元', 'plan.shipping_cost': '运费2元'})
        self.assertEqual(self.bridge.preview(draft, self.state)['status'], 'ok')
        draft['plan']['goods_cost'] = '4'
        with self.assertRaises(ValueError): self.bridge.preview(draft, self.state)

    def test_wrong_shop_unshown_card_and_changed_snapshot_cannot_prepare(self):
        for draft in (self.draft(shop_id_override=None),
                      dict(shop_id=self.other_sid, observation_id=self.oid, expected_revision=0),
                      dict(shop_id=self.other_sid, observation_id=self.other_oid, expected_revision=0)):
            with self.assertRaises(ValueError): self.bridge.prepare(draft, self.state)
        self.state['snapshot_reference']['id'] = 'obsolete'
        with self.assertRaises(ValueError): self.bridge.prepare(self.draft(expected_revision=0), self.state)
        self.assertEqual(load_trials(self.project)[0], [])

    def test_fixed_turn_reference_accepts_original_product_after_last_products_change(self):
        self.state['turn_reference'] = dict(shop={'shop_id': self.sid}, products=[{'observation_id': self.oid}])
        self.state['workspace_state'] = dict(last_result_shop={'shop_id': self.other_sid},
                                           last_products=[{'observation_id': self.other_oid}])
        result = self.bridge.preview(self.draft(), self.state)
        self.assertEqual(result['observation_id'], self.oid)

    def test_save_only_after_exact_registered_proposal_and_readback_original_history(self):
        before = self.db_hashes()
        actions = WorkspaceActions(self.service)
        draft = self.add_inputs(self.draft(expected_revision=0, name='自家样品', channel='自填渠道',
            own_product_ref='own-A'), {'goods_cost': '3', 'max_loss_budget': '50'})
        draft['input_evidence'].update(channel='销售渠道是自填渠道', own_product_ref='自家编号是own-A')
        self.state['history'].append({'role': 'user', 'text': '销售渠道是自填渠道，自家编号是own-A'})
        proposal = actions.prepare('trial_prepare', draft, self.state)
        self.assertEqual(load_trials(self.project)[0], [])
        changed = deepcopy(proposal); changed['payload']['trial']['plan']['goods_cost'] = '0'
        with self.assertRaises(ValueError): actions.apply(changed)
        saved = actions.apply(proposal)
        self.done()
        self.assertTrue(saved['saved']); self.assertTrue(saved['verified'])
        self.assertEqual(actions.apply(proposal), saved)
        self.assertEqual(len(self.published), 1)
        values, files = load_trials(self.project)
        self.assertEqual(len(files), 1)
        self.assertEqual(values[0]['plan']['goods_cost'], '3')
        self.assertEqual(values[0]['plan']['max_loss_budget'], '50')
        self.assertEqual(values[0]['revision'], 1)
        self.assertEqual(self.db_hashes(), before)
        read = actions.prepare('trial_read', {'shop_id': self.sid})
        self.assertEqual(read['trials'][0]['revision'], 1)
        self.assertIn('止损预算 50 元', read['trials'][0]['summary'])

    def test_old_revision_or_intervening_save_cannot_overwrite(self):
        first = self.bridge.prepare(self.draft(expected_revision=0), self.state)
        self.bridge.apply(first['payload'], first['proof']); self.done()
        trial = load_trials(self.project)[0][0]
        with self.assertRaises(ValueError):
            self.bridge.prepare(self.draft(trial_id=trial['trial_id'], expected_revision=0), self.state)
        args = self.draft(trial_id=trial['trial_id'], expected_revision=1, notes='new draft')
        proposal = self.bridge.prepare(args, self.state)
        changed = dict(trial, notes='separate newer version')
        save_trial(self.project, changed, 1)
        with self.assertRaises(ValueError): self.bridge.apply(proposal['payload'], proposal['proof'])
        self.assertEqual(load_trials(self.project)[0][0]['notes'], 'separate newer version')

    def test_existing_trial_cannot_rebind_other_shop_and_source_change_before_apply(self):
        first = self.bridge.prepare(self.draft(expected_revision=0), self.state)
        self.bridge.apply(first['payload'], first['proof']); self.done()
        value = load_trials(self.project)[0][0]
        with self.assertRaises(ValueError):
            self.bridge.prepare(dict(trial_id=value['trial_id'], expected_revision=1,
                shop_id=self.other_sid, observation_id=self.other_oid), self.state)
        proposal = self.bridge.prepare(self.draft(trial_id=value['trial_id'], expected_revision=1, notes='new'), self.state)
        self.query._snapshot['id'] = 'updated'
        with self.assertRaises(ValueError): self.bridge.apply(proposal['payload'], proposal['proof'])
        self.assertEqual(load_trials(self.project)[0][0]['revision'], 1)

    def test_original_actuals_and_expected_order_progress_are_read_without_totaling_shops(self):
        from tests.test_profit_lab import plan, actual
        record = dict(trial_id=str(uuid.uuid4()), name='自家试卖', shop_id=self.sid, observation_id=self.oid,
            channel='测试', own_product_ref='own-A', status='testing', plan=plan(), actual=actual(),
            checks={'supply_confirmed': True, 'rights_confirmed': True, 'spec_confirmed': True})
        save_trial(self.project, record, 0)
        read = self.bridge.read({'shop_id': self.sid, 'observation_id': self.oid})
        value = read['trials'][0]
        self.assertIn('自填支付订单 10/10 目标', value['summary'])
        self.assertFalse(value['platform_verified'])
        self.assertEqual(value['analysis']['actual_result']['actual_profit'], '140')
        self.assertEqual(value['expectation']['comparison_state'], 'user_record_settled')
        self.assertEqual(value['expectation']['surplus_difference'], '-190')
        self.assertIn('相同目标订单数下', value['summary'])
        self.assertNotIn('total_profit', read)
        self.assertEqual(self.bridge.read({'shop_id': self.other_sid})['trials'], [])

    def test_actual_different_order_count_or_unsettled_never_claims_complete_plan_success(self):
        from tests.test_profit_lab import plan, actual
        record = dict(trial_id=str(uuid.uuid4()), name='自家试卖', shop_id=self.sid, observation_id=self.oid,
            channel='测试', own_product_ref='own-A', status='testing', plan=plan(), actual=actual(),
            checks={'supply_confirmed': True, 'rights_confirmed': True, 'spec_confirmed': True})
        record['actual']['settlement_complete'] = False
        save_trial(self.project, record, 0)
        value = self.bridge.read({'shop_id': self.sid})['trials'][0]
        self.assertEqual(value['expectation']['comparison_state'], 'user_record_provisional')
        self.assertIn('暂列，未结清', value['summary'])
        record['actual'].update(paid_orders=12, settled_orders=12)
        save_trial(self.project, record, 1)
        value = self.bridge.read({'shop_id': self.sid})['trials'][0]
        self.assertIsNone(value['expectation']['surplus_difference'])
        self.assertEqual(value['expectation']['comparison_state'], 'needs_matching_order_count')

    def test_read_rechecks_card_shop_ownership_even_for_integrity_valid_trial_history(self):
        record = dict(trial_id=str(uuid.uuid4()), name='wrong binding', shop_id=self.sid,
                      observation_id=self.other_oid, status='draft', plan={}, actual={}, checks={})
        save_trial(self.project, record, 0)
        with self.assertRaises(ValueError): self.bridge.read({'shop_id': self.sid})

    def test_other_trial_publisher_success_cannot_prove_this_trial_dashboard_built(self):
        proposal = self.bridge.prepare(self.draft(expected_revision=0), self.state)
        with patch.object(self.service.profit, 'status', return_value=dict(status='succeeded',
            receipt={'trial_id': str(uuid.uuid4()), 'revision': 1, 'record_sha256': 'different', 'dashboard_built': True})):
            result = self.bridge.apply(proposal['payload'], proposal['proof'])
        self.done()
        self.assertTrue(result['saved'])
        self.assertFalse(result['dashboard_built'])
        self.assertEqual(result['publication_status'], 'unconfirmed')

    def test_pending_publication_readback_is_saved_without_claiming_publish_completed(self):
        self.publisher_release.clear()
        try:
            proposal = self.bridge.prepare(self.draft(expected_revision=0), self.state)
            result = self.bridge.apply(proposal['payload'], proposal['proof'])
            self.assertTrue(result['saved']); self.assertFalse(result['dashboard_built'])
            self.assertEqual(result['publication_status'], 'running')
            self.assertIn('正在同步', result['message'])
        finally:
            self.publisher_release.set()
            self.done()

    def test_publication_failure_preserves_original_saved_record_and_does_not_claim_synced(self):
        self.service.profit.publisher = lambda root: {'status': 'failed'}
        proposal = self.bridge.prepare(self.draft(expected_revision=0), self.state)
        result = self.bridge.apply(proposal['payload'], proposal['proof'])
        self.done()
        self.assertTrue(result['saved'])
        self.assertFalse(result['dashboard_built'])
        self.assertEqual(load_trials(self.project)[0][0]['revision'], 1)
        self.assertEqual(self.service.profit.status()['status'], 'failed')

    def test_prepare_requires_original_service_revision_and_unknown_fields_rejected(self):
        del self.service.profit
        with self.assertRaises(ValueError): self.bridge.prepare(self.draft(expected_revision=0), self.state)
        with self.assertRaises(ValueError): self.bridge.read({'path': 'api-config'})
        with self.assertRaises(ValueError): self.bridge.read({'observation_id': self.oid})
        with self.assertRaises(ValueError): self.bridge.preview(self.draft(api_key='not-read'), self.state)

    def test_real_trial_model_packet_preserves_numbers_without_private_notes_paths_or_receipts(self):
        from tests.test_profit_lab import plan, actual
        record = dict(trial_id=str(uuid.uuid4()), name='试品 C:\\private\\name.txt', shop_id=self.sid,
            observation_id=self.oid, channel='https://private.invalid/channel', own_product_ref='own-A',
            status='testing', plan=plan(), actual=actual(),
            checks={'supply_confirmed': True, 'rights_confirmed': True, 'spec_confirmed': True},
            notes='PRIVATE-NOTES-TOKEN')
        record['actual']['evidence_reference'] = 'C:\\secret\\settlement.csv PRIVATE-EVIDENCE-TOKEN'
        save_trial(self.project, record, 0)
        original = self.bridge.read({'shop_id': self.sid})
        original['receipt'] = {'path': 'C:\\secret\\saved.json', 'confirmation_token': 'PRIVATE-RECEIPT-TOKEN'}
        packet = model_trial_result(original)
        encoded = json.dumps(packet, ensure_ascii=False)
        for forbidden in ('PRIVATE-NOTES-TOKEN', 'PRIVATE-EVIDENCE-TOKEN', 'PRIVATE-RECEIPT-TOKEN',
                          'secret', 'private.invalid', 'private\\\\name.txt'):
            self.assertNotIn(forbidden, encoded)
        value = packet['trials'][0]
        self.assertEqual(value['plan']['goods_cost'], '30')
        self.assertEqual(value['actual']['net_receipts'], '800')
        self.assertEqual(value['analysis']['actual_result']['actual_profit'], '140')
        self.assertEqual(value['expectation']['surplus_difference'], '-190')
        self.assertNotIn('evidence_reference', value['actual'])
        self.assertFalse(value['platform_verified'])

    def test_model_projection_caps_records_and_drops_unexpected_numeric_payloads(self):
        result = self.bridge.preview(self.draft(), self.state)
        result['analysis']['plan_result']['contribution_per_order'] = 'C:\\secret\\api.json'
        result['analysis']['unexpected'] = {'api_key': 'PRIVATE-API-TOKEN'}
        packet = model_trial_result(result)
        self.assertIsNone(packet['analysis']['plan_result']['contribution_per_order'])
        self.assertNotIn('PRIVATE-API-TOKEN', json.dumps(packet))
        packet = model_trial_result(dict(status='ok', trials=[{'name': f'trial{i}'} for i in range(21)], total=21))
        self.assertEqual(len(packet['trials']), 20)
        self.assertTrue(packet['model_records_truncated'])
        self.assertEqual(packet['total'], 21)

    def test_missing_owned_channel_and_product_ref_are_not_filled_from_competitor(self):
        result = self.bridge.preview(self.draft(), self.state)
        self.assertIn('channel', result['missing_fields'])
        self.assertIn('own_product_ref', result['missing_fields'])
        with self.assertRaises(ValueError): self.bridge.preview(self.draft(channel='拼多多', own_product_ref='101'), self.state)
        draft = self.draft(channel='拼多多', own_product_ref='own-A',
            input_evidence={'channel': '销售渠道是拼多多', 'own_product_ref': '自家编号是own-A'})
        self.state['history'].append({'role': 'user', 'text': '销售渠道是拼多多，自家编号是own-A'})
        self.assertEqual(self.bridge.preview(draft, self.state)['status'], 'ok')

    def test_user_timezone_period_provenance_uses_user_form_and_original_normalization(self):
        draft = self.add_inputs(self.draft(), {'period_start': '2026-10-01T00:00:00+08:00',
            'period_end': '2026-10-04T00:00:00+08:00'}, group='actual')
        result = self.bridge.preview(draft, self.state)
        self.assertEqual(result['status'], 'ok')
        value, _, _ = self.bridge._draft(draft, self.state)
        self.assertEqual(value['actual']['period_start'], '2026-09-30T16:00:00Z')

    def test_review_saved_trial_uses_original_revision_source_and_safe_model_record_without_writes(self):
        record = dict(trial_id=str(uuid.uuid4()), name='saved record', shop_id=self.sid,
            observation_id=self.oid, status='draft', plan={}, actual={}, checks={},
            notes='PRIVATE-TRIAL-NOTES')
        saved = save_trial(self.project, record, 0)['trial']
        before = self.db_hashes()
        reference = {key: saved[key] for key in ('trial_id', 'revision', 'shop_id', 'observation_id')}
        result = self.bridge.review_reference(reference)
        self.assertEqual(result['trial']['trial_id'], saved['trial_id'])
        self.assertEqual(result['trial']['revision'], 1)
        self.assertEqual(result['run_id'], self.query._cards[self.oid]['run_id'])
        self.assertEqual(result['snapshot'], self.query._snapshot)
        self.assertNotIn('PRIVATE-TRIAL-NOTES', json.dumps(result))
        self.assertEqual(self.db_hashes(), before)
        self.assertEqual(self.published, [])
        self.assertEqual(load_trials(self.project)[0][0]['revision'], 1)

    def test_review_saved_trial_requires_exact_version_and_same_shop_card(self):
        saved = save_trial(self.project, dict(trial_id=str(uuid.uuid4()), name='saved',
            shop_id=self.sid, observation_id=self.oid, status='draft', plan={}, actual={}, checks={}), 0)['trial']
        reference = {key: saved[key] for key in ('trial_id', 'revision', 'shop_id', 'observation_id')}
        for arguments in (dict(reference, revision=0), dict(reference, revision=True),
            dict(reference, shop_id=self.other_sid), dict(reference, observation_id=self.other_oid),
            dict(reference, trial_id=str(uuid.uuid4())), dict(reference, path='C:\\secret\\api.json')):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.bridge.review_reference(arguments)
        save_trial(self.project, dict(saved, notes='new version'), 1)
        with self.assertRaises(ValueError): self.bridge.review_reference(reference)
        self.assertEqual(self.published, [])


if __name__ == '__main__': unittest.main()
