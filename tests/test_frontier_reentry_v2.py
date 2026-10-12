"""Independent v2 protocol tests. Only TemporaryDirectory captures are written."""
import copy
import unittest
from tests import test_capture_integrity as legacy
from pdd_monitor.capture_integrity import verify_capture

V2 = 'bounded_frontier_reentry_v2'


def geometry(y):
    return {'basis': 'public_trailing_loading_region_v1', 'label': '正在加载中...', 'documentTop': 458,
            'documentBottom': 508, 'left': 0, 'right': 300, 'width': 300, 'height': 50,
            'viewportTop': 458-y, 'viewportBottom': 508-y}


class FrontierV2Tests(unittest.TestCase):
    def setUp(self):
        self.f = legacy.CaptureIntegrityTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def fixture(self, append=True, end=True):
        for old in (self.f.directory/'batches').glob('batch_*.json'):
            old.unlink()
        self.f.batches = legacy.reentry_batches(append=append, end=end)
        first, second, third = self.f.batches
        for b in self.f.batches:
            b.update(frontierRecoveryPolicy=V2, frontierLoadingRegion=None)
        second['frontierLoadingRegion'] = geometry(450)
        shop = legacy.snapshot(self.f.batches)['shopName']
        third['scrollEvidence']['frontierRecoveryRequest'] = {'policy': V2, 'upPixels': 396, 'region': geometry(450),
            'shopName': shop, 'readCoverageBottom': 450, 'viewportWidth': second['viewportWidth']}
        third['scrollEvidence']['scrollReceipt']['frontierRecovery'] = {'policy': V2, 'upPixels': 396, 'upTargetScrollTop': 54,
            'upObservedScrollTop': 54, 'returnTargetScrollTop': 450, 'returnObservedScrollTop': 450,
            'loadingBefore': geometry(450), 'loadingOutside': geometry(54), 'loadingReturned': geometry(450), 'settleFrames': 2, 'settleMs': 32}
        self.refresh(end=end)

    def refresh(self, end=True):
        self.f.snap = legacy.snapshot(self.f.batches, reason=None if end else 'synthetic stalled frontier')
        self.f.snap['collectionEvidence'].update(scrollCoveragePolicy=legacy.SCROLL_POLICY, frontierRecoveryPolicy=V2)

    def verify(self):
        return verify_capture(self.f.save())

    def failure(self, code):
        result = self.verify()
        self.assertFalse(result['valid'], result)
        self.assertIn(code, [e['code'] for e in result['errors']], result)

    def test_geometry_exit_then_return_can_append_and_complete_only_with_end(self):
        self.fixture();self.assertTrue(self.verify()['valid'])
        self.fixture(end=False);result=self.verify();self.assertTrue(result['valid'], result);self.assertEqual(result['verified_status'], 'partial')

    def test_no_loading_geometry_means_no_recovery_not_an_implicit_distance(self):
        self.fixture(append=False, end=False)
        self.f.batches[1]['frontierLoadingRegion'] = None
        self.f.batches[2]['scrollEvidence'].pop('frontierRecoveryRequest')
        self.f.batches[2]['scrollEvidence']['scrollReceipt'].pop('frontierRecovery')
        self.refresh(end=False);self.assertTrue(self.verify()['valid'])

    def test_invalid_geometry_never_enables_recovery(self):
        for field, value in [('documentTop', 1), ('viewportTop', 200), ('width', True), ('height', 401), ('extra', 1), ('label', '没有更多了')]:
            with self.subTest(field=field):
                self.fixture();self.f.batches[1]['frontierLoadingRegion'][field]=value;self.failure('invalid_frontier_loading_geometry')

    def test_request_scope_distance_and_geometry_are_exact(self):
        for field, value in [('upPixels', 80), ('shopName', 'OTHER SHOP'), ('readCoverageBottom', 999), ('viewportWidth', 123), ('extra', True)]:
            with self.subTest(field=field):
                self.fixture();self.f.batches[2]['scrollEvidence']['frontierRecoveryRequest'][field]=value;self.failure('frontier_recovery_request_mismatch')

    def test_receipt_needs_real_exit_and_native_settle_then_return(self):
        for mutation in ('not_outside', 'not_returned', 'too_fast', 'too_long', 'bool_frames', 'extra', 'other_geometry'):
            with self.subTest(mutation=mutation):
                self.fixture();r=self.f.batches[2]['scrollEvidence']['scrollReceipt']['frontierRecovery']
                if mutation=='not_outside':r['loadingOutside']=geometry(450)
                elif mutation=='not_returned':r['loadingReturned']=geometry(0)
                elif mutation=='too_fast':r.update(settleFrames=1,settleMs=32)
                elif mutation=='too_long':r['settleMs']=3001
                elif mutation=='bool_frames':r['settleFrames']=True
                elif mutation=='extra':r['extra']=1
                else:r['loadingBefore']['documentTop']+=3
                self.failure('invalid_scroll_receipt')

    def test_same_frontier_cannot_reenter_twice_or_rewrite_v1(self):
        self.fixture(append=False,end=False)
        fourth=copy.deepcopy(self.f.batches[-1]);fourth.update(batch=4,at='2026-10-05T01:03:00.000Z',noProgressReads=2)
        self.f.batches.append(fourth);self.refresh(end=False);self.failure('frontier_recovery_policy_mismatch')
        self.fixture();self.f.snap['collectionEvidence']['frontierRecoveryPolicy']=legacy.RECOVERY_POLICY;self.failure('frontier_recovery_policy_mismatch')


if __name__ == '__main__':
    unittest.main()
