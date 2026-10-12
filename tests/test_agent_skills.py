"""Workflow discovery/loading and actual provider transport without a network."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_deepseek import DeepSeekPlanner
from pdd_monitor.agent_skills import load_skill, skill_catalog, skills_for_observations
from tests.test_agent_deepseek import Response, completion, FAKE_KEY


FINISH = {'action': 'finish', 'tool': '', 'arguments': {}, 'next_question': ''}


class AgentSkillsTests(unittest.TestCase):
    def test_discovery_lists_only_declared_metadata(self):
        catalog = skill_catalog()
        self.assertEqual(4, len(catalog))
        self.assertEqual({'directory', 'query'}, {row['action'] for row in catalog})
        self.assertTrue(all(set(row) == {'id', 'label', 'action', 'description'} for row in catalog))
        self.assertTrue(all(len(load_skill(row['id'])['sha256']) == 64 for row in catalog))

    def test_only_allowlisted_bundle_paths_can_load(self):
        for name in ('../state', 'external-plugin', 'selection-follow/SKILL.md', None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                load_skill(name)

    def test_missing_or_mismatched_skill_fails_clearly(self):
        with tempfile.TemporaryDirectory() as temporary, patch('pdd_monitor.agent_skills.ROOT', Path(temporary)):
            with self.assertRaises(ValueError):
                load_skill('selection-follow')
            folder = Path(temporary) / 'selection-follow'
            folder.mkdir()
            (folder / 'SKILL.md').write_text('---\nname: other\ndescription: bad\n---\nWrong body', encoding='utf-8')
            with self.assertRaises(ValueError):
                load_skill('selection-follow')

    def test_only_relevant_workflows_loaded_from_validated_signals(self):
        fresh = [{'tool': 'shop_brief', 'status': 'completed', 'signals': ['fresh_data', 'growth_available']}]
        self.assertEqual(['selection-follow'], [row['id'] for row in skills_for_observations(fresh)])
        stale = [{'tool': 'compare_growth', 'status': 'completed', 'signals': ['missing_days']}]
        self.assertEqual(['growth-review', 'data-quality'], [row['id'] for row in skills_for_observations(stale)])
        uncertain = [{'tool': 'shop_brief', 'status': 'completed', 'signals': ['provisional_identity']}]
        self.assertEqual(['selection-follow', 'data-quality'], [row['id'] for row in skills_for_observations(uncertain)])

    def planner(self, response):
        opener = Mock()
        opener.open.return_value = Response(completion(response))
        return DeepSeekPlanner(lambda: FAKE_KEY, opener=opener), opener

    def test_provider_consumes_selected_skill_and_keeps_only_fixed_signals(self):
        planner, opener = self.planner(FINISH)
        signals = [{'tool': 'shop_brief', 'status': 'completed', 'signals': ['growth_available', 'stale_data']}]
        result = planner.plan_agent_step('筛选值得跟踪的商品', signals,
                                        [{'role': 'assistant', 'text': 'PRIVATE_PRODUCT_RESULTS'}])
        self.assertEqual('finish', result['action'])
        request = json.loads(opener.open.call_args.args[0].data)
        system = request['messages'][0]['content']
        self.assertIn(load_skill('selection-follow')['instructions'], system)
        self.assertIn(load_skill('data-quality')['instructions'], system)
        self.assertNotIn(load_skill('shop-directory')['instructions'], system)
        self.assertNotIn('PRIVATE_PRODUCT_RESULTS', json.dumps(request))
        self.assertNotIn(FAKE_KEY, json.dumps(request))

    def test_business_catalog_is_available_to_actual_planner(self):
        plan = dict(action='directory', selector='', category='二次元', answer='', tool='', follow_up='', query_focus='')
        planner, opener = self.planner(plan)
        result = planner.plan_business('二次元有哪些店铺')
        self.assertEqual('directory', result['action'])
        request = json.loads(opener.open.call_args.args[0].data)
        self.assertIn(json.dumps(skill_catalog(), ensure_ascii=False), request['messages'][0]['content'])
        self.assertIn(load_skill('shop-directory')['instructions'], request['messages'][0]['content'])
        self.assertNotIn(load_skill('growth-review')['instructions'], request['messages'][0]['content'])

    def test_raw_business_fact_in_observations_rejected_before_network(self):
        planner, opener = self.planner(FINISH)
        with self.assertRaises(ValueError):
            planner.plan_agent_step('选品', [{'tool': 'shop_brief', 'status': 'completed', 'signals': [], 'sales': 123}])
        opener.open.assert_not_called()


if __name__ == '__main__':
    unittest.main()
