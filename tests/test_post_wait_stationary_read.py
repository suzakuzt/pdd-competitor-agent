"""Explicit fresh formal stationary reads; only TemporaryDirectory captures."""
import copy
import unittest
from tests import test_capture_integrity as legacy
from pdd_monitor.capture_integrity import verify_capture

V2 = 'bounded_frontier_reentry_v2'
POLICY = 'formal_stationary_after_wait_v1'
KIND = 'frontier_stationary_read_v1'


def reposition(batch, y):
    batch['scrollTop'] = y
    for card in batch['cards']:
        p = card['position']
        p['viewportTop'], p['viewportBottom'] = p['top'] - y, p['bottom'] - y
        card['inViewport'] = p['viewportBottom'] > 0 and p['viewportTop'] < batch['viewportHeight']
    batch['slotManifest'] = [{k: copy.deepcopy(c[k]) for k in ('slot', 'domColumn', 'domRow', 'position', 'pendingReasons')} |
                             {'state': 'ready' if c['ready'] else 'pending'} for c in batch['cards']]


class PostWaitStationaryTests(unittest.TestCase):
    def setUp(self):
        self.f = legacy.CaptureIntegrityTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def fixture(self, append=True, end=False):
        self.f.batches = legacy.reentry_batches(append=append, end=end)
        first, second, third = self.f.batches
        for b in self.f.batches:
            b.update(frontierRecoveryPolicy=V2, postWaitReadPolicy=POLICY, frontierLoadingRegion=None)
        reposition(second, 400)
        second['scrollEvidence']['scrollReceipt']['immediateTop'] = 400
        second['frontierLoadingRegion'] = {'basis': 'public_trailing_loading_region_v1', 'label': '正在加载中...',
            'documentTop': 458, 'documentBottom': 508, 'left': 0, 'right': 300, 'width': 300, 'height': 50,
            'viewportTop': 58, 'viewportBottom': 108}
        reposition(third, 400)
        third['scrollEvidence'] = {'kind': KIND, 'from': 400, 'readCoverageBottom': 450,
            'maxAllowedScrollTop': 450, 'requestedPixels': 0, 'requestedViewportUnits': 0}
        third['scrollEvidence']['scrollReceipt'] = legacy.scroll_ack(third['scrollEvidence'], second, immediate=400,
                                                                     height=third['scrollHeight'])
        if end:
            third['boundaries'] = [{'top': 380, 'bottom': 395, 'documentTop': 780, 'rendered': True, 'visible': True}]
        self.refresh()

    def refresh(self):
        self.f.snap = legacy.snapshot(self.f.batches, reason=None if self.f.batches[-1]['complete'] else 'synthetic_formal_stationary_stop')
        self.f.snap['collectionEvidence'].update(scrollCoveragePolicy=legacy.SCROLL_POLICY,
                                                 frontierRecoveryPolicy=V2, postWaitReadPolicy=POLICY)

    def verify(self):
        return verify_capture(self.f.save())

    def reject(self, code=None):
        result = self.verify()
        self.assertFalse(result['valid'], result)
        if code:
            self.assertIn(code, [e['code'] for e in result['errors']], result)

    def test_new_formal_cards_skip_stale_loading_recovery_and_still_require_real_end(self):
        self.fixture(append=True, end=False)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 3)
        self.assertEqual(result['verified_status'], 'partial')
        self.assertEqual(self.f.batches[-1]['noProgressReads'], 0)
        self.fixture(append=True, end=True)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['verified_status'], 'complete')

    def test_false_hint_with_no_formal_progress_does_not_reset_counter_or_complete(self):
        self.fixture(append=False, end=False)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 2)
        self.assertEqual(result['verified_status'], 'partial')
        self.assertEqual(self.f.batches[-1]['noProgressReads'], 2)
        self.f.batches[-1]['noProgressReads'] = 0
        self.refresh()
        self.reject('no_progress_mismatch')

    def test_second_no_progress_read_can_formally_append_without_recovery(self):
        self.fixture(append=False, end=False)
        fourth = copy.deepcopy(self.f.batches[-1])
        fourth.update(batch=4, at='2026-10-05T01:03:00.000Z', added=1, seen=3, noProgressReads=0)
        fourth['cards'].append(legacy.card(2, 600, 400))
        reposition(fourth, 400)
        fourth.update(columnSlotCounts=[3], loadedCardCount=3, readCoverageBottom=750, scrollHeight=1150)
        fourth['scrollEvidence']['scrollReceipt']['scrollHeight'] = 1150
        self.f.batches.append(fourth)
        self.refresh()
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 3)

    def test_new_pending_slot_and_visible_end_remain_partial(self):
        self.fixture(append=True, end=True)
        third = self.f.batches[-1]
        third['cards'][-1] = legacy.card(2, 600, 400, ready=False)
        reposition(third, 400)
        third.update(added=0, seen=2, pending=1, complete=False)
        self.refresh()
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['verified_status'], 'partial')
        self.assertEqual(result['card_count'], 2)

    def test_existing_pending_to_ready_is_derived_from_formal_cards(self):
        self.fixture(append=False, end=False)
        for b in self.f.batches[:2]:
            b['cards'][-1] = legacy.card(1, 300, b['scrollTop'], ready=False)
            reposition(b, b['scrollTop'])
            b.update(seen=1, pending=1, added=1 if b['batch'] == 1 else 0)
        self.f.batches[-1].update(added=1, seen=2, noProgressReads=0)
        self.refresh()
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 2)

    def test_absent_wrong_null_and_non_v2_policy_reject_the_new_kind(self):
        for value in (None, 'unknown', True):
            with self.subTest(value=value):
                self.fixture()
                self.f.snap['collectionEvidence']['postWaitReadPolicy'] = value
                self.reject('post_wait_read_policy_mismatch')
        self.fixture()
        self.f.snap['collectionEvidence'].pop('postWaitReadPolicy')
        for b in self.f.batches: b.pop('postWaitReadPolicy')
        self.reject('invalid_post_wait_stationary_read')
        for value in (None, legacy.RECOVERY_POLICY):
            with self.subTest(recovery=value):
                self.fixture()
                self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = value
                self.reject()

    def test_policy_is_identical_in_every_batch_including_initial(self):
        for index in (0, 1, 2):
            self.fixture()
            self.f.batches[index].pop('postWaitReadPolicy')
            self.reject('post_wait_read_policy_mismatch')

    def test_scroll_mode_has_exact_fields_finite_zero_and_no_recovery(self):
        for key, value in [('requestedPixels', False), ('requestedPixels', 1), ('requestedViewportUnits', False),
                           ('requestedViewportUnits', '0'), ('mode', 'unknown'), ('stationaryRead', True),
                           ('frontierRecoveryRequest', {}), ('kind', 'unknown')]:
            with self.subTest(key=key, value=value):
                self.fixture()
                self.f.batches[-1]['scrollEvidence'][key] = value
                self.reject()

    def test_declared_policy_also_rejects_unknown_mode_fields_on_normal_steps(self):
        self.fixture()
        self.f.batches[1]['scrollEvidence']['stationaryRead'] = True
        self.reject('invalid_post_wait_stationary_read')

    def test_native_two_pixel_rounding_is_allowed_without_inferred_movement(self):
        self.fixture()
        ack = self.f.batches[-1]['scrollEvidence']['scrollReceipt']
        ack['observedFrom'] = ack['immediateTop'] = 402
        reposition(self.f.batches[-1], 402)
        self.refresh()
        result = self.verify()
        self.assertTrue(result['valid'], result)

    def test_stationary_mode_cannot_be_used_after_a_formal_progress_batch(self):
        self.fixture()
        fourth = copy.deepcopy(self.f.batches[-1])
        fourth.update(batch=4, at='2026-10-05T01:03:00.000Z', added=0, noProgressReads=1)
        fourth['scrollEvidence'].update(readCoverageBottom=750, maxAllowedScrollTop=750)
        fourth['scrollEvidence']['scrollReceipt']['maxAllowedScrollTop'] = 750
        self.f.batches.append(fourth)
        self.refresh()
        self.reject('invalid_post_wait_stationary_read')

    def test_native_ack_and_final_read_are_zero_against_the_previous_actual_top(self):
        for key in ('observedFrom', 'immediateTop', 'targetScrollTop'):
            self.fixture()
            self.f.batches[-1]['scrollEvidence']['scrollReceipt'][key] = 403
            self.reject()
        self.fixture()
        reposition(self.f.batches[-1], 403)
        self.refresh()
        self.reject('invalid_post_wait_stationary_read')
        for key in ('observedFrom', 'immediateTop'):
            self.fixture()
            self.f.batches[-1]['scrollEvidence']['scrollReceipt'][key] = False
            self.reject('invalid_scroll_receipt')
        self.fixture()
        self.f.batches[-1]['scrollEvidence']['scrollReceipt']['frontierRecovery'] = {}
        self.reject('invalid_scroll_receipt')

    def test_original_shop_viewport_card_identity_and_layout_gates_remain(self):
        for change in ('shop', 'viewport', 'slot', 'title', 'position'):
            with self.subTest(change=change):
                self.fixture()
                b = self.f.batches[-1]
                if change == 'shop': b['pageUrl'] = legacy.URL.replace('900000001', '900000002')
                elif change == 'viewport': b['viewportWidth'] += 1
                elif change == 'slot': b['slotManifest'][0]['slot'] = '0:99'
                elif change == 'title': b['cards'][0]['identityTitle'] = 'SYNTHETIC REPLACED'
                else: b['cards'][0]['position']['top'] += 3
                self.refresh()
                self.reject()

    def test_fabricated_complete_from_hint_without_formal_end_rejects(self):
        self.fixture(append=False, end=False)
        self.f.batches[-1]['complete'] = True
        self.refresh()
        self.reject('false_complete')


if __name__ == '__main__':
    unittest.main()
