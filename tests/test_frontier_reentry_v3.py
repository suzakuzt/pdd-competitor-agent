"""Explicit late geometry recovery v3. Captures are temporary synthetic data."""
import copy
import math
import unittest
from tests import test_capture_integrity as legacy
from pdd_monitor.capture_integrity import verify_capture

V2 = 'bounded_frontier_reentry_v2'
V3 = 'bounded_frontier_reentry_v3'
POST = 'formal_stationary_after_wait_v1'
STATIONARY = 'frontier_stationary_read_v1'


def geometry(y):
    return {'basis': 'public_trailing_loading_region_v1', 'label': '正在加载中...', 'documentTop': 458,
            'documentBottom': 508, 'left': 0, 'right': 300, 'width': 300, 'height': 50,
            'viewportTop': 458-y, 'viewportBottom': 508-y}


def scroll(previous, *, recovery=False, stationary=False, height=850):
    limit = max(previous['scrollTop'], previous['readCoverageBottom'])
    pixels = 0 if stationary else max(0, min(previous['viewportHeight'] * 3, limit - previous['scrollTop']))
    value = {'kind': STATIONARY if stationary else ('normal_scroll' if pixels > 0 else 'stationary_read'),
             'from': previous['scrollTop'], 'readCoverageBottom': previous['readCoverageBottom'],
             'maxAllowedScrollTop': limit, 'requestedPixels': pixels, 'requestedViewportUnits': pixels/previous['viewportHeight']}
    ack = legacy.scroll_ack(value, previous, immediate=450, height=height)
    if recovery:
        region = previous['frontierLoadingRegion']
        up = max(4, math.ceil(previous['scrollTop']+previous['viewportHeight']-region['documentTop']+4))
        value['frontierRecoveryRequest'] = {'policy': V3, 'upPixels': up, 'region': copy.deepcopy(region),
            'shopName': 'SYNTHETIC TEST ONLY', 'readCoverageBottom': previous['readCoverageBottom'], 'viewportWidth': previous['viewportWidth']}
        ack['frontierRecovery'] = {'policy': V3, 'upPixels': up, 'upTargetScrollTop': 450-up, 'upObservedScrollTop': 450-up,
            'returnTargetScrollTop': 450+pixels, 'returnObservedScrollTop': 450,
            'loadingBefore': geometry(450), 'loadingOutside': geometry(450-up), 'loadingReturned': geometry(450),
            'settleFrames': 2, 'settleMs': 32}
    value['scrollReceipt'] = ack
    return value


