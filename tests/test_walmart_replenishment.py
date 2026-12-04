import unittest
from datetime import date, timedelta
from unittest.mock import patch

from flask import Flask

from Department.运营部 import walmart_replenishment as walmart
from Department.内容生产工厂 import tiktok_purchase_recommendation as tiktok_rules


class WalmartReplenishmentTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.add_url_rule("/data", view_func=walmart.preview.__wrapped__, methods=["GET", "POST"])
        self.client = self.app.test_client()
        self.operators = ["测试运营"]
        self.product_marks = [("mark-ocean", "WM-A"), ("mark-expedite", "WM-A")]
        self.inventory = [("WM-A", 100.0, 50.0, date.today()), ("WM-B", 100.0, 0.0, date.today())]
        self.sales_history = [("WM-A", date.today() - timedelta(days=i), 10) for i in range(7, 0, -1)]
        self.categories = [("WM-A", "D")]
        self.clearance = ["WM-A"]
        self.queries = []
        self.query_patch = patch.object(walmart, "sf_db", side_effect=self.query)
        self.query_patch.start()
        self.addCleanup(self.query_patch.stop)

    def query(self, sql):
        self.queries.append(sql)
        if "walmart_replenishment:product_marks" in sql:
            return self.product_marks
        if "SELECT DISTINCT LTRIM(RTRIM(YunYing))" in sql:
            return self.operators
        if "FROM TK_DingDan" in sql:
            return self.sales_history
        if "FROM v_FenLei" in sql:
            return self.categories
        if "FROM QingHuo" in sql:
            return self.clearance
        if "FROM dbo.Walmart_WFS_KuCun" in sql:
            return self.inventory
        self.fail(f"Unexpected query: {sql}")

    def test_workspace_uses_inventory_store_operator_and_keeps_all_marks(self):
        response = self.client.get("/data")
        self.assertEqual(200, response.status_code)
        data = response.get_json()
        main = data["sheets"]["日常补货"]
        self.assertEqual(["601"], data["stores"])
        self.assertEqual(["测试运营", "601"], main["rows"][0][:2])
        self.assertEqual("测试运营", main["rows"][1][0])
        self.assertEqual(["mark-clearance", "mark-expedite", "mark-ocean"], main["styles"]["0"]["3"])
        self.assertIsNone(main["rows"][1][6])
        self.assertIsNone(main["rows"][1][9])
        self.assertEqual(0, main["rows"][0][9])  # Clearance still blocks purchasing.
        operator_query = next(sql for sql in self.queries if "YunYing" in sql)
        self.assertIn("Dian=601", operator_query)
        self.assertIn("BuMen=N'沃尔玛'", operator_query)

    def test_unassigned_operator_is_explicit(self):
        self.operators = []
        main = self.client.get("/data").get_json()["sheets"]["日常补货"]
        self.assertEqual("未分配", main["rows"][0][0])

    def test_operator_names_are_deduplicated(self):
        self.operators = ["测试运营", " 测试运营 "]
        main = self.client.get("/data").get_json()["sheets"]["日常补货"]
        self.assertEqual("测试运营", main["rows"][0][0])

    def test_manual_preview_does_not_load_workspace_metadata(self):
        response = self.client.post("/data", json={"sales": {"WM-B": 10}})
        self.assertEqual(200, response.status_code)
        row = response.get_json()["rows"][1]
        self.assertEqual(10, row["effective_daily"])
        self.assertGreater(row["quantity"], 0)
        self.assertFalse(any("YunYing" in sql or "product_marks" in sql for sql in self.queries))

    def test_wfs_sellable_stock_and_inbound_are_counted_once(self):
        self.inventory = [("WM-B", 100.0, 50.0, date.today())]
        self.categories = [("WM-B", "D")]
        self.sales_history = [("WM-B", date.today() - timedelta(days=i), 10) for i in range(7, 0, -1)]
        self.clearance = []
        data = self.client.get('/data').get_json()
        main = data['sheets']['日常补货']
        self.assertEqual([100, 50, 10, 10, 15], main['rows'][0][4:9])
        self.assertIn('不含在途', main['header_comments']['4'])
        self.assertEqual('沃尔玛WFS库存', data['generation']['inventory_source'])
        preview = self.client.post('/data', json={}).get_json()['rows'][0]
        self.assertEqual((100, 50), (preview['stock'], preview['transit']))
        self.assertEqual(preview['quantity'], main['rows'][0][9])
        self.assertFalse(any('v_KuCun1' in sql for sql in self.queries))

    def test_classifications_include_walmart_order_store(self):
        self.categories = [("WM-A", " D "), ("WM-B", " C ")]
        main = self.client.get("/data").get_json()["sheets"]["日常补货"]
        self.assertEqual(["D", "C"], [row[2] for row in main["rows"]])
        category_query = next(sql for sql in self.queries if "FROM v_FenLei" in sql)
        self.assertIn("f.Dian IN (601, 602)", category_query)
        self.assertNotIn("v_PinPaiDianPu", category_query)

    def test_d_recommendations_match_tiktok_at_purchase_boundaries(self):
        cases = [
            # name, daily history, stock, transit, clearance, expected quantity
            ("normal purchase tier", [10] * 7, 100, 0, False, 350),
            ("at 38 days and 70 units", [10] * 7, 280, 100, False, 100),
            ("above 38 days", [10] * 7, 281, 100, False, 0),
            ("below minimum daily sales", [2.9] * 7, 0, 0, False, 0),
            ("exact minimum sales and gap", [3] * 7, 65, 0, False, 100),
            ("gap below 70", [3] * 7, 66, 0, False, 0),
            ("clearance", [10] * 7, 0, 0, True, 0),
            ("no sales", [0] * 7, 0, 0, False, 0),
            ("rising sales", [10] * 4 + [20] * 3, 100, 0, False, 800),
            ("falling sales", [10] * 4 + [2] * 3, 100, 0, False, 100),
        ]
        for name, quantities, stock, transit, clearance, expected_qty in cases:
            with self.subTest(name=name):
                self.inventory = [("WM-B", stock, transit, date.today())]
                self.categories = [("WM-B", "D")]
                self.clearance = ["WM-B"] if clearance else []
                history = [(date.today() - timedelta(days=7-i), qty) for i, qty in enumerate(quantities)]
                self.sales_history = [("WM-B", day, qty) for day, qty in history]
                expected = tiktok_rules.recommend_purchase(
                    {"分类": "D", "总库存": stock, "采购在途": transit, "清货灰色标记": clearance},
                    history, tiktok_rules.normalize_params(),
                )
                self.assertEqual(expected_qty, expected[0])
                workspace = self.client.get("/data").get_json()["sheets"]["日常补货"]
                actual = workspace["rows"][0]
                self.assertEqual(expected[:2], (actual[9], actual[10]))
                self.assertEqual(expected[2], workspace["comments"]["0"]["9"])
                preview = self.client.post("/data", json={}).get_json()["rows"][0]
                self.assertEqual(expected, (preview["quantity"], preview["days"], preview["note"]))

    def test_pages_and_calculation_follow_shared_tiktok_defaults(self):
        with patch.dict(tiktok_rules.DEFAULT_PARAMS, {"target_d": 50, "trigger_d": 43}):
            with self.app.test_request_context("/?embedded=1"):
                for view in (walmart.page, walmart.inputs):
                    with patch.object(walmart, "render_template", return_value="") as render:
                        view.__wrapped__()
                        self.assertEqual(50, render.call_args.kwargs["purchase_defaults"]["target_d"])
            result = self.client.post("/data", json={"sales": {"WM-B": 10}}).get_json()
            self.assertEqual(50, result["purchase_parameters"]["target_d"])
            self.assertEqual(43, result["purchase_parameters"]["trigger_d"])
            self.assertEqual(result["purchase_parameters"]["target_u"], result["rows"][1]["days"])
            workspace = self.client.get("/data").get_json()
            self.assertEqual(result["purchase_parameters"], workspace["generation"]["purchase_parameters"])


if __name__ == "__main__":
    unittest.main()
