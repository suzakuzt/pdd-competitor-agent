"""Market evidence over isolated original-card fixtures, no business writes."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import unittest

from pdd_monitor.agent_market import build_market_evidence, market_projection, parse_display_price
from pdd_monitor.agent_query import AgentQuery


NOW = '2026-10-11T12:00:00+08:00'
SHOPS = [dict(shop_id='a', shop_name='测试店A'), dict(shop_id='b', shop_name='测试店B')]


def snapshot():
    runs, cards = [], []
    titles = ['原神可爱徽章', '鬼灭之刃立牌', '鬼灭之刃原神联名徽章', '普通商品', '原神毛绒', '原神可爱钥匙扣']
    prices = ['¥5', '券后¥20', '¥20~30', None, '2件¥9.9', '35元']
    for day, values in ((9, [0, 20, 30, 30, 5, 60]), (10, [10, 50, 70, 40, 5, 70]), (11, [40, 40, 70, 50, 5, 90])):
        for sid, name, count in (('a', '测试店A', 6), ('b', '测试店B', 1)):
            rid = f'{sid}-{day}'
            runs.append(dict(run_id=rid, shop_id=sid, shop_name=name, status='complete', end_boundary_observed=True,
                observed_from=f'2026-10-{day:02d}T10:00:00+08:00', observed_to=f'2026-10-{day:02d}T10:10:00+08:00'))
            for index in range(count):
                value = values[index] if sid == 'a' else {9: 10, 10: 15, 11: 25}[day]
                cards.append(dict(observation_id=len(cards) + 1, run_id=rid, view_order=index + 1,
                    title=titles[index], price_raw=prices[index] if sid == 'a' else '¥15', goods_id=str(index + 1),
                    identity_status='unique_goods_id', sales_value=value, sales_raw=f'已拼{value}件',
                    sales_label='已拼', sales_unit='件', sales_precision='exact_display',
                    observed_at=f'2026-10-{day:02d}T10:05:00+08:00', observed_at_precision='card_read',
                    image_url=f'https://example.test/{sid}/{index}.png'))
    return dict(id='market:test', generatedAt=NOW, queries=dict(runs=dict(rows=runs), observations=dict(rows=cards)))


def cards_for(data, rid):
    return [row for row in data['queries']['observations']['rows'] if row['run_id'] == rid]


def row_for(rows, key):
    return next(row for row in rows if row['key'] == key)


def long_history(days=50):
    runs, cards = [], []
    last = datetime.fromisoformat(NOW)
    for index in range(days):
        day = (last - timedelta(days=days - index - 1)).date().isoformat()
        rid = f'a-{index}'
        runs.append(dict(run_id=rid, shop_id='a', shop_name='测试店A', status='complete', end_boundary_observed=True,
            observed_from=day + 'T10:00:00+08:00', observed_to=day + 'T10:10:00+08:00'))
        cards.append(dict(observation_id=index + 1, run_id=rid, view_order=1, title='原神徽章', price_raw='券后¥5.00',
            goods_id='1', identity_status='unique_goods_id', sales_raw=f'已拼{index}件', sales_value=index,
            sales_label='已拼', sales_unit='件', sales_precision='exact_display',
            observed_at=day + 'T10:05:00+08:00', observed_at_precision='card_read'))
    return dict(id='long:test', generatedAt=NOW, queries=dict(runs=dict(rows=runs), observations=dict(rows=cards)))


class MarketEvidenceTests(unittest.TestCase):
    def build(self, data=None, shops=None, **options):
        return build_market_evidence(AgentQuery(data or snapshot()), shops or SHOPS, now=options.pop('now', NOW), **options)

    def test_latest_complete_scoped_original_cards_and_not_summed_units(self):
        data = snapshot()
        before = deepcopy(data)
        report = self.build(data)
        self.assertEqual(report['coverage']['latest_complete_listing_count'], 7)
        self.assertEqual(report['coverage']['today_complete_shop_count'], 2)
        ip = row_for(report['ip_rows'], 'genshin')
        self.assertEqual((ip['listing_count'], ip['shop_count']), (4, 2))
        self.assertEqual(ip['top_shop_display_share'], .75)
        self.assertNotIn('market_sales', ip)
        self.assertNotIn('sum', ip['display_count_distribution'])
        self.assertEqual(data, before)
        json.dumps(report, allow_nan=False)

    def test_ip_unknown_multiple_and_game_are_mutually_exclusive(self):
        report = self.build()
        self.assertEqual(sum(row['listing_count'] for row in report['ip_rows']), 7)
        self.assertEqual(row_for(report['ip_rows'], 'genshin')['ip_kind'], 'game')
        self.assertEqual(row_for(report['ip_rows'], 'demon_slayer')['ip_kind'], 'anime_manga')
        self.assertEqual(row_for(report['ip_rows'], 'multi')['listing_count'], 1)
        self.assertEqual(row_for(report['ip_rows'], 'unknown')['listing_count'], 1)
        self.assertEqual(report['coverage']['unknown_ip_count'], 1)

    def test_character_names_and_visual_appearance_never_guess_ip_or_style(self):
        data = snapshot()
        cards_for(data, 'a-11')[0]['title'] = '蝴蝶忍精美徽章'
        report = self.build(data, shops=SHOPS[:1])
        self.assertEqual(report['coverage']['unknown_ip_count'], 2)
        self.assertEqual(row_for(report['style_rows'], 'cute')['listing_count'], 1)
        self.assertEqual(row_for(report['style_rows'], 'unknown')['evidence_basis'], 'explicit_title_terms')

    def test_price_scalar_coupon_and_plain_never_mixed(self):
        for raw, basis, value in [('¥7.90', 'plain_display', 7.9), ('7.9', 'plain_display', 7.9),
                                  ('券后 ¥7.90', 'coupon_display', 7.9), ('￥0元', 'plain_display', 0)]:
            with self.subTest(raw=raw):
                self.assertEqual((parse_display_price(raw)['basis'], parse_display_price(raw)['value']), (basis, value))
        data = snapshot()
        cards_for(data, 'b-11')[0]['price_raw'] = '券后¥100'
        row = row_for(self.build(data)['form_rows'], 'badge')
        self.assertEqual(row['price_stats']['plain_display']['median'], 5.)
        self.assertEqual(row['price_stats']['coupon_display']['median'], 100.)
        self.assertNotIn('price_median', row)

    def test_ranges_missing_negative_and_mixed_pack_are_not_guessed(self):
        for raw in ('¥4~8', '¥4-8', '¥4起', '2件¥9.9', '10个装¥5', '¥-3', '原价¥10券后¥5', '5.00/件', True, 5, None, ''):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_display_price(raw)['value'])
        self.assertEqual(self.build()['coverage']['price_basis_counts'],
                         {'plain_display': 3, 'coupon_display': 1, 'range_or_mixed': 2, 'unknown': 1})

    def test_price_bands_exact_boundaries_and_within_form_shop_medians(self):
        for raw, band in [('10', 'le10'), ('10.01', '10to30'), ('30', '10to30'), ('30.01', 'gt30')]:
            self.assertEqual(parse_display_price(raw)['band'], band)
        stats = row_for(self.build()['form_rows'], 'badge')['price_stats']['plain_display']
        self.assertEqual((stats['median'], stats['p25'], stats['p75']), (10, 7.5, 12.5))
        self.assertEqual(stats['median_shop_price'], 10)
        self.assertEqual(len(stats['shop_price_medians']), 2)

    def test_intersection_is_same_ip_form_and_price_basis(self):
        report = self.build(ip='原神', form='徽章/吧唧')
        self.assertEqual(report['coverage']['selected_listing_count'], 2)
        self.assertEqual({row['form_key'] for row in report['intersection_rows']}, {'badge'})
        self.assertEqual({row['ip_key'] for row in report['intersection_rows']}, {'genshin'})
        self.assertEqual(sum(row['listing_count'] for row in report['intersection_rows']), 2)
        self.assertEqual(report['growth_groups'][0]['listing_count'], 2)
        with self.assertRaises(ValueError):
            self.build(ip='某未识别角色')

    def test_growth_uses_all_cards_and_denominators_not_top_twenty(self):
        data = snapshot()
        for rid in ('a-10', 'a-11'):
            template = cards_for(data, rid)[0]
            for index in range(30):
                data['queries']['observations']['rows'].append(dict(template,
                    observation_id=1000 + (0 if rid == 'a-10' else 100) + index,
                    goods_id=str(100 + index), view_order=10 + index,
                    sales_value=1 if rid == 'a-10' else 2, sales_raw='已拼1件' if rid == 'a-10' else '已拼2件'))
        report = self.build(data)
        yesterday = report['growth_groups'][0]
        self.assertEqual(yesterday['listing_count'], 37)
        self.assertEqual(yesterday['comparable_listing_count'], 36)
        self.assertEqual(yesterday['growth_listing_count'], 34)
        self.assertEqual(yesterday['gaps'], {'negative_anomaly': 1})
        self.assertFalse(yesterday['sampled'])
        self.assertEqual(yesterday['confirmed']['growth_listing_count'], 34)
        self.assertEqual(row_for(yesterday['ip_rows'], 'genshin')['growth_listing_count'], 33)

    def test_negative_count_reset_is_gap_not_negative_demand(self):
        report = self.build()
        group = report['growth_groups'][0]
        self.assertEqual((group['comparable_listing_count'], group['uncomparable_listing_count']), (6, 1))
        self.assertEqual(group['gaps'], {'negative_anomaly': 1})
        self.assertEqual(group['growth_listing_count'], 4)
        self.assertEqual(group['median_delta'], 10)
        self.assertEqual(group['growth_share'], .666667)

    def test_zero_baseline_has_no_infinite_growth_rate(self):
        data = snapshot()
        cards_for(data, 'a-10')[0].update(sales_value=0, sales_raw='已拼0件')
        report = self.build(data)
        group = report['growth_groups'][0]
        self.assertEqual(group['zero_baseline_count'], 1)
        first = next(ref for ref in group['source_samples'] if ref['current_value'] == 40)
        self.assertIsNone(first['growth_rate'])
        json.dumps(report, allow_nan=False)

    def test_same_title_image_channel_is_separate_and_sha_alone_not_enough(self):
        data = snapshot()
        for card in data['queries']['observations']['rows']:
            card.update(goods_id=None, identity_status='unknown_no_goods_id')
        report = self.build(data)
        self.assertEqual(report['growth_groups'][0]['confirmed']['comparable_listing_count'], 0)
        self.assertEqual(report['growth_groups'][0]['provisional']['comparable_listing_count'], 6)
        for card in data['queries']['observations']['rows']:
            card.update(image_url=None, asset_sha256='a' * 64, image_content_status='verified_local')
        self.assertEqual(self.build(data)['growth_groups'][0]['comparable_listing_count'], 0)

    def test_duplicate_goods_id_cannot_be_hidden_by_filtered_titles(self):
        data = snapshot()
        original = cards_for(data, 'a-11')[0]
        data['queries']['observations']['rows'].append(dict(original, observation_id=999, view_order=100, title='普通商品'))
        group = self.build(data, shops=SHOPS[:1], ip='genshin', form='badge')['growth_groups'][0]
        self.assertEqual(group['comparable_listing_count'], 0)
        self.assertEqual(group['gaps'], {'identity_conflict': 1})

    def test_same_goods_id_in_other_shop_never_cross_pairs(self):
        group = self.build(ip='genshin', form='badge')['growth_groups'][0]
        b = next(ref for ref in group['source_samples'] if ref['shop_id'] == 'b')
        self.assertEqual((b['previous_value'], b['current_value']), (15, 25))
        self.assertEqual(b['previous_run_id'], 'b-10')

    def test_missing_metric_and_bad_time_stay_gaps(self):
        data = snapshot()
        cards_for(data, 'a-11')[0]['sales_label'] = '总售'
        cards_for(data, 'a-11')[3]['observed_at'] = '2026-10-10T09:00:00+08:00'
        group = self.build(data)['growth_groups'][0]
        self.assertEqual(group['gaps'], {'sales_not_comparable': 1, 'negative_anomaly': 1, 'time_unverified': 1})

    def test_partial_latest_is_not_substitute_for_complete_day(self):
        data = snapshot()
        run = next(run for run in data['queries']['runs']['rows'] if run['run_id'] == 'a-11')
        run.update(status='partial', end_boundary_observed=False)
        report = self.build(data)
        self.assertEqual(report['coverage']['today_complete_shop_count'], 1)
        self.assertEqual(report['coverage']['stale_shop_count'], 1)
        self.assertEqual(report['growth_groups'][0]['shop_states'], {'missing_today': 1, 'available': 1})
        self.assertEqual(report['growth_groups'][0]['listing_count'], 1)

    def test_no_borrowed_baseline_when_yesterday_missing_or_partial(self):
        data = snapshot()
        run = next(run for run in data['queries']['runs']['rows'] if run['run_id'] == 'a-10')
        run.update(status='partial', end_boundary_observed=False)
        report = self.build(data, shops=SHOPS[:1])
        self.assertEqual(report['growth_groups'][0]['gaps'], {'partial_baseline': 6})
        self.assertEqual(report['growth_groups'][1]['baseline_complete_shop_count'], 1)
        self.assertEqual(report['growth_groups'][0]['from_date'], '2026-10-10')
        self.assertEqual(report['growth_groups'][1]['from_date'], '2026-10-09')

    def test_old_and_future_snapshots_never_become_today(self):
        report = self.build(now='2026-10-14T12:00:00+08:00')
        self.assertEqual(report['growth_groups'][0]['comparable_listing_count'], 0)
        self.assertEqual(report['growth_groups'][0]['shop_states'], {'missing_today': 2})
        before = self.build(now='2026-10-11T01:00:00+08:00')
        self.assertEqual(before['coverage']['reference_dates'], {'2026-10-10': 2})
        self.assertEqual(before['growth_groups'][0]['shop_states'], {'missing_today': 2})

    def test_single_date_no_growth_and_unknown_catalog_member_gap(self):
        data = snapshot()
        data['queries']['runs']['rows'] = [row for row in data['queries']['runs']['rows'] if row['run_id'].endswith('-11')]
        data['queries']['observations']['rows'] = [row for row in data['queries']['observations']['rows'] if row['run_id'].endswith('-11')]
        report = self.build(data, shops=SHOPS + [dict(shop_id='c', shop_name='未采店')])
        self.assertEqual(report['coverage']['missing_complete_shop_count'], 1)
        self.assertEqual(report['growth_groups'][0]['gaps'], {'missing_baseline': 7})
        self.assertEqual(report['forecast']['continuous_complete_days_min'], 0)

    def test_scope_bounds_duplicates_conflicts_and_naive_clock_rejected(self):
        for shops in ([], SHOPS + [SHOPS[0]], [dict(shop_id='a', shop_name='错店名')],
                      [dict(shop_id=f's{i}', shop_name=str(i)) for i in range(301)]):
            with self.subTest(shops=shops[:3]), self.assertRaises(ValueError):
                build_market_evidence(AgentQuery(snapshot()), shops, now=NOW)
        with self.assertRaises(ValueError):
            self.build(now='2026-10-11T12:00:00')

    def test_three_hundred_shops_are_bounded_and_all_covered(self):
        shops = SHOPS + [dict(shop_id=f'x{i}', shop_name=f'未采店{i}') for i in range(298)]
        report = self.build(shops=shops)
        self.assertEqual(report['scope']['shop_count'], 300)
        self.assertEqual(report['coverage']['missing_complete_shop_count'], 298)
        self.assertEqual(len(report['coverage']['shop_rows']), 20)
        projected = market_projection(report)
        self.assertEqual(len(projected['scope']['shop_names']), 20)
        self.assertNotIn('shops', projected['scope'])
        self.assertNotIn('shop_ids', projected['scope'])

    def test_identity_and_continuity_are_distinct_forecast_gates(self):
        report = self.build()
        forecast = report['forecast']
        self.assertEqual(forecast['status'], 'insufficient_data')
        self.assertEqual(forecast['continuous_complete_days_max'], 3)
        self.assertEqual(forecast['readiness']['identity'], 'reliable_current_identity_available')
        self.assertEqual(forecast['readiness']['data_history'], 'insufficient_continuous_history')
        self.assertEqual(forecast['completed_backtest_windows'], 0)
        self.assertFalse(forecast['prediction_generated'])

    def test_fifty_points_only_allows_future_validation_not_prediction(self):
        report = self.build(long_history(), shops=SHOPS[:1])
        forecast = report['forecast']
        self.assertEqual(forecast['engineering_policy']['required_increment_days'], 49)
        self.assertEqual(forecast['continuous_complete_days_min'], 50)
        self.assertEqual(forecast['identity_qualified_series_count'], 1)
        self.assertEqual(forecast['status'], 'not_run')
        self.assertEqual(forecast['readiness']['backtest'], 'not_run')
        self.assertEqual(forecast['readiness']['fitted_model'], 'not_run')
        self.assertNotIn('prediction', forecast)

    def test_forecast_missing_day_and_reset_break_history(self):
        data = long_history()
        data['queries']['runs']['rows'][30].update(status='partial', end_boundary_observed=False)
        forecast = self.build(data, shops=SHOPS[:1])['forecast']
        self.assertEqual(forecast['continuous_complete_days_max'], 19)
        self.assertEqual(forecast['identity_qualified_series_count'], 0)
        data = long_history()
        data['queries']['observations']['rows'][30].update(sales_value=0, sales_raw='已拼0件')
        forecast = self.build(data, shops=SHOPS[:1])['forecast']
        self.assertEqual(forecast['continuous_complete_days_max'], 50)
        self.assertEqual(forecast['identity_qualified_series_count'], 0)
        self.assertEqual(forecast['status'], 'insufficient_data')

    def test_forecast_no_reliable_goods_identity_no_series(self):
        data = long_history()
        for card in data['queries']['observations']['rows']:
            card.update(goods_id=None, identity_status='unknown_no_goods_id')
        forecast = self.build(data, shops=SHOPS[:1])['forecast']
        self.assertEqual(forecast['readiness']['identity'], 'insufficient_reliable_identity')
        self.assertEqual(forecast['identity_qualified_series_count'], 0)
        self.assertEqual(forecast['status'], 'insufficient_data')

    def test_projection_whitelist_excludes_secrets_urls_paths_and_raw_prices(self):
        report = self.build()
        secret = 'SECRET_SHOULD_NEVER_LEAVE'
        report['credential'] = secret
        report['source_refs'][0].update(url='https://secret.test/' + secret, source_path='C:/secret/' + secret)
        report['ip_rows'][0].update(raw_title=secret, price_raw=secret, api_token=secret,
                                  label='原神 https://secret.test/leak C:\\private\\leak')
        report['ip_rows'][0]['price_stats']['plain_display']['token'] = secret
        report['forecast'].update(prediction=[99999], secret=secret)
        report['scope']['shops'][0]['shop_name'] = '店A https://secret.test/leak'
        packet = market_projection(report)
        encoded = json.dumps(packet, ensure_ascii=False, allow_nan=False)
        self.assertNotIn(secret, encoded)
        self.assertNotIn('https://', encoded)
        self.assertNotIn('C:', encoded)
        self.assertNotIn('price_raw', encoded)
        self.assertNotIn('raw_title', encoded)
        self.assertNotIn('prediction":', encoded)
        self.assertEqual(len(packet['growth_groups']), 2)
        self.assertFalse(packet['forecast']['prediction_generated'])

    def test_projection_overview_and_focused_dimension_are_explicitly_bounded(self):
        report = self.build()
        overview = market_projection(report)
        self.assertEqual(overview['dimension'], 'overview')
        for key in ('ip_rows', 'form_rows', 'style_rows', 'price_rows'):
            self.assertLessEqual(len(overview[key]), 3)
        self.assertLessEqual(len(overview['intersection_rows']), 5)
        focus = market_projection(report, 'ip')
        self.assertEqual(focus['dimension'], 'ip')
        self.assertEqual(len(focus['ip_rows']), len(report['ip_rows']))
        self.assertEqual(focus['form_rows'], [])
        self.assertEqual(focus['coverage']['group_coverage']['form']['model_shown_group_count'], 0)
        self.assertEqual(focus['growth_groups'][0]['median_population'],
                         'all_comparable_original_cards_including_zero_change')
        with self.assertRaises(ValueError):
            market_projection(report, 'raw_database')

    def test_full_price_population_survives_truncated_intersection_and_is_sanitized(self):
        report = self.build()
        report['intersection_rows'] = report['intersection_rows'][:1]
        report['price_rows'][0]['label'] += ' https://private.test/source'
        packet = market_projection(report, 'intersection')
        self.assertEqual(sum(row['listing_count'] for row in packet['price_distribution']), 7)
        self.assertTrue(any(row['price_band'] == 'gt30' for row in packet['price_distribution']))
        self.assertNotIn('https://', json.dumps(packet))

    def test_bounded_rows_source_refs_and_unknown_buckets(self):
        from pdd_monitor.agent_market import IP_DICTIONARY
        data = snapshot()
        template = cards_for(data, 'a-11')[0]
        for index, ip in enumerate(IP_DICTIONARY):
            data['queries']['observations']['rows'].append(dict(template, observation_id=1000 + index,
                view_order=50 + index, title=ip[1] + '立牌', goods_id=str(200 + index)))
        report = self.build(data)
        self.assertLessEqual(len(report['ip_rows']), 20)
        self.assertGreater(report['coverage']['group_coverage']['ip']['omitted_group_count'], 0)
        self.assertIn('unknown', {row['key'] for row in report['ip_rows']})
        self.assertIn('multi', {row['key'] for row in report['ip_rows']})
        self.assertLessEqual(len(report['source_refs']), 20)
        for rows in ('ip_rows', 'form_rows', 'style_rows', 'price_rows', 'intersection_rows'):
            self.assertLessEqual(len(report[rows]), 20)
            self.assertTrue(all(len(row['source_samples']) <= 3 for row in report[rows]))


if __name__ == '__main__':
    unittest.main()