class FrontierV3Tests(unittest.TestCase):
    def setUp(self):
        self.f = legacy.CaptureIntegrityTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def fixture(self, append=False, end=False, late=True):
        for old in (self.f.directory / 'batches').glob('batch_*.json'):
            old.unlink()
        first, second, fourth = legacy.reentry_batches(append=append, end=end)
        for b in (first, second, fourth):
            b.update(frontierRecoveryPolicy=V3, postWaitReadPolicy=POST, frontierLoadingRegion=None)
        second['frontierLoadingRegion'] = None if late else geometry(450)
        third = copy.deepcopy(second)
        third.update(batch=3, at='2026-10-05T01:02:00.000Z', noProgressReads=2, frontierLoadingRegion=geometry(450))
        third['scrollEvidence'] = scroll(second, recovery=not late)
        fourth.update(batch=4, at='2026-10-05T01:03:00.000Z', noProgressReads=0 if append else 3,
                      frontierLoadingRegion=None if append else geometry(450))
        fourth['scrollEvidence'] = scroll(third, recovery=late, height=fourth['scrollHeight'])
        self.f.batches = [first, second, third, fourth]
        self.refresh()

    def refresh(self):
        self.f.snap = legacy.snapshot(self.f.batches, reason=None if self.f.batches[-1]['complete'] else 'synthetic_v3_frontier_stop')
        self.f.snap['collectionEvidence'].update(scrollCoveragePolicy=legacy.SCROLL_POLICY,
            frontierRecoveryPolicy=V3, postWaitReadPolicy=POST)

    def verify(self):
        return verify_capture(self.f.save())

    def reject(self, code=None):
        result = self.verify()
        self.assertFalse(result['valid'], result)
        if code: self.assertIn(code, [e['code'] for e in result['errors']], result)

    def append_formal(self, *, end=False):
        previous = self.f.batches[-1]
        page = legacy.batch(2)
        page.update(batch=len(self.f.batches)+1, at=f'2026-10-05T01:{len(self.f.batches):02}:00.000Z',
            scrollHeight=1150, complete=end, endBoundaryObserved=end, boundaries=page['boundaries'] if end else [],
            frontierRecoveryPolicy=V3, postWaitReadPolicy=POST, frontierLoadingRegion=None,
            scrollCoveragePolicy=legacy.SCROLL_POLICY, noProgressReads=0)
        page['scrollEvidence'] = scroll(previous, stationary=True, height=1150)
        self.f.batches.append(page)
        self.refresh()

    def test_geometry_first_visible_after_second_stall_can_reenter_and_formally_append(self):
        self.fixture(append=True, end=False)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 3)
        self.assertEqual(result['verified_status'], 'partial')
        self.fixture(append=True, end=True)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['verified_status'], 'complete')

    def test_actual_third_no_progress_is_partial_and_can_only_complete_from_a_new_formal_end(self):
        self.fixture()
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 2)
        self.assertEqual(result['verified_status'], 'partial')
        self.assertEqual(self.f.batches[-1]['noProgressReads'], 3)
        self.append_formal(end=True)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.assertEqual(result['card_count'], 3)
        self.assertEqual(result['verified_status'], 'complete')

    def test_v3_fourth_unreported_stall_is_rejected_while_old_v2_still_rejects_third(self):
        self.fixture()
        fifth = copy.deepcopy(self.f.batches[-1])
        fifth.update(batch=5, at='2026-10-05T01:04:00.000Z', noProgressReads=4)
        fifth['scrollEvidence'] = scroll(self.f.batches[-1])
        self.f.batches.append(fifth)
        self.refresh()
        self.reject('unreported_stop')
        self.fixture()
        self.f.batches[-1]['scrollEvidence'] = scroll(self.f.batches[-2])
        for b in self.f.batches: b['frontierRecoveryPolicy'] = V2
        self.refresh()
        self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = V2
        self.reject('unreported_stop')

    def test_recovery_at_first_stall_consumes_the_same_slot_frontier_once(self):
        self.fixture(late=False)
        result = self.verify()
        self.assertTrue(result['valid'], result)
        self.f.batches[-1]['scrollEvidence'] = scroll(self.f.batches[-2], recovery=True)
        self.reject('frontier_recovery_policy_mismatch')

    def test_new_geometry_at_third_stall_does_not_authorize_a_later_recovery(self):
        self.fixture()
        self.f.batches[2]['frontierLoadingRegion'] = None
        self.f.batches[3]['scrollEvidence'] = scroll(self.f.batches[2])
        fifth = copy.deepcopy(self.f.batches[-1])
        fifth.update(batch=5, at='2026-10-05T01:04:00.000Z', noProgressReads=4)
        fifth['scrollEvidence'] = scroll(self.f.batches[-1], recovery=True)
        self.f.batches.append(fifth)
        self.refresh()
        self.reject('frontier_recovery_policy_mismatch')

    def test_old_v2_cannot_accept_a_late_v3_request_or_receipt_by_renaming_the_declaration(self):
        self.fixture(append=True, end=True)
        for b in self.f.batches: b['frontierRecoveryPolicy'] = V2
        self.refresh()
        self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = V2
        self.reject('frontier_recovery_policy_mismatch')
        self.fixture(append=True, end=True)
        self.f.batches[-1]['scrollEvidence']['scrollReceipt']['frontierRecovery']['policy'] = V2
        self.reject('invalid_scroll_receipt')

    def test_v3_stationary_mode_is_declared_and_only_after_one_two_or_three_formal_stalls(self):
        for reads in (1, 2, 3):
            self.fixture()
            self.f.batches = self.f.batches[:reads+1]
            self.append_formal()
            result = self.verify()
            self.assertTrue(result['valid'], result)
            self.assertEqual(result['verified_status'], 'partial')
        self.fixture()
        self.append_formal()
        for b in self.f.batches: b.pop('postWaitReadPolicy')
        self.f.snap['collectionEvidence'].pop('postWaitReadPolicy')
        self.reject('invalid_post_wait_stationary_read')

    def test_stationary_no_recovery_exact_zero_fields_and_actual_top_still_apply_at_third_stall(self):
        for change in ('observed', 'immediate', 'final', 'pixels', 'bool', 'extra', 'recovery'):
            with self.subTest(change=change):
                self.fixture()
                self.append_formal()
                b = self.f.batches[-1]
                e = b['scrollEvidence']
                if change == 'observed': e['scrollReceipt']['observedFrom'] += 3
                elif change == 'immediate': e['scrollReceipt']['immediateTop'] += 3
                elif change == 'final': b['scrollTop'] += 3
                elif change == 'pixels': e['requestedPixels'] = 1
                elif change == 'bool': e['requestedPixels'] = False
                elif change == 'extra': e['mode'] = 'unknown'
                else: e['frontierRecoveryRequest'] = {}
                self.reject()

    def test_v3_recovery_preserves_exact_geometry_request_and_native_receipt_checks(self):
        for change in ('geometry', 'request', 'extra', 'not_outside', 'frames', 'moved_region', 'bool_top'):
            with self.subTest(change=change):
                self.fixture(append=True, end=True)
                b = self.f.batches[-1]
                e = b['scrollEvidence']
                r = e['scrollReceipt']['frontierRecovery']
                if change == 'geometry': self.f.batches[-2]['frontierLoadingRegion']['width'] = True
                elif change == 'request': e['frontierRecoveryRequest']['upPixels'] = 80
                elif change == 'extra': r['extra'] = True
                elif change == 'not_outside': r['loadingOutside'] = geometry(450)
                elif change == 'frames': r['settleFrames'] = 1
                elif change == 'moved_region': r['loadingOutside']['documentTop'] += 5
                else: r['upObservedScrollTop'] = True
                self.reject()

    def test_policy_presence_and_type_remain_strict_and_do_not_upgrade_v1(self):
        for change in ('batch', 'null', 'unknown', 'v1'):
            self.fixture(append=True, end=True)
            if change == 'batch': self.f.batches[-1]['frontierRecoveryPolicy'] = V2
            elif change == 'null': self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = None
            elif change == 'unknown': self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = 'bounded_frontier_reentry_v4'
            else: self.f.snap['collectionEvidence']['frontierRecoveryPolicy'] = legacy.RECOVERY_POLICY
            self.reject('post_wait_read_policy_mismatch' if change == 'v1' else 'frontier_recovery_policy_mismatch')

    def test_false_hint_never_resets_actual_third_stall_or_creates_complete_evidence(self):
        self.fixture()
        self.f.batches[-1]['noProgressReads'] = 0
        self.refresh()
        self.reject('no_progress_mismatch')
        self.fixture()
        self.f.batches[-1]['complete'] = True
        self.refresh()
        self.reject('false_complete')

    def test_new_formal_cards_still_reject_cross_store_and_old_slot_identity_changes(self):
        for change in ('store', 'identity', 'viewport'):
            self.fixture(append=True, end=True)
            b = self.f.batches[-1]
            if change == 'store': b['pageUrl'] = legacy.URL.replace('900000001', '900000002')
            elif change == 'identity': b['cards'][0]['identityTitle'] = 'SYNTHETIC REPLACED'
            else: b['viewportWidth'] += 1
            self.refresh()
            self.reject()


if __name__ == '__main__':
    unittest.main()
