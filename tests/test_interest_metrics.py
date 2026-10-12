import unittest

from pdd_monitor.interest_metrics import interest_fields


class InterestMetricsTests(unittest.TestCase):
    def test_exact_labels_preserve_raw_and_sales_are_not_used(self):
        for raw, count in (('123人想拼',123),('想拼123人',123),('已有 1,234 人想拼',1234),('0人想拼',0),('想拼人数：9人',9),('5人正在想拼',5)):
            with self.subTest(raw=raw):
                result=interest_fields({'wantPinRaw':raw,'salesRaw':'已拼99件'})
                self.assertEqual((result['want_pin_raw'],result['want_pin_value'],result['want_pin_unit'],result['want_pin_precision']),(raw,count,'人','exact_display'))

    def test_missing_is_not_zero_and_sales_title_store_totals_never_substitute(self):
        for original in ({},{'salesRaw':'已拼88件'},{'title':'123人想拼','rawText':'123人想拼\n券后3.9'},
                         {'title':'123人想拼\n限定款','rawText':'123人想拼\n限定款\n券后¥2\n已拼0件'},
                         {'rawText':'本店已有123人想拼\n已抢8件'},{'rawText':'100人想拼爆款\n售价9元'}):
            with self.subTest(original=original):
                result=interest_fields(original)
                self.assertIsNone(result['want_pin_value'])
                self.assertEqual(result['want_pin_precision'],'missing')

    def test_explicit_approximate_and_unsafe_labels_remain_unknown(self):
        for raw in ('1万+人想拼','超过100人想拼','123想拼','想拼88件','9007199254740992人想拼','1,23人想拼'):
            with self.subTest(raw=raw):
                result=interest_fields({'displayTipRaw':raw})
                self.assertEqual(result['want_pin_raw'],raw)
                self.assertIsNone(result['want_pin_value'])
                self.assertEqual(result['want_pin_precision'],'display_not_exact')

    def test_same_label_deduplicates_but_conflicts_cannot_sort_as_exact(self):
        self.assertEqual(interest_fields({'wantPinRaw':'9人想拼','displayTipRaw':'9人想拼','rawText':'9人想拼'})['want_pin_value'],9)
        result=interest_fields({'wantPinRaw':'9人想拼','displayTipRaw':'12人想拼'})
        self.assertIsNone(result['want_pin_value'])
        self.assertEqual(result['want_pin_precision'],'conflicting_display')

    def test_standalone_legacy_label_is_preserved_without_modifying_source(self):
        original={'title':'测试立牌','rawText':'测试立牌\n券后3.9\n11人想拼'}
        before=dict(original)
        result=interest_fields(original)
        self.assertEqual(result['want_pin_value'],11)
        self.assertEqual(result['want_pin_source'],'card_raw_line')
        self.assertEqual(original,before)


if __name__ == '__main__': unittest.main()
