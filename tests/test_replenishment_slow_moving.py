import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import Mock, patch

from flask import Flask

from Department.内容生产工厂 import daily_replenishment_tiktok as tk
from Department.运营部 import daily_replenishment_operation as amazon
from Department.运营部 import replenishment_slow_moving as slow


DAY = date(2026, 12, 27)


def stock(store, sku, inventory, yesterday, today):
    return (DAY, "测试运营", "店名", "B", "测试品名", store, sku, inventory,
            *([None] * (slow.WINDOW - 2)), yesterday, today)


class SlowMovingTests(unittest.TestCase):
    def test_report_keeps_full_denominator_and_separates_shops(self):
        query = Mock(side_effect=[[
            stock(1, "same", Decimal("120"), None, Decimal("20.10")),
            stock(1, "normal", 200, 0, 0),
            stock(1, "cleared", 80, 90, 0),
            stock(1, "missing", None, 10, None),
            stock(2, "same", 300, 0, 270),
            stock(3, "normal", 100, 0, 0),
            stock(9, "forbidden", 900, 10, 90),
        ], [
            (1, DAY, 18.7, 8.1, 2.31),
            (1, date(2026, 12, 26), 18.5, 8.0, 2.31),
            (2, DAY, 12, 0, 0),
            (9, DAY, 7, 1, 7),
        ]])
        result = slow.get_slow_moving("amazon", {"1", "2", "3"}, query_executor=query)
        self.assertIn("Dian IN (1,2,3)", query.call_args.args[0])
        self.assertEqual(["2026-12-14", "2026-12-27"], [result["dates"][0], result["dates"][-1]])
        self.assertIn("dbo.[每天的存销比]", query.call_args.args[0])
        self.assertEqual([("1", "same"), ("1", "normal"), ("1", "cleared"), ("2", "same"), ("3", "normal")],
                         [(r["store"], r["sku"]) for r in result["items"]])
        self.assertIsNone(result["items"][0]["trend"][-2])
        self.assertEqual([0, 270], result["items"][3]["trend"][-2:])
        first, second, third = result["stores"]
        self.assertEqual((400, 3, 1), (first["inventory"], first["total"], first["slow_count"]))
        self.assertEqual([100, 20.1], first["trend"][-2:])
        self.assertEqual(270, second["trend"][-1])
        self.assertEqual(0, third["slow_count"])
        self.assertEqual((187000, 81000, 2.31), (first["average"], first["cost"], first["ratio"]))
        self.assertEqual(185000, first["ratio_history"][-2]["average"])
        self.assertIsNone(first["ratio_history"][0])
        self.assertIsNone(second["ratio"])
        self.assertNotIn("ratio", third)

    def test_missing_daily_ratio_does_not_block_stock(self):
        query = Mock(side_effect=[[stock(1, "test", 50, 10, 20)], RuntimeError("ratio unavailable")])
        with self.assertLogs(slow.__name__, level="ERROR"):
            data = slow.get_slow_moving("amazon", {"1"}, query_executor=query)
        self.assertTrue(data["ratio_unavailable"])
        self.assertEqual(20, data["stores"][0]["trend"][-1])

    def test_sku_ratios_use_platform_functions_for_same_inventory_window(self):
        for platform, suffix in (("amazon", ""), ("tiktok", "_TK")):
            query = Mock(side_effect=[[DAY], [(2, "same", 150, 30), (2, "none", 100, None), (9, "same", 9, 8)]])
            data = slow.get_item_ratios(platform, {"2"}, query_executor=query)
            self.assertEqual({"date": "2026-12-27", "ratios": [["2", "same", 150, 30], ["2", "none", 100, None]]}, data)
            sql = query.call_args.args[0]
            for name in ("get_ave_KuCun", "get_XiaoShouChengBen"):
                self.assertIn(f"dbo.{name}{suffix}('20261128','20261227')", sql)
            self.assertIn(f"FROM {slow.TABLES[platform]}", sql)
            self.assertIn("HAVING MAX(InStock)=1", sql)
            self.assertEqual(3, sql.count("IN (2)"))

    def test_empty_permissions_do_not_query(self):
        query = Mock(side_effect=AssertionError("unexpected database access"))
        for load in (slow.get_slow_moving, slow.get_sales, slow.get_item_ratios):
            for stores in (set(), {"1) OR 1=1"}):
                load("tiktok", stores, query_executor=query)
        query.assert_not_called()

    def test_sales_use_platform_store_and_inclusive_report_day(self):
        for platform, source in (("amazon", "v_XiaoShouLiang"), ("tiktok", "TK_DingDan")):
            query = Mock(side_effect=[[DAY], [(2, "same", 5, 7), (9, "same", 600, 700)]])
            result = slow.get_sales(platform, {"2"}, query_executor=query)
            self.assertEqual({"date": "2026-12-27", "sales": [["2", "same", 5, 7]]}, result)
            sql = query.call_args.args[0]
            for part in [source, "sales.Dian IN (2)", "20261221", "20261128", "20261228", "slow.Dian=sales.Dian"]:
                self.assertIn(part, sql)

    def test_blueprints_authorize_both_reads_and_ignore_client_store_or_platform(self):
        app = Flask(__name__)
        app.secret_key = "slow-moving-test"
        app.register_blueprint(amazon.daily_replenishment_operation_bp)
        app.register_blueprint(tk.daily_replenishment_tiktok_bp)
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(feishu_user_id="fixture", feishu_user_name="测试运营")
        for module, endpoint, platform in (
            (amazon, "operation", "amazon"), (tk, "tiktok", "tiktok"),
        ):
            path = f"/api/ai/daily-replenishment-{endpoint}/slow-moving?store=9&platform=other"
            with patch.object(amazon.permission_manager, "check_user_permission") as permission, \
                    patch.object(module, "get_store_permissions", return_value={"read_stores": {"2"}}) as access, \
                    patch.object(module.base, "sf_db") as query:
                permission.return_value = (False, "test")
                for suffix in ("", "&view=sales", "&view=ratios"):
                    self.assertEqual(403, client.get(path + suffix).status_code)
                    permission.assert_called_with("fixture", module.PERMISSION_NAME)
                access.assert_not_called()
                permission.return_value = (True, "test")
                query.side_effect = [[stock(2, "ok", 100, 0, 50)], []]
                response = client.get(path)
                self.assertEqual(200, response.status_code)
                self.assertEqual(platform, response.json["platform"])
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertIn("FROM " + slow.TABLES[platform], query.call_args_list[0].args[0])
                self.assertIn("Dian IN (2)", query.call_args.args[0])
                query.side_effect = [[DAY], [(2, "ok", 5, 12)]]
                self.assertEqual([["2", "ok", 5, 12]], client.get(path + "&view=sales").json["sales"])
                query.side_effect = [[DAY], [(2, "ok", 5, 12)]]
                self.assertEqual([["2", "ok", 5, 12]], client.get(path + "&view=ratios").json["ratios"])
                self.assertEqual(3, access.call_count)
                query.side_effect = RuntimeError("internal details")
                with self.assertLogs(app.logger, level="ERROR"):
                    response = client.get(path)
                self.assertEqual(503, response.status_code)
                self.assertNotIn("internal details", response.get_data(as_text=True))
