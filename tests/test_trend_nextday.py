"""Next-date validation uses synthetic originals and temporary state only."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor.trend_nextday import (ALGORITHM_VERSION, build_nextday_queries,
    ledger_path, read_ledger, record_nextday_forecasts, update_ledger)
from tests.test_daily_warehouse import card, run


def stamp(day, hour=2):
    return datetime(2026, 10, day, hour, tzinfo=timezone.utc)


def fixtures(values=(10, 12, 16), *, shop='A', goods='123', hours=None):
    runs = [run(f'{shop}{index}', index, (hours or [1] * len(values))[index - 1], shop=shop)
            for index in range(1, len(values) + 1)]
    for source in runs:
        source['imported_at'] = source['observed_to']
    rows = [card(index + (100 if shop == 'B' else 0), source, value, goods=goods,
                 image_url='https://example.invalid/SYNTHETIC.png',
                 image_content_status='verified_local', asset_sha256='a' * 64)
            for index, (source, value) in enumerate(zip(runs, values), 1)]
    return {'runs': {'rows': runs}, 'observations': {'rows': rows, 'source': {'files': [], 'caveats': []}}}


def fresh():
    return {'version': 1, 'revision': 0, 'forecasts': []}


def freeze(q):
    return update_ledger(fresh(), q, now=stamp(2))


def projected(q, ledger=None, now=None):
    return build_nextday_queries(q, 'SYNTHETIC_NO_IO', ledger=ledger or fresh(), now=now or stamp(3))


class NextdayTests(unittest.TestCase):
    def test_two_dates_freeze_one_interval_and_verify_third_date_old_number(self):
        q = fixtures()
        before = deepcopy(q)
        ledger = freeze(q)
        seed = ledger['forecasts'][0]['predictions'][0]
        self.assertEqual(seed['predicted_rate24'], 2)
        self.assertEqual(seed['algorithm_version'], ALGORITHM_VERSION)
        self.assertEqual(seed['evidence_observation_ids'], [1, 2])
        self.assertEqual(seed['frozen_at'], stamp(2).isoformat())
        evaluated = update_ledger(ledger, q, now=stamp(3))
        actual = evaluated['forecasts'][0]['evaluations'][seed['prediction_id']]
        self.assertEqual((actual['actual_rate24'], actual['error_rate24'], actual['absolute_error_rate24']), (4, 2, 2))
        self.assertEqual(q, before)
        self.assertEqual(evaluated['forecasts'][0]['predictions'][0], seed)

    def test_repeated_same_day_freeze_is_idempotent_and_keeps_first_pool(self):
        q = fixtures((10, 12))
        original = freeze(q)
        later = run('A2b', 2, 3)
        later['imported_at'] = later['observed_to']
        q['runs']['rows'].append(later)
        q['observations']['rows'].append(card(20, later, 99, image_url='same',
            image_content_status='verified_local', asset_sha256='a' * 64))
        result = update_ledger(original, q, now=stamp(2, 4))
        self.assertEqual(result, original)
        self.assertEqual(result['forecasts'][0]['origin_source']['run_id'], 'A2')

    def test_zero_increment_is_known_zero_not_missing(self):
        ledger = freeze(fixtures((10, 10, 10)))
        result = projected(fixtures((10, 10, 10)), ledger)['trend_nextday_validation']['rows'][0]
        self.assertEqual(result['evaluation_state'], 'evaluated')
        self.assertEqual((result['predicted_rate24'], result['actual_rate24'], result['absolute_error_rate24']), (0, 0, 0))

    def test_positive_prediction_actual_zero_remains_evaluated(self):
        q = fixtures((10, 12, 12))
        result = projected(q, freeze(q))['trend_nextday_validation']['rows'][0]
        self.assertEqual((result['evaluation_state'], result['actual_rate24'], result['error_rate24']), ('evaluated', 0, -2))

    def test_zero_unknown_and_wantpin_do_not_become_seed_sales(self):
        q = fixtures((0, 0))
        q['observations']['rows'][-1].update(want_pin_value=500, want_pin_raw='500人想拼')
        self.assertFalse(freeze(q)['forecasts'])
        q['observations']['rows'][-1].update(sales_value=None, sales_raw=None)
        row = projected(q, now=stamp(2))['trend_nextday_predictions']['rows'][0]
        self.assertEqual(row['prediction_state'], 'excluded')
        self.assertIsNone(row['predicted_rate24'])

    def test_missing_original_target_keeps_frozen_denominator_and_unknown(self):
        q = fixtures()
        ledger = freeze(q)
        q['observations']['rows'] = q['observations']['rows'][:2]
        result = projected(q, ledger)
        old = [row for row in result['trend_nextday_validation']['rows'] if row['origin_date'] == '2026-10-02'][0]
        self.assertEqual(old['evaluation_state'], 'unknown')
        summary = next(row for row in result['trend_nextday_summary']['rows']
            if row['mode'] == 'prospective' and row['evidence_channel'] == 'confirmed')
        self.assertEqual((summary['unknown_count'], summary['evaluated_count'], summary['coverage']), (1, 0, 0))

    def test_new_card_with_no_baseline_stays_pending_history_not_seed(self):
        q = fixtures((10, 12))
        q['observations']['rows'][-1].update(goods_id='999', title='NEW', image_url='new')
        self.assertFalse(freeze(q)['forecasts'])
        self.assertEqual(projected(q, now=stamp(2))['trend_nextday_predictions']['rows'][0]['reason'], 'identity_unverified')

    def test_three_dates_without_advance_record_are_replay_only(self):
        q = fixtures()
        self.assertFalse(update_ledger(fresh(), q, now=stamp(4))['forecasts'])
        result = projected(q)
        replay = result['trend_nextday_validation']['rows'][0]
        self.assertEqual(replay['mode'], 'historical_replay')
        self.assertIsNone(replay['frozen_at'])
        self.assertEqual(replay['predicted_rate24'], 2)
        self.assertEqual(replay['actual_rate24'], 4)
        self.assertEqual(replay['image_availability_at_origin'], 'not_proven_current_saved_image_only')
        real = next(row for row in result['trend_nextday_summary']['rows']
            if row['mode'] == 'prospective' and row['evidence_channel'] == 'confirmed')
        self.assertEqual(real['evaluated_count'], 0)
        self.assertIsNone(real['mean_absolute_error_rate24'])

    def test_replay_does_not_borrow_future_import_for_origin(self):
        q = fixtures()
        q['runs']['rows'][1]['imported_at'] = stamp(3).isoformat()
        self.assertFalse([row for row in projected(q)['trend_nextday_validation']['rows'] if row['mode'] == 'historical_replay'])

    def test_future_import_and_future_observation_cannot_freeze(self):
        for field in ('imported_at', 'observed_to'):
            q = fixtures((10, 12))
            q['runs']['rows'][1][field] = stamp(2, 3).isoformat()
            self.assertFalse(freeze(q)['forecasts'])
        q = fixtures((10, 12))
        q['runs']['rows'][0]['imported_at'] = None
        self.assertFalse(freeze(q)['forecasts'])

    def test_same_store_date_never_cross_pairs_other_store(self):
        q = fixtures()
        other = fixtures((100, 110, 150), shop='B')
        q['runs']['rows'].extend(other['runs']['rows'])
        q['observations']['rows'].extend(other['observations']['rows'])
        ledger = freeze(q)
        self.assertEqual(len(ledger['forecasts']), 2)
        results = projected(q, ledger)['trend_nextday_validation']['rows']
        self.assertEqual({row['shop_id']: row['error_rate24'] for row in results}, {'A': 2, 'B': 30})

    def test_cross_store_cannot_fill_missing_actual(self):
        q = fixtures((10, 12))
        ledger = freeze(q)
        other = fixtures((100, 110, 150), shop='B')
        q['runs']['rows'].extend(other['runs']['rows'])
        q['observations']['rows'].extend(other['observations']['rows'])
        results = projected(q, ledger, now=stamp(4))['trend_nextday_validation']['rows']
        actual = next(row for row in results if row['shop_id'] == 'A')
        self.assertEqual(actual['evaluation_state'], 'unknown')
        self.assertIsNone(actual['actual_rate24'])

    def test_provisional_is_separate_and_ambiguity_checks_full_zero_pool(self):
        q = fixtures(goods=None)
        ledger = freeze(q)
        row = projected(q, ledger)['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evidence_channel'], 'provisional')
        self.assertFalse(row['identity_confirmed'])
        duplicate = deepcopy(q['observations']['rows'][1])
        duplicate.update(observation_id=22, sales_value=0, sales_raw='已拼0件')
        q['observations']['rows'].append(duplicate)
        self.assertFalse(freeze(q)['forecasts'])

    def test_alias_sales_are_comparable_but_other_label_is_not(self):
        q = fixtures()
        q['observations']['rows'][1].update(sales_label='已抢', sales_raw='已抢12件')
        self.assertEqual(projected(q, freeze(q))['trend_nextday_validation']['rows'][0]['evaluation_state'], 'evaluated')
        q['observations']['rows'][1]['sales_label'] = '总售'
        self.assertFalse(freeze(q)['forecasts'])

    def test_actual_variable_interval_uses_24h_error_and_interval_prediction(self):
        q = fixtures((10, 12, 16), hours=[1, 1, 7])
        row = projected(q, freeze(q), now=stamp(3, 8))['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['actual_interval_hours'], 30)
        self.assertAlmostEqual(row['actual_rate24'], 3.2)
        self.assertAlmostEqual(row['error_rate24'], 1.2)
        self.assertEqual(row['expected_actual_interval_delta'], 2.5)

    def test_partial_missing_day_bad_time_negative_and_image_cut_chains(self):
        for kind in ('partial', 'gap', 'precision', 'negative', 'image'):
            q = fixtures()
            if kind == 'partial': q['runs']['rows'][0]['status'] = 'partial'
            elif kind == 'gap':
                q['runs']['rows'] = q['runs']['rows'][1:]
                q['observations']['rows'] = q['observations']['rows'][1:]
            elif kind == 'precision': q['observations']['rows'][0]['observed_at_precision'] = 'legacy_unspecified'
            elif kind == 'negative': q['observations']['rows'][1].update(sales_value=5, sales_raw='已拼5件')
            elif kind == 'image': q['observations']['rows'][0]['asset_sha256'] = None
            self.assertFalse(freeze(q)['forecasts'], kind)

    def test_first_actual_snapshot_is_frozen_not_later_survivor(self):
        q = fixtures()
        ledger = freeze(q)
        later = run('A3b', 3, 3)
        later['imported_at'] = later['observed_to']
        q['runs']['rows'].append(later)
        q['observations']['rows'].append(card(33, later, 100,
            image_url='same', image_content_status='verified_local', asset_sha256='a' * 64))
        row = projected(q, ledger, now=stamp(3, 4))['trend_nextday_validation']['rows'][0]
        self.assertEqual((row['actual_run_id'], row['actual_rate24']), ('A3', 4))
        evaluated = update_ledger(ledger, q, now=stamp(3, 4))
        self.assertEqual(update_ledger(evaluated, q, now=stamp(4))['forecasts'][0]['evaluations'], evaluated['forecasts'][0]['evaluations'])

    def test_unknown_actual_does_not_cherry_pick_later_same_day_match(self):
        q = fixtures()
        ledger = freeze(q)
        q['observations']['rows'][2].update(goods_id='999', title='OTHER', image_url='other')
        later = run('A3b', 3, 3)
        later['imported_at'] = later['observed_to']
        q['runs']['rows'].append(later)
        q['observations']['rows'].append(card(33, later, 100,
            image_url='same', image_content_status='verified_local', asset_sha256='a' * 64))
        row = projected(q, ledger, now=stamp(3, 4))['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evaluation_state'], 'unknown')

    def test_asof_projection_does_not_read_future_frozen_cohort_or_actual(self):
        q = fixtures()
        ledger = update_ledger(freeze(q), q, now=stamp(3))
        result = projected(q, ledger, now=stamp(2))
        self.assertEqual(len(result['trend_nextday_validation']['rows']), 1)
        self.assertEqual(result['trend_nextday_validation']['rows'][0]['evaluation_state'], 'waiting')
        self.assertIsNone(result['trend_nextday_validation']['rows'][0]['actual_rate24'])

    def test_changes_to_frozen_numbers_cards_snapshot_or_outcomes_fail_closed(self):
        q = fixtures()
        ledger = freeze(q)
        changed = deepcopy(ledger)
        changed['forecasts'][0]['predictions'][0]['predicted_rate24'] = 99
        with self.assertRaises(ValueError): projected(q, changed)
        changed_q = deepcopy(q)
        changed_q['observations']['rows'][1]['sales_value'] = 99
        with self.assertRaises(ValueError): projected(changed_q, ledger)
        changed_q = deepcopy(q)
        changed_q['runs']['rows'][1]['snapshot_sha256'] = 'changed'
        with self.assertRaises(ValueError): projected(changed_q, ledger)
        evaluated = update_ledger(ledger, q, now=stamp(3))
        outcome = next(iter(evaluated['forecasts'][0]['evaluations'].values()))
        outcome['actual_rate24'] = 999
        with self.assertRaises(ValueError): projected(q, evaluated)

    def test_frozen_protocol_interval_limits_do_not_follow_signal_global_rules(self):
        q = fixtures()
        ledger = freeze(q)
        with patch.dict('pdd_monitor.trend_signals.RULES', minimum_interval_hours=25):
            row = projected(q, ledger)['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evaluation_state'], 'evaluated')

    def test_unused_unknown_card_can_have_invalid_time_without_corrupting_frozen_pool(self):
        q = fixtures()
        extra = card(22, q['runs']['rows'][1], 0, goods='999',
            observed_at='2026-10-09T01:10:00Z', image_url='different',
            image_content_status='not_saved', asset_sha256=None)
        q['observations']['rows'].append(extra)
        ledger = freeze(q)
        data = projected(q, ledger)
        origin_rows = [row for row in data['trend_nextday_predictions']['rows'] if row['origin_date'] == '2026-10-02']
        self.assertEqual(len(origin_rows), 2)
        self.assertEqual({row['prediction_state'] for row in origin_rows}, {'frozen', 'excluded'})
        self.assertEqual(ledger['forecasts'][0]['total_origin_card_count'], 2)
        self.assertEqual(ledger['forecasts'][0]['eligible_prediction_count'], 1)

    def test_later_image_supplement_preserves_frozen_excluded_card_and_original_image_proof(self):
        q = fixtures()
        extra = card(22, q['runs']['rows'][1], 5, goods='999', image_url='different',
            image_content_status='not_saved', asset_sha256=None)
        q['observations']['rows'].append(extra)
        ledger = freeze(q)
        extra.update(image_content_status='verified_local', asset_sha256='b' * 64)
        data = projected(q, ledger)
        row = next(row for row in data['trend_nextday_predictions']['rows'] if row['origin_observation_id'] == 22)
        self.assertEqual(row['prediction_state'], 'excluded')
        self.assertIsNone(row['asset_sha256'])
        self.assertEqual(update_ledger(ledger, q, now=stamp(2)), ledger)

    def test_actual_read_before_freeze_cannot_be_retroactively_forecast(self):
        q = fixtures()
        q['observations']['rows'][-1]['observed_at'] = stamp(2, 1).isoformat()
        self.assertFalse(freeze(q)['forecasts'])

    def test_latest_available_complete_origin_is_not_replaced_by_earlier_better_round(self):
        q = fixtures((10, 12))
        later = run('A2b', 2, 3)
        later['imported_at'] = later['observed_to']
        q['runs']['rows'].append(later)
        q['observations']['rows'].append(card(22, later, 99, goods='999', title='NEW',
            image_url='different', image_content_status='verified_local', asset_sha256='a' * 64))
        self.assertFalse(update_ledger(fresh(), q, now=stamp(2, 4))['forecasts'])

    def test_past_asof_readonly_comparison_does_not_claim_validation_was_recorded_then(self):
        q = fixtures()
        ledger = update_ledger(freeze(q), q, now=stamp(4))
        row = projected(q, ledger, now=stamp(3))['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evaluation_state'], 'evaluated')
        self.assertFalse(row['validation_recorded'])
        self.assertEqual(row['evaluation_event'], 'readonly_comparison')

    def test_confirmed_input_downgrade_keeps_pool_and_error_in_same_provisional_channel(self):
        q = fixtures()
        ledger = freeze(q)
        q['observations']['rows'][2].update(goods_id=None, identity_status='unknown')
        data = projected(q, ledger)
        actual = data['trend_nextday_validation']['rows'][0]
        self.assertEqual(actual['prediction_evidence_channel'], 'confirmed')
        self.assertEqual(actual['evidence_channel'], 'provisional')
        summary = next(row for row in data['trend_nextday_summary']['rows']
            if row['mode'] == 'prospective' and row['evidence_channel'] == 'provisional')
        self.assertEqual((summary['frozen_count'], summary['evaluated_count'], summary['coverage']), (1, 1, 1))
        self.assertEqual(summary['reclassified_prediction_count'], 1)

    def test_later_image_time_cannot_leak_into_past_actual_comparison(self):
        q = fixtures()
        for row, source in zip(q['observations']['rows'], q['runs']['rows']):
            row['image_available_at'] = source['imported_at']
        q['observations']['rows'][2]['image_available_at'] = stamp(4).isoformat()
        ledger = update_ledger(freeze(q), q, now=stamp(4))
        result = projected(q, ledger, now=stamp(3))['trend_nextday_validation']['rows'][0]
        self.assertEqual(result['evaluation_state'], 'unknown')
        self.assertIsNone(result['actual_rate24'])
        result = projected(q, ledger, now=stamp(4))['trend_nextday_validation']['rows'][0]
        self.assertEqual(result['evaluation_state'], 'evaluated')

    def test_later_image_time_cannot_leak_into_replay_origin_or_real_freeze(self):
        q = fixtures()
        for row, source in zip(q['observations']['rows'], q['runs']['rows']):
            row['image_available_at'] = source['imported_at']
        q['observations']['rows'][1]['image_available_at'] = stamp(3).isoformat()
        self.assertFalse(freeze(q)['forecasts'])
        self.assertFalse([row for row in projected(q)['trend_nextday_validation']['rows'] if row['mode'] == 'historical_replay'])

    def test_partial_actual_stays_waiting_then_unknown_without_zero_imputation(self):
        q = fixtures()
        ledger = freeze(q)
        q['runs']['rows'][-1]['status'] = 'partial'
        row = projected(q, ledger)['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evaluation_state'], 'waiting')
        self.assertIsNone(row['actual_rate24'])
        row = projected(q, ledger, now=stamp(4))['trend_nextday_validation']['rows'][0]
        self.assertEqual(row['evaluation_state'], 'unknown')
        self.assertIsNone(row['actual_rate24'])

    def test_readonly_queries_do_not_create_state_or_touch_existing_business_bytes(self):
        q = fixtures()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'data').mkdir()
            business = root / 'data/monitor.sqlite3'
            business.write_bytes(b'UNCHANGED SYNTHETIC BUSINESS DATA')
            old = root / 'state/trend_decisions/decisions.json'
            old.parent.mkdir(parents=True)
            old.write_bytes(b'UNCHANGED ORIGINAL SEVEN DAY LEDGER')
            data = build_nextday_queries(q, root, now=stamp(3))
            self.assertEqual(set(data), {'trend_nextday_predictions', 'trend_nextday_validation', 'trend_nextday_summary'})
            self.assertFalse(ledger_path(root).exists())
            self.assertEqual(business.read_bytes(), b'UNCHANGED SYNTHETIC BUSINESS DATA')
            self.assertEqual(old.read_bytes(), b'UNCHANGED ORIGINAL SEVEN DAY LEDGER')

    def test_atomic_persistence_history_corruption_and_busy_lock(self):
        q = fixtures()
        with tempfile.TemporaryDirectory() as root:
            ledger = record_nextday_forecasts(root, q, now=stamp(2))
            path = ledger_path(root)
            before = path.read_bytes()
            self.assertEqual(record_nextday_forecasts(root, q, now=stamp(2)), ledger)
            self.assertEqual(path.read_bytes(), before)
            record_nextday_forecasts(root, q, now=stamp(3))
            self.assertEqual(len(list((path.parent / 'nextday_history').glob('*.json'))), 1)
            lock = path.with_suffix('.lock')
            lock.write_text('active', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'busy'): record_nextday_forecasts(root, q, now=stamp(3))
            self.assertTrue(lock.exists())
            lock.unlink()
            path.write_text('{invalid', encoding='utf-8')
            with self.assertRaises(ValueError): read_ledger(root)
            self.assertEqual(path.read_text(encoding='utf-8'), '{invalid')


if __name__ == '__main__':
    unittest.main()
