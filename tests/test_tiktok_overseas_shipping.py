import tempfile
import unittest
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from flask import Flask
from openpyxl import load_workbook

import daily_replenishment_tiktok as tk
from Department.内容生产工厂 import tiktok_overseas_shipping as shipping


def dataset():
    def query(sql):
        if ":core" in sql:
            return [("测试", 81, "B", "SKU-1", 50, 10, 5, 9, 8, 6, 0, 0.5)]
        if ":site_sales_inventory" in sql:
            return [
                ("SKU-1", "本地仓", 0, 50, 6, 81, 0, 0),
                ("SKU-1", "美东", 21, 5, 5, 81, 14, 7),
                ("SKU-1", "美西", 4, 5, None, 81, 0, 0),
                ("SKU-1", "FBT-US", 8, 0, 9, 81, 7, 0),
                ("SKU-1", "FBT-UK", 16, 8, 0, 81, 14, 0),
                ("SKU-1", None, 20, None, None, None, 21, 0),
            ]
        if ":warehouse_age" in sql:
            return [("SKU-1", 81, "美东", "001-030", 3, 0), ("SKU-1", 81, "美东", "091-120", 2, 2)]
        if ":notes" in sql:
            return [("SKU-1", date(2026, 12, 1), "保留备注")]
        return []

    return tk.generate_tiktok_dataset(query_executor=query)


class OverseasShippingTests(unittest.TestCase):
    def test_warehouse_ranges_and_rounding(self):
        settings = tk._settings(overrides={"recent_days": 4})
        sql = shipping.site_sql(settings)
        today = settings["as_of_date"]
        for age in (1, 2, 4, 16):
            self.assertIn(str(today - timedelta(days=age)), sql)
        self.assertIn("LEFT(DanHao,2)<>'57'", sql)
        data = dataset()
        sheet = data["sheets"][shipping.SHEET]
        self.assertEqual(18, len(set(sheet["columns"])))
        self.assertEqual(["美东", "美西", "FBT-US", "FBT-UK", "全国美"], [row[0] for row in sheet["rows"]])
        east, west, fbt, uk, total = sheet["rows"]
        self.assertEqual([5, 5, 50, 6, 14, 2, 3, 5, 0, 5], east[4:14])
        self.assertEqual([.5, "[26-12-01]保留备注", 50, 2], east[14:])
        self.assertEqual([999, 999], west[10:12])
        self.assertEqual([0, 9], fbt[10:12])
        self.assertEqual([10, 14, 50, 6, 21, 3, 3, 8, 0, 8], total[4:14])
        self.assertEqual(7, sheet["details"]["4"]["samples"])
        self.assertEqual("001-030：3\n091-120：2", sheet["details"]["0"]["age"])
        self.assertIn(["SKU-1", "美东", 21, 5, 5], data["sheets"]["站点销量库存"]["rows"])
        self.assertEqual(0, shipping.coverage(0, 0))

    def test_roundtrip_and_scope_shared_snapshot(self):
        data = dataset()
        with tempfile.TemporaryDirectory() as folder, Flask(__name__).app_context():
            path = tk.save_tiktok_workbook(data, Path(folder) / "test.xlsx")
            payload = tk.load_snapshot(path)
            self.assertEqual(list(tk.SHEET_ORDER), list(payload["sheets"]))
            sheet = payload["sheets"][shipping.SHEET]
            fresh = tk._sheet_payload(data)["sheets"][shipping.SHEET]
            for key in ("columns", "rows", "details"):
                self.assertEqual(fresh[key], sheet[key])
            self.assertEqual(35, payload["generation"]["ship_days"])
            self.assertEqual(45, payload["generation"]["order_days"])
        sheet["rows"][0][2] = 83
        sheet["rows"][1][3] = "OTHER"
        filtered = tk._scope_payload(payload, {"read_stores": {"81"}, "visible_skus": {"SKU-1"}})
        scoped = filtered["sheets"][shipping.SHEET]
        self.assertEqual(["FBT-US", "FBT-UK", "全国美"], [row[0] for row in scoped["rows"]])
        self.assertEqual({"2": {"samples": 7, "age": ""}}, scoped["details"])
        self.assertEqual(5, len(sheet["rows"]))

    def test_scoped_queries_filter_store_and_sku(self):
        access = {"read_stores": {"81"}}
        with patch.object(tk, "get_store_permissions", return_value=access), \
                patch.object(tk, "_visible_tiktok_skus", return_value={"A"}):
            rows = [("A", "美东", 7, 1, 0, 81, 4, 1), ("A", "美西", 7, 1, 0, 82, 4, 1),
                    ("B", "美东", 1, 1, 0, 81, 4, 1)]
            execute, _ = tk.scoped_query_executor("测试", query_executor=lambda _: rows)
            self.assertEqual(rows[:1], execute(shipping.site_sql(tk._settings())))
            rows = [("A", 81, "美东", "001-030", 3, 0), ("A", 82, "美西", "001-030", 4, 1)]
            self.assertEqual(rows[:1], execute(shipping.AGE_SQL))

    def test_export_uses_snapshot_not_request_and_validates_stores(self):
        rows = dataset()["sheets"][shipping.SHEET]["rows"]
        items = [{"store": "81", "warehouse": name, "sku": "SKU-1", "quantity": 10, "note": "伪造"}
                 for name in ("美东", "美西")]
        name, data = shipping.export_templates(rows, items, {"81"})
        self.assertTrue(name.endswith(".zip"))
        with ZipFile(data) as archive:
            self.assertEqual(["美东，10个.xlsx", "美西，10个.xlsx"], archive.namelist())
            book = load_workbook(BytesIO(archive.read(archive.namelist()[0])))
            headers, record = list(book.active.values)
            self.assertEqual(shipping.TEMPLATE_HEADERS, list(headers))
            self.assertEqual(("SKU-1", "SKU-1", 10, "[26-12-01]保留备注"), (record[0], record[3], record[5], record[15]))
            book.close()
        for bad in [dict(store="82"), dict(warehouse="全国美"), dict(sku="OTHER"),
                    dict(quantity=-1), dict(quantity=True), dict(quantity=1.5)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                shipping.export_templates(rows, [{**items[0], **bad}], {"81"})
        with self.assertRaises(ValueError):
            shipping.export_templates(rows, items, {"82"})

    def test_template_endpoint_permissions_and_stale_drafts(self):
        app = Flask(__name__)
        payload = tk._sheet_payload(dataset())
        access = {"read_stores": {"81"}, "write_stores": {"81"}, "visible_skus": {"SKU-1"}, "can_write": True}
        body = {"generated_at": payload["generation"]["generated_at"],
                "items": [{"store": 81, "sku": "SKU-1", "warehouse": "美东", "quantity": 5}]}
        with patch.object(tk, "_current_user_name", return_value="测试"), \
                patch.object(tk, "scoped_query_executor", return_value=(None, access)), \
                patch.object(tk, "_resolve_snapshot_for_user", return_value=(Path("sample.xlsx"), True)), \
                patch.object(tk, "load_snapshot_cached", return_value=payload):
            with app.test_request_context(method="POST", json=body):
                response = tk.overseas_templates.__wrapped__()
                self.assertEqual(200, response.status_code)
                self.assertIn(".xlsx", response.headers["Content-Disposition"])
                response.close()
            with app.test_request_context(method="POST", json=dict(body, generated_at="old")):
                self.assertEqual(409, tk.overseas_templates.__wrapped__()[1])
            access["can_write"] = False
            with app.test_request_context(method="POST", json=body):
                self.assertEqual(403, tk.overseas_templates.__wrapped__()[1])
