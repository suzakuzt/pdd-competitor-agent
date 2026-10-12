"""One-line answer composition regression; no model or real service calls."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / 'tests'))
import pdd_monitor
from pdd_monitor.agent_workspace_market import ground_growth_answer, growth_delivery_summary
import test_market_growth_ranking as fixtures


class AnswerCompositionTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(requested_dimension='growth', growth_ranking={},
            growth_top_groups=[dict(products=[dict(title='真实商品')], zero_baseline_products=[])])

    def test_normal_answer_is_preserved_exactly(self):
        answer = '这款涨幅高但基数小，先核对规格与进货成本。'
        before = deepcopy(self.report)
        self.assertEqual(answer, ground_growth_answer(answer, self.report))
        self.assertEqual(before, self.report)

    def test_empty_answer_uses_computed_summary(self):
        self.assertEqual(growth_delivery_summary(self.report), ground_growth_answer('', self.report))

    def test_wrong_refusal_still_uses_computed_delivery(self):
        answer = '只有1款快速增长，无法生成前10榜单。'
        self.assertEqual(growth_delivery_summary(self.report), ground_growth_answer(answer, self.report))

    def test_without_delivered_cards_normal_gap_explanation_survives(self):
        self.report['growth_top_groups'][0]['products'] = []
        answer = '本次缺少昨日完整记录，暂时不能列出该区间增长商品。'
        self.assertEqual(answer, ground_growth_answer(answer, self.report))

    def test_other_report_dimensions_are_unchanged(self):
        self.report['requested_dimension'] = 'sales'
        self.assertEqual('正常说明。', ground_growth_answer('正常说明。', self.report))


class FullToolStubTests(fixtures.GrowthToolLoopTests):
    def test_real_tool_loop_preserves_normal_model_answer_without_prepended_stats(self):
        self.growth_query()
        answer = '先看涨幅靠前但基数较小的商品，核对规格后再决定试卖。'
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda _: fixtures._clock(fixtures.NOW)):
            result = self.run_turn('全部二次元增速前10，给图和分析。', [
                fixtures.tool('market_report', category='二次元', dimension='growth', growth_top_n=10),
                fixtures.finish(answer)])
        self.assertEqual(answer, result['answer'])
        self.assertEqual('market', result['workspace_result']['kind'])
        self.assertTrue(any(group['products'] for group in result['market_report']['growth_top_groups']))
        self.assert_no_writes()


if __name__ == '__main__':
    unittest.main(verbosity=2)
