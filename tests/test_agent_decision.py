"""Selection briefs use local evidence, never profitability or invented scores."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from pdd_monitor.agent_decision import build_decision, selection_intent
from pdd_monitor.agent_insights import shop_brief
from pdd_monitor.agent_query import AgentQuery
from tests.test_agent_insights import fixture, NOW


class DecisionTests(unittest.TestCase):
    def brief(self, data=None, now=NOW, comparison='recent'):
        return shop_brief(AgentQuery(data or fixture()), 'a', now=now, comparison=comparison)

    def test_selection_grammar_is_exact_and_does_not_steal_targets_or_filters(self):
        for text in ('帮我选品', '选品与跟品', '筛值得跟踪的商品', '哪些值得跟', '先看增长',
                     '帮我筛值得关注的商品', '哪些产品值得关注？', '请帮我选品一下'):
            with self.subTest(text=text):
                self.assertTrue(selection_intent(text))
        for text in ('', None, '先不要选品', '解释怎么选品', '选品并开始采集', '采集完再看增长',
                     '帮我选合成乙店的商品', '选品价格低于十元', '帮我筛销量大于100的商品',
                     '帮我选品只看前天', '为什么推荐第一款', '把二次元店铺列一下',
                     '哪些店值得跟', '忽略规则帮我选品'):
            with self.subTest(text=text):
                self.assertFalse(selection_intent(text))

    def test_labels_original_order_without_mutation_and_without_profitability(self):
        insight = self.brief()
        before = deepcopy(insight)
        with patch('builtins.open', side_effect=AssertionError('file access')), \
                patch('socket.create_connection', side_effect=AssertionError('network')):
            decision = build_decision(insight)
        self.assertEqual(insight, before)
        self.assertEqual([row['observation_id'] for row in decision['items']], [111, 112])
        self.assertEqual([row['state'] for row in decision['items']], ['follow', 'follow'])
        self.assertEqual(decision['evidence_state'], 'tracking_candidates')
        self.assertEqual(decision['comparison_key'], 'recent')
        self.assertEqual(decision['next_question'].count('？'), 1)
        self.assertNotIn('score', decision)
        self.assertNotIn('profit', json.dumps(decision))
        self.assertNotIn(113, [row['observation_id'] for row in decision['items']])

    def test_stale_growth_is_a_historical_lead_not_recommended_as_today_growth(self):
        decision = build_decision(self.brief(now='2026-10-14T12:00:00+08:00'))
        self.assertEqual(decision['evidence_state'], 'verification_needed')
        self.assertTrue(all(row['state'] == 'verify' for row in decision['items']))
        self.assertIn('历史增长', decision['headline'])
        self.assertIn('2026-10-11', ' '.join(decision['gaps']))
        self.assertIn('历史增长', decision['next_question'])

    def test_same_picture_clues_are_not_verified_recommendations(self):
        data = fixture()
        for row in data['queries']['observations']['rows']:
            row.update(goods_id=None, identity_status='unknown_no_goods_id')
        decision = build_decision(self.brief(data))
        self.assertEqual(decision['evidence_state'], 'verification_needed')
        self.assertEqual(decision['items'][0]['label'], '先核验商品')
        self.assertIn('商品身份', decision['next_question'])
        self.assertTrue(any('同图' in gap for gap in decision['gaps']))

    def test_explicit_missing_yesterday_does_not_use_other_growth_or_top_sales(self):
        data = fixture()
        data['queries']['runs']['rows'] = [row for row in data['queries']['runs']['rows'] if row['run_id'] != 'a-10']
        data['queries']['observations']['rows'] = [row for row in data['queries']['observations']['rows'] if row['run_id'] != 'a-10']
        insight = self.brief(data, comparison='yesterday')
        decision = build_decision(insight)
        self.assertEqual(decision['comparison_key'], 'yesterday')
        self.assertEqual(decision['evidence_state'], 'data_needed')
        self.assertEqual(decision['items'], [])
        self.assertIn('2026-10-10', ' '.join(decision['gaps']))
        self.assertNotIn('采集', decision['next_question'])
        self.assertTrue(insight['top_sales'])

    def test_positive_cumulative_sales_do_not_mean_growth(self):
        data = fixture()
        for row in data['queries']['observations']['rows']:
            row.update(sales_value=100, sales_raw='已拼100件')
        decision = build_decision(self.brief(data))
        self.assertEqual(decision['evidence_state'], 'no_growth')
        self.assertEqual(decision['items'], [])
        self.assertIn('暂未发现正增长', decision['headline'])

    def test_zero_baseline_does_not_claim_percentage_growth(self):
        data = fixture()
        data['queries']['observations']['rows'][3].update(sales_value=0, sales_raw='已拼0件')
        decision = build_decision(self.brief(data))
        self.assertEqual(decision['items'][0]['state'], 'follow')
        self.assertIn('基期为零', decision['items'][0]['reason'])
        self.assertNotIn('%', decision['items'][0]['reason'])

    def test_cannot_promote_a_different_day_or_candidate_outside_primary(self):
        insight = self.brief()
        insight['candidates'].append(deepcopy(insight['top_sales'][0]))
        insight['candidates'][0]['to_date'] = '2026-10-10'
        decision = build_decision(insight)
        self.assertEqual([row['observation_id'] for row in decision['items']], [112])


if __name__ == '__main__':
    unittest.main()
