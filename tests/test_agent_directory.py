"""Lightweight directory reads: no large snapshot, model, collection or writes."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from pdd_monitor.agent_directory import directory_intent, directory_brief
from pdd_monitor.agent_query import AgentQuery
from tests.test_agent_insights import fixture as query_fixture


NOW = '2026-10-11T12:00:00+08:00'


def fixture():
    categories = [dict(id='anime', label='二次元'), dict(id='pet', label='宠物分类'), dict(id='none', label='未分类')]
    a = dict(target_id='target_a', shop_id='a', shop_category='anime', display_name='动漫店A', observed_shop_name='动漫店A',
             run_count=2, has_complete_run=True, reference_run_id='a-10', reference_observed_to='2026-10-10T01:00:00Z', reference_row_count=30,
             latest_run_id='a-10', latest_observed_to='2026-10-10T01:00:00Z', latest_is_complete=True, latest_row_count=30)
    b = dict(a, target_id='target_b', shop_id='b', display_name='动漫店B', observed_shop_name='动漫店B',
             reference_run_id='b-11', reference_observed_to='2026-10-10T16:30:00Z', reference_row_count=20,
             latest_run_id='b-11', latest_observed_to='2026-10-10T16:30:00Z', latest_row_count=20)
    c = dict(target_id='target_c', shop_id='c', shop_category='pet', display_name='宠物店C', run_count=0, has_complete_run=False)
    directory = dict(status='ok', management_revision=8, shop_categories=categories,
                     targets=[a, dict(a, target_id='target_a_alias'), b, c])
    shops = {sid: dict(shop_id=sid, shop_name=name, has_history=history, categories={category})
             for sid, name, history, category in (('a', '动漫店A', True, 'anime'), ('b', '动漫店B', True, 'anime'), ('c', '宠物店C', False, 'pet'))}
    return directory, shops


class AgentDirectoryIntentTests(unittest.TestCase):
    def test_user_complaint_and_high_confidence_variants(self):
        directory, _ = fixture()
        phrases = (
            '帮我把二次元店铺都列一下然后我看下哪些需要采集数据',
            '二次元有哪些店', '先看看二次元店铺',
            '把二次元店铺列出来，我再决定采哪家', '有哪些二次元店铺',
            '请列出二次元分类的店铺', '看看二次元店铺哪些需要更新',
        )
        for text in phrases:
            with self.subTest(text=text):
                intent = directory_intent(text, directory)
                self.assertIsNotNone(intent)
                self.assertEqual(intent['category_selector'], '二次元')
        screenshot = directory_intent(phrases[0], directory)
        self.assertFalse(screenshot['needs_collection_only'])

    def test_all_shop_queries_have_no_implicit_current_shop(self):
        directory, _ = fixture()
        for text in ('列出全部店铺', '有哪些店铺', '我有哪些店', '店铺名单', '先看看所有店铺', '哪些店需要采集'):
            with self.subTest(text=text):
                intent = directory_intent(text, directory)
                self.assertIsNotNone(intent)
                self.assertEqual(intent['category_selector'], '')
        self.assertTrue(directory_intent('哪些店需要采集', directory)['needs_collection_only'])

    def test_collection_negation_and_product_analysis_are_not_intercepted(self):
        directory, _ = fixture()
        for text in ('采集二次元店铺', '帮我采集二次元店铺', '二次元店铺的商品有哪些增长',
                     '二次元店铺有哪些商品值得推荐', '看看二次元店铺销量最高的商品',
                     '不需要列店', '不要列出二次元店铺', '别帮我看店铺名单',
                     '更新二次元所有店铺', '查看二次元店铺采集进度', '帮我看看合成乙店现在的执行情况',
                     '帮我看看店铺数据', '查看二次元店铺最近情况', None, ''):
            with self.subTest(text=text):
                self.assertIsNone(directory_intent(text, directory))

    def test_unknown_category_survives_for_clarification(self):
        directory, _ = fixture()
        for text, selector in (('帮我把数码店铺列出来', '数码'), ('先看看运动装备分类的店铺', '运动装备分类'),
                               ('数码有哪些店', '数码'), ('宠物用品有哪些店', '宠物用品')):
            with self.subTest(text=text):
                self.assertEqual(directory_intent(text, directory)['category_selector'], selector)

    def test_pet_alias_and_multiple_categories_not_silently_collapsed(self):
        directory, _ = fixture()
        self.assertEqual(directory_intent('先看看宠物店铺', directory)['category_selector'], '宠物')
        intent = directory_intent('列出二次元和宠物店铺', directory)
        self.assertEqual(intent['category_selector'], '二次元、宠物')

    def test_real_category_choice_messages_restore_exact_labels(self):
        directory, shops = fixture()
        for text, label, category_id in (
            ('列出「二次元」分类中的店铺', '二次元', 'anime'),
            ('列出「宠物分类」分类中的店铺', '宠物分类', 'pet'),
        ):
            with self.subTest(text=text):
                intent = directory_intent(text, directory)
                self.assertEqual(intent['category_selector'], label)
                result = directory_brief(directory, shops, now=NOW, **intent)
                self.assertEqual(result['category']['id'], category_id)


class AgentDirectoryBriefTests(unittest.TestCase):
    def test_exact_category_deduplicates_aliases_and_uses_beijing_dates(self):
        directory, shops = fixture()
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        self.assertEqual([row['shop_id'] for row in result['rows']], ['a', 'b'])
        self.assertEqual(result['counts'], {'total': 2, 'today_complete': 1, 'needs_collection': 1})
        a, b = result['rows']
        self.assertEqual(a['last_complete_count'], 30)
        self.assertEqual(a['source_target_ids'], ['target_a', 'target_a_alias'])
        self.assertEqual(a['state'], 'stale')
        self.assertEqual(a['note'], '10月10日 · 30项 · 今天待更新')
        self.assertEqual(b['last_complete_date'], '2026-10-11')
        self.assertTrue(b['today_complete'])
        self.assertFalse(b['needs_collection'])
        self.assertEqual(result['management_revision'], 8)

    def test_unique_category_suffix_alias_and_exact_precedence(self):
        directory, shops = fixture()
        result = directory_brief(directory, shops, category_selector='宠物', now=NOW)
        self.assertEqual(result['category']['id'], 'pet')
        self.assertEqual([row['shop_id'] for row in result['rows']], ['c'])
        self.assertEqual(result['rows'][0]['state'], 'never_collected')
        directory['shop_categories'].append(dict(id='exact', label='宠物'))
        result = directory_brief(directory, shops, category_selector='宠物', now=NOW)
        self.assertEqual(result['category']['id'], 'exact')
        self.assertEqual(result['rows'], [])

    def test_unknown_or_duplicate_labels_never_fall_back_to_all(self):
        directory, shops = fixture()
        for selector in ('数码', '二次元、宠物', '不存在'):
            result = directory_brief(directory, shops, category_selector=selector, now=NOW)
            self.assertEqual(result['status'], 'choose_category')
            self.assertEqual(result['rows'], [])
        directory['shop_categories'].append(dict(id='duplicate', label='二次元'))
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        self.assertEqual(result['status'], 'choose_category')
        self.assertIn('多个分类', result['message'])

    def test_live_categories_override_stale_shop_set(self):
        directory, shops = fixture()
        for target in directory['targets']:
            if target['shop_id'] == 'a':
                target['shop_category'] = 'pet'
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        self.assertEqual([row['shop_id'] for row in result['rows']], ['b'])
        result = directory_brief(directory, shops, category_selector='宠物', now=NOW)
        self.assertEqual({row['shop_id'] for row in result['rows']}, {'a', 'c'})

    def test_deleted_conflict_and_unverified_targets_are_excluded(self):
        directory, shops = fixture()
        directory['targets'][0]['is_deleted'] = True
        directory['targets'][1]['is_deleted'] = True
        directory['targets'][2]['identity_conflict'] = True
        directory['targets'].append(dict(directory['targets'][3], shop_id='not-in-verified-catalog', target_id='unverified'))
        result = directory_brief(directory, shops, now=NOW)
        self.assertEqual([row['shop_id'] for row in result['rows']], ['c'])

    def test_partial_latest_keeps_last_complete_separate(self):
        directory, shops = fixture()
        for row in directory['targets']:
            if row['shop_id'] == 'a':
                row.update(latest_run_id='a-partial', latest_observed_to='2026-10-11T02:00:00Z', latest_is_complete=False, latest_row_count=4)
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        row = result['rows'][0]
        self.assertEqual(row['state'], 'partial')
        self.assertEqual(row['last_complete_count'], 30)
        self.assertEqual(row['last_complete_date'], '2026-10-10')
        self.assertFalse(row['today_complete'])
        self.assertTrue(row['needs_collection'])

    def test_category_conflict_preserves_labels_without_recommending_collection(self):
        directory, shops = fixture()
        directory['targets'][1]['shop_category'] = 'pet'
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        row = next(row for row in result['rows'] if row['shop_id'] == 'a')
        self.assertEqual(row['state'], 'needs_review')
        self.assertEqual(len(row['categories']), 2)
        self.assertFalse(row['needs_collection'])

    def test_conflicting_alias_summaries_are_not_arbitrarily_chosen(self):
        directory, shops = fixture()
        directory['targets'][1]['reference_row_count'] = 777
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW)
        row = next(row for row in result['rows'] if row['shop_id'] == 'a')
        self.assertEqual(row['state'], 'needs_review')
        self.assertIsNone(row['last_complete_count'])
        self.assertFalse(row['needs_collection'])

    def test_needs_filter_retains_scope_totals_and_originals(self):
        directory, shops = fixture()
        original = deepcopy((directory, shops))
        result = directory_brief(directory, shops, category_selector='二次元', needs_collection_only=True, now=NOW)
        self.assertEqual([row['shop_id'] for row in result['rows']], ['a'])
        self.assertEqual(result['counts']['total'], 2)
        self.assertEqual((directory, shops), original)

    def test_dates_and_counts_unknown_do_not_borrow_other_store_facts(self):
        directory, shops = fixture()
        directory['targets'][3].update(run_count=1, has_complete_run=True, reference_run_id='c-unknown',
                                      reference_observed_to='no-time', reference_row_count=True)
        shops['c']['has_history'] = True
        result = directory_brief(directory, shops, category_selector='宠物', now=NOW)
        row = result['rows'][0]
        self.assertEqual(row['state'], 'unknown')
        self.assertIsNone(row['last_complete_count'])
        self.assertIsNone(row['last_complete_date'])
        self.assertFalse(row['today_complete'])
        self.assertFalse(row['needs_collection'])

    def test_optional_already_loaded_query_only_supplements_missing_metadata(self):
        directory, shops = fixture()
        directory['targets'] = [dict(target_id='target_a', shop_id='a', shop_category='anime')]
        query = AgentQuery(query_fixture())
        result = directory_brief(directory, shops, category_selector='二次元', now=NOW, query=query)
        self.assertEqual(result['rows'][0]['last_complete_count'], 3)
        self.assertTrue(result['rows'][0]['today_complete'])
        self.assertNotIn('b-11', result['rows'][0]['source_run_ids'])

    def test_directory_path_is_pure_and_does_not_load_snapshot(self):
        directory, shops = fixture()
        with patch('builtins.open', side_effect=AssertionError('file access')), \
                patch('socket.create_connection', side_effect=AssertionError('network')), \
                patch('sqlite3.connect', side_effect=AssertionError('database')), \
                patch.object(AgentQuery, 'from_path', side_effect=AssertionError('large snapshot')):
            intent = directory_intent('帮我把二次元店铺都列一下然后我看下哪些需要采集数据', directory)
            result = directory_brief(directory, shops, now=NOW, **intent)
        self.assertFalse(result['website_collection_performed'])
        self.assertFalse(result['business_data_written'])
        self.assertNotIn('source_url', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
