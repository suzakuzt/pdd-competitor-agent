"""Guided intent, explicit choice and confirmation with synthetic targets only."""
from copy import deepcopy
import time
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_service import AgentService
from scripts.collection_skill import CollectionError
from tests import test_agent_operations as fixtures
A, B, CAT = fixtures.A, fixtures.B, fixtures.CAT


class AgentDialogueTests(unittest.TestCase):
    setUp = fixtures.OperationTests.setUp
    settled = fixtures.OperationTests.settled

    def offer(self, message='采集'):
        code, value = self.ops.start({'message': message})
        self.assertEqual(code, 200)
        self.assertEqual(value['status'], 'awaiting_choice')
        self.assertEqual(self.collection.starts, [])
        return value

    def choose(self, offer, label='合成乙店', type='shop'):
        option = next(row for row in offer['choices'] if row['label']==label and row['type']==type)
        return self.ops.start({'operation_choice': {'token': offer['dialogue_token'], 'option': option['id']}})[1]

    def test_bare_natural_intents_ask_and_do_not_default_selected_or_first_shop(self):
        for message in ('采集', '帮我采集一下吧', '我想采集', '先采集', '我想更新店铺数据'):
            value = self.offer(message)
            self.assertEqual({row['label'] for row in value['choices'] if row['type']=='shop'}, {'合成甲店','合成乙店'})
            code, waiting = self.ops.start({'operation_context': value['dialogue_token'], 'message': '好的'})
            self.assertEqual(waiting['status'], 'awaiting_choice')
            self.assertEqual(self.collection.starts, [])

    def test_pick_then_short_confirmation_runs_only_the_named_target_once(self):
        offer=self.offer(); preview=self.choose(offer)
        self.assertEqual(preview['status'],'awaiting_confirmation')
        self.assertEqual(preview['targets'],[{'shop_id':B,'shop_name':'合成乙店'}])
        self.assertEqual(self.collection.starts,[])
        _, accepted=self.ops.start({'operation_context':preview['dialogue_token'],'message':'好的'})
        self.assertEqual(self.settled(accepted['request_id'])['status'],'completed')
        _, repeated=self.ops.start({'operation_confirmation':preview['confirmation_token']})
        self.assertEqual(repeated['request_id'],accepted['request_id'])
        self.assertEqual(self.collection.starts,[{'shop_id':B,'kind':'shop'}])

    def test_reply_with_full_shop_name_is_only_a_preview(self):
        offer=self.offer()
        code, preview=self.ops.start({'operation_context':offer['dialogue_token'],'message':'合成乙店'})
        self.assertEqual(preview['status'],'awaiting_confirmation')
        self.assertEqual(preview['targets'][0]['shop_id'],B)
        self.assertEqual(self.collection.starts,[])

    def test_no_context_confirmation_never_launches(self):
        self.assertEqual(self.ops.start({'message':'确认'})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_category_is_concrete_and_confirmation_rechecks_membership(self):
        offer=self.offer(); preview=self.choose(offer,'二次元','category')
        self.assertEqual({row['shop_id'] for row in preview['targets']},{A,B})
        self.collection.targets[1]['shop_category']='unclassified'
        self.assertEqual(self.ops.start({'operation_confirmation':preview['confirmation_token']})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_deleted_identity_changed_or_new_onboarding_never_uses_old_preview(self):
        for field,value in [('is_deleted',True),('identity_conflict',True),('stable_identifier','different')]:
            offer=self.offer(); preview=self.choose(offer)
            original=deepcopy(self.collection.targets[1])
            self.collection.targets[1][field]=value
            if field=='stable_identifier': self.collection.targets[1]['identity_kind']='mall_id'
            self.assertEqual(self.ops.start({'operation_confirmation':preview['confirmation_token']})[1]['status'],'clarify')
            self.collection.targets[1]=original
        self.assertEqual(self.collection.starts,[])

    def test_cancel_preview_blocks_later_button_and_old_context(self):
        offer=self.offer(); preview=self.choose(offer)
        self.assertEqual(self.ops.start({'operation_context':offer['dialogue_token'],'message':'取消'})[1]['status'],'cancelled')
        self.assertEqual(self.ops.start({'operation_confirmation':preview['confirmation_token']})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_foreign_option_and_changed_selection_are_not_accepted(self):
        offer=self.offer(); second=self.offer()
        foreign=second['choices'][0]['id']
        self.assertEqual(self.ops.start({'operation_choice':{'token':offer['dialogue_token'],'option':foreign}})[1]['status'],'clarify')
        self.choose(offer)
        other=next(row for row in offer['choices'] if row['label']=='合成甲店')
        self.assertEqual(self.ops.start({'operation_choice':{'token':offer['dialogue_token'],'option':other['id']}})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_duplicate_choice_reuses_preview_instead_of_multiple_sessions(self):
        offer=self.offer(); one=self.choose(offer); two=self.choose(offer)
        self.assertEqual(one['confirmation_token'],two['confirmation_token'])
        self.assertEqual(self.collection.starts,[])

    def test_duplicate_choice_after_confirmation_returns_original_receipt(self):
        offer=self.offer(); preview=self.choose(offer)
        accepted=self.ops.start({'operation_context':preview['dialogue_token'],'message':'好的'})[1]
        self.settled(accepted['request_id'])
        repeated=self.choose(offer)
        self.assertEqual(repeated['request_id'],accepted['request_id'])
        self.assertEqual(self.collection.starts,[{'shop_id':B,'kind':'shop'}])

    def test_guided_status_failure_is_readable_and_never_submits(self):
        offer=self.offer('查看采集进度')
        with patch.object(self.ops,'call',side_effect=CollectionError('unavailable','采集状态暂不可用。')):
            result=self.choose(offer)
        self.assertEqual(result['status'],'clarify')
        self.assertEqual(result['message'],'采集状态暂不可用。')
        self.assertEqual(self.collection.starts,[])

    def test_guided_confirmation_with_unreadable_catalog_never_launches(self):
        preview=self.choose(self.offer())
        with patch.object(self.ops,'catalog',side_effect=OSError('internal diagnostic')):
            result=self.ops.start({'operation_confirmation':preview['confirmation_token']})[1]
        self.assertEqual(result['status'],'clarify')
        self.assertNotIn('internal',result['message'])
        self.assertEqual(self.collection.starts,[])

    def test_expired_choice_and_restart_do_not_submit(self):
        offer=self.offer(); self.ops.dialogue.sessions[offer['dialogue_token']]['created']-=901
        self.assertEqual(self.choose(offer)['status'],'clarify')
        offer=self.offer(); preview=self.choose(offer)
        self.ops.dialogue.sessions={}
        self.assertEqual(self.ops.start({'operation_confirmation':preview['confirmation_token']})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_progress_selection_reads_without_queue_or_confirmation(self):
        offer=self.offer('查看采集进度'); result=self.choose(offer)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['rows'][0]['shop_id'],B)
        self.assertIsNone(result['rows'][0]['job'])
        self.assertEqual(self.collection.starts,[])

    def test_partial_and_duplicate_names_ask_for_explicit_scoped_choice(self):
        offer=self.offer('采集合成'); self.assertEqual(len([row for row in offer['choices'] if row['type']=='shop']),2)
        self.collection.targets[1].update(display_name='合成甲店',observed_shop_name='合成甲店')
        offer=self.offer('采集合成甲店')
        self.assertEqual(len(offer['choices']),2)
        # Hidden option binds one full verified target; text alone remains ambiguous.
        result=self.ops.start({'operation_context':offer['dialogue_token'],'message':'合成甲店'})[1]
        self.assertEqual(result['status'],'awaiting_choice')
        self.assertEqual(self.collection.starts,[])

    def test_unverified_zero_history_and_deleted_shops_are_not_offered(self):
        self.collection.targets[0]['run_count']=0
        offer=self.offer()
        self.assertEqual({row['label'] for row in offer['choices'] if row['type']=='shop'},{'合成乙店'})
        self.collection.targets[1]['is_deleted']=True
        self.assertEqual(self.ops.start({'message':'采集'})[1]['status'],'clarify')
        self.assertEqual(self.collection.starts,[])

    def test_instruction_examples_negation_and_arbitrary_commands_do_not_offer_execution(self):
        for message in ('不要采集','怎么采集','例如采集','采集当前店铺','采集第一家','采集; calc.exe','采集合成甲店并删除全部记录'):
            self.assertEqual(self.ops.start({'message':message})[1]['status'],'clarify',message)
        self.assertEqual(self.collection.starts,[])

    def test_guided_protocol_never_reads_snapshot_or_invokes_model(self):
        planner=Mock(); factory=Mock(side_effect=AssertionError('No snapshot'))
        service=AgentService(self.project,planner,query_factory=factory,operations=self.ops)
        offer=service.start({'message':'采集'})[1]
        choice=next(row for row in offer['choices'] if row['label']=='合成乙店')
        preview=service.start({'operation_choice':{'token':offer['dialogue_token'],'option':choice['id']}})[1]
        service.start({'operation_context':preview['dialogue_token'],'message':'取消'})
        planner.plan.assert_not_called(); factory.assert_not_called()
        self.assertEqual(self.collection.starts,[])

    def multi_offer(self, *, scoped=True, notes=None):
        directory, shops = self.ops.catalog()
        code, offer = self.ops.dialogue.offer(directory, shops, candidates=list(shops.values()),
            allow_multiple=True, scope_category_id=CAT if scoped else None,
            message='核对分类店铺后，选择本次要采集的店铺。', notes=notes)
        self.assertEqual(code, 200)
        self.assertEqual(offer['status'], 'awaiting_choice')
        self.assertTrue(offer['allow_multiple'])
        self.assertTrue(all(row['type'] == 'shop' for row in offer['choices']))
        self.assertEqual(self.collection.starts, [])
        return offer

    def pick_multiple(self, offer, names):
        ids = [row['id'] for row in offer['choices'] if row['label'] in names]
        return self.ops.start({'operation_choice': {'token': offer['dialogue_token'], 'options': ids}})[1]

    def test_multiselect_notes_are_public_per_shop_but_internal_scope_is_not(self):
        offer = self.multi_offer(notes={A: '昨天已采集 · 共有二十件', B: '今天待更新'})
        alpha = next(row for row in offer['choices'] if row['label'] == '合成甲店')
        self.assertIn('昨天已采集', alpha['note'])
        self.assertIn('二次元', alpha['note'])
        self.assertEqual(set(alpha), {'id', 'label', 'note', 'type'})
        self.assertNotIn('notes', offer)
        self.assertNotIn('scope_category_id', offer)
        self.assertNotIn('allow_multiple', self.offer())

    def test_partial_multiselect_only_previews_then_confirms_selected_exact_shops(self):
        other = 'shop_' + 'c' * 24
        self.collection.targets.append(dict(shop_id=other, display_name='合成丙店', observed_shop_name='合成丙店',
                                            run_count=1, shop_category=CAT))
        offer = self.multi_offer()
        preview = self.pick_multiple(offer, {'合成甲店', '合成乙店'})
        self.assertEqual(preview['status'], 'awaiting_confirmation')
        self.assertEqual({row['shop_id'] for row in preview['targets']}, {A, B})
        self.assertNotIn(other, [row['shop_id'] for row in preview['targets']])
        self.assertEqual(self.collection.starts, [])
        accepted = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertEqual(self.settled(accepted['request_id'])['status'], 'completed')
        self.assertEqual({row['shop_id'] for row in self.collection.starts}, {A, B})
        self.assertEqual(len(self.collection.starts), 2)

    def test_multiselect_one_is_an_exact_subset_and_does_not_default_first(self):
        offer = self.multi_offer()
        preview = self.pick_multiple(offer, {'合成甲店'})
        self.assertEqual(preview['targets'], [{'shop_id': A, 'shop_name': '合成甲店'}])
        self.assertEqual(self.collection.starts, [])
        accepted = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.settled(accepted['request_id'])
        self.assertEqual(self.collection.starts, [{'shop_id': A, 'kind': 'shop'}])

    def test_multi_choice_reordered_repeat_and_confirmation_are_idempotent(self):
        offer = self.multi_offer()
        ids = [row['id'] for row in offer['choices']]
        payload = {'operation_choice': {'token': offer['dialogue_token'], 'options': ids}}
        preview = self.ops.start(payload)[1]
        payload['operation_choice']['options'] = list(reversed(ids))
        repeated = self.ops.start(payload)[1]
        self.assertEqual(repeated['confirmation_token'], preview['confirmation_token'])
        self.assertEqual(self.collection.starts, [])
        accepted = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.settled(accepted['request_id'])
        again = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertEqual(again['request_id'], accepted['request_id'])
        self.assertEqual(self.ops.start(payload)[1]['request_id'], accepted['request_id'])
        self.assertEqual(len(self.collection.starts), 2)

    def test_multi_payload_rejects_duplicate_empty_oversized_invalid_and_mixed_forms(self):
        offer = self.multi_offer()
        one = offer['choices'][0]['id']
        for options in ([], [one, one], [one] * 51, one, [None], [123], ['invalid']):
            result = self.ops.start({'operation_choice': {'token': offer['dialogue_token'], 'options': options}})[1]
            self.assertEqual(result['status'], 'clarify')
        malformed = {'token': offer['dialogue_token'], 'option': one, 'options': [one]}
        self.assertEqual(self.ops.start({'operation_choice': malformed})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_multi_payload_rejects_other_session_options_and_old_single_choice_session(self):
        offer, other = self.multi_offer(), self.multi_offer()
        mixed = [offer['choices'][0]['id'], other['choices'][1]['id']]
        self.assertEqual(self.ops.start({'operation_choice': {'token': offer['dialogue_token'], 'options': mixed}})[1]['status'], 'clarify')
        single = self.offer()
        ids = [row['id'] for row in single['choices'] if row['type'] == 'shop']
        self.assertEqual(self.ops.start({'operation_choice': {'token': single['dialogue_token'], 'options': ids}})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_multi_payload_rejects_category_choices_even_if_session_is_multiselect(self):
        offer = self.multi_offer()
        session = self.ops.dialogue.sessions[offer['dialogue_token']]
        session['choices'][0]['type'] = 'category'
        self.assertEqual(self.pick_multiple(offer, {row['label'] for row in offer['choices']})['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_changed_multiselect_is_not_a_new_authorization_from_the_same_choice(self):
        offer = self.multi_offer()
        self.pick_multiple(offer, {'合成甲店'})
        self.assertEqual(self.pick_multiple(offer, {'合成甲店', '合成乙店'})['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_scoped_selection_and_confirmation_recheck_selected_category_membership(self):
        offer = self.multi_offer()
        self.collection.targets[0]['shop_category'] = 'unclassified'
        self.assertEqual(self.pick_multiple(offer, {'合成甲店'})['status'], 'clarify')
        self.collection.targets[0]['shop_category'] = CAT
        offer = self.multi_offer()
        preview = self.pick_multiple(offer, {'合成甲店'})
        self.collection.targets[0]['shop_category'] = 'unclassified'
        self.assertEqual(self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_scoped_confirmation_rejects_removed_category_even_if_target_keeps_old_id(self):
        preview = self.pick_multiple(self.multi_offer(), {'合成甲店'})
        original = self.collection.shop_directory
        with patch.object(self.collection, 'shop_directory', side_effect=lambda: {**original(), 'shop_categories': []}):
            result = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertEqual(result['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_unselected_membership_change_does_not_expand_or_invalidate_selected_subset(self):
        preview = self.pick_multiple(self.multi_offer(), {'合成甲店'})
        self.collection.targets[1]['shop_category'] = 'unclassified'
        accepted = self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.settled(accepted['request_id'])
        self.assertEqual(self.collection.starts, [{'shop_id': A, 'kind': 'shop'}])

    def test_selected_deletion_identity_change_and_expiry_block_multi_confirm(self):
        for change in ({'is_deleted': True}, {'identity_conflict': True},
                       {'identity_kind': 'mall_id', 'stable_identifier': 'changed'}):
            original = deepcopy(self.collection.targets[0])
            preview = self.pick_multiple(self.multi_offer(), {'合成甲店'})
            self.collection.targets[0].update(change)
            self.assertEqual(self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]['status'], 'clarify')
            self.collection.targets[0] = original
        offer = self.multi_offer()
        self.ops.dialogue.sessions[offer['dialogue_token']]['created'] -= 901
        self.assertEqual(self.pick_multiple(offer, {'合成甲店'})['status'], 'clarify')
        preview = self.pick_multiple(self.multi_offer(), {'合成甲店'})
        self.ops.dialogue.sessions[preview['confirmation_token']]['created'] -= 901
        self.assertEqual(self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_cancel_multi_choice_and_preview_prevents_reuse_or_confirmation(self):
        offer = self.multi_offer()
        self.ops.start({'operation_context': offer['dialogue_token'], 'message': '取消'})
        self.assertEqual(self.pick_multiple(offer, {'合成甲店'})['status'], 'clarify')
        offer = self.multi_offer()
        preview = self.pick_multiple(offer, {'合成甲店', '合成乙店'})
        self.ops.start({'operation_context': offer['dialogue_token'], 'message': '取消'})
        self.assertEqual(self.ops.start({'operation_confirmation': preview['confirmation_token']})[1]['status'], 'clarify')
        self.assertEqual(self.pick_multiple(offer, {'合成甲店', '合成乙店'})['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_scope_filters_offered_shops_and_ignores_notes_for_unoffered_shop(self):
        self.collection.targets[1]['shop_category'] = 'unclassified'
        offer = self.multi_offer(notes={B: '不能出现的其他店摘要'})
        self.assertEqual([row['label'] for row in offer['choices']], ['合成甲店'])
        self.assertNotIn('不能出现', str(offer))
        self.assertEqual(self.collection.starts, [])
