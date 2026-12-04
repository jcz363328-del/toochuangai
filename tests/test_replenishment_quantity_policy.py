import unittest

from Department.内容生产工厂.tiktok_purchase_recommendation import normalize_params, recommend_purchase
from shared_modules.replenishment_quantity import round_recommended_quantity


class RecommendationQuantityPolicyTests(unittest.TestCase):
    def test_quantity_boundaries(self):
        for demand, expected in [(-1, 0), (0, 0), (0.1, 100), (50, 100), (99, 100),
                (100, 100), (100.01, 150), (127, 150), (150, 150), (151, 200),
                (201, 250), (249, 250), (6001, 6050), (6501, 6550)]:
            with self.subTest(demand=demand):
                self.assertEqual(expected, round_recommended_quantity(demand))

    def test_tiktok_and_walmart_round_final_demand_and_recompute_coverage(self):
        params = normalize_params({'target_a': 65, 'trigger_a': 65, 'trend_enabled': False})
        for gap, expected in [(70, 100), (83, 100), (100, 100), (100.1, 150),
                (127, 150), (150, 150), (201, 250)]:
            with self.subTest(gap=gap):
                supply = 650-gap
                quantity, days, note = recommend_purchase(
                    {'分类': 'A', '日均销量': 10, '总库存': supply, '采购在途': 0}, [], params)
                self.assertEqual(expected, quantity)
                self.assertEqual(round((supply+expected)/10, 1), days)
                self.assertIn('100件起订、50件倍数', note)

    def test_no_demand_or_blocked_rows_stay_zero(self):
        params = normalize_params({'trend_enabled': False})
        for overrides in [{'总库存': 650}, {'总库存': 600}, {'备注': '不用下单'},
                          {'清货灰色标记': True}, {'日均销量': 0}]:
            with self.subTest(overrides=overrides):
                row = {'分类': 'A', '日均销量': 10, '总库存': 100, **overrides}
                self.assertEqual(0, recommend_purchase(row, [], params)[0])

    def test_manual_and_purchase_confirmation_quantities_remain_unrestricted(self):
        from daily_replenishment_operation import _coerce_order_quantity
        for quantity in [1, 50, 83, 127]:
            with self.subTest(quantity=quantity):
                self.assertEqual(quantity, _coerce_order_quantity(quantity))
                self.assertEqual(quantity, _coerce_order_quantity(quantity, allow_zero=False))


if __name__ == '__main__':
    unittest.main()
