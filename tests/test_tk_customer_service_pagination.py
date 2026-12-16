from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from flask import Flask, jsonify, request

from Department.内容生产工厂 import tk_customer_service_routes as routes


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = ROOT / "templates" / "内容生产工厂/tk_customer_service.html"


def _load_query_helpers(fake_sf_db):
    filter_sql = routes._tk_customer_service_filter_sql
    fill_tracking = partial(routes.fill_tracking, query=fake_sf_db)
    return {
        "_tk_customer_service_fill_complete_tracking_numbers": fill_tracking,
        "_tk_customer_service_filter_sql": filter_sql,
        "_tk_customer_service_query_rows": partial(
            routes._tk_customer_service_query_rows,
            _tk_customer_service_fill_complete_tracking_numbers=fill_tracking,
            _tk_customer_service_filter_sql=filter_sql,
            datetime=datetime,
            sf_db=fake_sf_db,
        ),
        "_tk_customer_service_query_shops": partial(
            routes._tk_customer_service_query_shops,
            _tk_customer_service_filter_sql=filter_sql,
            sf_db=fake_sf_db,
        ),
    }


def _load_list_endpoint(namespace):
    return partial(routes.api_tk_customer_service_list, **namespace)


def _load_export_row_builder(namespace):
    return partial(routes._tk_customer_service_build_export_rows, **namespace)


class TkCustomerServicePaginationTests(unittest.TestCase):
    def test_complete_tracking_numbers_list_every_tracking_for_the_order(self):
        source_rows = [
            ("ORDER-1", "SKU-A", "TRACK-1"),
            ("ORDER-1", "SKU-A", "TRACK-2"),
            ("ORDER-1", "SKU-B", "TRACK-OTHER-SKU"),
            ("ORDER-2", "SOURCE-SKU", "TRACK-FALLBACK-1"),
            ("ORDER-2", "SOURCE-SKU", "TRACK-FALLBACK-2"),
            ("ORDER-2", "SOURCE-SKU", "track-fallback-2"),
        ]
        helpers = _load_query_helpers(lambda _sql: [(*r, 83) for r in source_rows])
        items = [
            {
                "FaYangDingDanHao": "order-1",
                "SKU": "sku-a", "dian": "83",
                "GenZongHao": "TRACK-2",
            },
            {
                "FaYangDingDanHao": "ORDER-2",
                "SKU": "DIFFERENT-SKU", "dian": "83",
                "GenZongHao": "",
            },
        ]

        helpers["_tk_customer_service_fill_complete_tracking_numbers"](items)

        self.assertEqual(
            items[0]["GenZongHao"],
            "TRACK-1 / TRACK-2 / TRACK-OTHER-SKU",
        )
        self.assertEqual(
            items[1]["GenZongHao"],
            "TRACK-FALLBACK-1 / TRACK-FALLBACK-2",
        )

    def test_list_query_pages_at_database_layer_in_fixed_batches(self):
        captured = []

        def fake_sf_db(sql):
            captured.append(sql)
            return []

        helpers = _load_query_helpers(fake_sf_db)
        helpers["_tk_customer_service_query_rows"](
            "2026-07-01",
            "2026-07-29",
            page=2,
        )

        sql = captured[-1]
        self.assertIn("FROM TK_WangHong_HeZuo hz", sql)
        self.assertIn("OFFSET 100 ROWS FETCH NEXT 100 ROWS ONLY", sql)
        self.assertNotIn("TK_DingDan_shouhou", sql)
        self.assertEqual(len(captured), 1)

    def test_export_query_stays_unpaged(self):
        captured = []

        def fake_sf_db(sql):
            captured.append(sql)
            return []

        helpers = _load_query_helpers(fake_sf_db)
        helpers["_tk_customer_service_query_rows"](
            "2026-07-01",
            "2026-07-29",
        )

        sql = captured[-1]
        self.assertNotIn("OFFSET", sql)
        self.assertNotIn("FETCH NEXT", sql)
        self.assertIn("FROM TK_WangHong_HeZuo hz", sql)

    def test_export_keeps_invalid_address_rows_in_primary_sheet(self):
        def fake_parse(raw_address):
            return {"receiver": "" if raw_address == "bad" else "Alice"}

        def fake_prepare(raw_address, _parsed):
            return {
                "receiver": "" if raw_address == "bad" else "Alice",
                "address1": "" if raw_address == "bad" else "1 Main St",
                "city": "" if raw_address == "bad" else "Boston",
                "state": "MA",
                "country": "US",
                "zipcode": "" if raw_address == "bad" else "02108",
                "phone": "0000000000",
            }

        def fake_validate(raw_address, _parsed, _order_no):
            return ["未识别地址"] if raw_address == "bad" else []

        build_rows = _load_export_row_builder({
            "_tk_parse_wanghong_address": fake_parse,
            "_tk_prepare_export_contact_fields": fake_prepare,
            "_tk_validate_export_address": fake_validate,
        })
        items = [
            {"FaYangDingDanHao": "ORDER-1", "SKU": "SKU-1", "wanghongdizhi": "good"},
            {"FaYangDingDanHao": "ORDER-2", "SKU": "SKU-2", "wanghongdizhi": "bad"},
        ]

        export_rows, error_rows = build_rows(items)

        self.assertEqual(len(export_rows), 2)
        self.assertEqual([row["*订单号"] for row in export_rows], ["ORDER-1", "ORDER-2"])
        self.assertEqual(len(error_rows), 1)
        self.assertEqual(error_rows[0]["订单号"], "ORDER-2")

    def test_tracking_fallback_accepts_multi_package_orders(self):
        captured = []

        def fake_sf_db(sql):
            captured.append(sql)
            if "TK_DingDan_shouhou" in sql:
                return [
                    ("SAME", "converted", "A1", 83, None, "", 0, 0),
                    ("SAME", "sku", "B1", 84, None, "店铺84备注", 0, 0),
                    ("SAME", None, "A2", 83, "2026-07-28 12:00:00", None, 1, 0),
                    ("SAME", "sku", "UNKNOWN", None, None, "无店铺", 0, 0),
                ]
            return [("sku", "", 83, 1, "A", None, "SAME"), ("sku", "", 84, 2, "B", None, "SAME")]

        rows = _load_query_helpers(fake_sf_db)["_tk_customer_service_query_rows"](
            "2026-07-01", "2026-07-29", page=1)
        self.assertEqual(len(captured), 2)
        self.assertIn("OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY", captured[0])
        self.assertIn("sh.DanHao IN (N'SAME')", captured[1])
        self.assertEqual([r["GenZongHao"] for r in rows], ["A1 / A2", "B1"])
        self.assertEqual(rows[0]["fahuoshijian"], "2026-07-28 12:00:00")
        self.assertNotIn("店铺84备注", rows[0]["kefubeizhu"])
        self.assertEqual(rows[1]["kefubeizhu"], "店铺84备注")

    def test_date_filter_is_sargable_and_escapes_values(self):
        helpers = _load_query_helpers(lambda _sql: [])
        where_sql = helpers["_tk_customer_service_filter_sql"](
            "2026-07-01",
            "2026-07-29",
            shop_names=["A'店"],
        )

        self.assertIn("hz.DaoRuShiJian >=", where_sql)
        self.assertIn("hz.DaoRuShiJian <", where_sql)
        self.assertNotIn("CAST(hz.DaoRuShiJian AS date)", where_sql)
        self.assertIn("'A''店'", where_sql)

    def test_shop_lookup_uses_a_distinct_shop_query(self):
        captured = []

        def fake_sf_db(sql):
            captured.append(sql)
            return ["A店", "B店"]

        helpers = _load_query_helpers(fake_sf_db)
        shops = helpers["_tk_customer_service_query_shops"](
            "2026-07-01",
            "2026-07-29",
        )

        self.assertEqual(shops, ["A店", "B店"])
        self.assertEqual(len(captured), 1)
        self.assertIn("SELECT DISTINCT", captured[0])
        self.assertNotIn("TK_DingDan_shouhou", captured[0])

    def test_global_order_matching_preserves_scopes_and_business_filters(self):
        sql = routes._tk_customer_service_filter_sql(
            "2026-12-16", "2026-12-01", ["81"], ["张三"], ["ORD01", "A'B"])
        self.assertNotIn("DaoRuShiJian", sql)
        self.assertNotIn("2026-12", sql)
        for fragment in ["'81'", "'张三'", "N'ORD01'", "N'A''B'", " OR ", "'TKWS'", "'57'"]:
            self.assertIn(fragment, sql)
        normal = routes._tk_customer_service_filter_sql(
            "2026-01-01", "2026-01-02", order_nos=[" ", ""])
        self.assertIn("hz.DaoRuShiJian >=", normal)

    def test_list_and_shops_search_all_dates_with_multiple_order_numbers(self):
        app = Flask(__name__)
        statements = []

        def query(sql):
            statements.append(sql)
            if "COUNT(1)" in sql:
                return [104]
            return []

        helpers = _load_query_helpers(query)
        common = dict(request=request, jsonify=jsonify, datetime=datetime, timedelta=timedelta)
        with app.test_request_context('/?start_date=invalid&order_no=ABC，XYZ&order_nos=ABC&page=2'):
            listing = routes.api_tk_customer_service_list(
                **common,
                _TK_CUSTOMER_SERVICE_PAGE_SIZE=100,
                _tk_parse_shop_names_from_request=lambda: [],
                _tk_parse_importers_from_request=lambda: [],
                _tk_parse_order_nos_from_request=partial(routes._tk_parse_order_nos_from_request, request=request),
                _tk_customer_service_query_total=partial(
                    routes._tk_customer_service_query_total,
                    sf_db=query, _tk_customer_service_filter_sql=routes._tk_customer_service_filter_sql),
                _tk_customer_service_query_rows=helpers["_tk_customer_service_query_rows"])
            self.assertEqual(listing.get_json()["page"], 2)
            self.assertTrue(routes.api_tk_customer_service_shops(
                **common, _tk_customer_service_query_shops=helpers["_tk_customer_service_query_shops"]
            ).get_json()["success"])
        self.assertEqual(len(statements), 3)
        for sql in statements:
            self.assertNotIn("hz.DaoRuShiJian >=", sql)
            self.assertIn("N'ABC'", sql)
            self.assertIn("N'XYZ'", sql)
        with app.test_request_context('/?start_date=invalid&order_nos=,，'):
            self.assertEqual(routes.api_tk_customer_service_shops(
                **common, _tk_customer_service_query_shops=helpers["_tk_customer_service_query_shops"]
            )[1], 400)

    def test_frontend_sends_page_and_renders_pagination(self):
        template = TEMPLATE_PATH.read_text(encoding="utf-8")

        self.assertIn("const PAGE_SIZE = 100;", template)
        self.assertIn("params.set('page'", template)
        self.assertIn('id="paginationMeta"', template)
        self.assertIn('id="pageNumbers"', template)
        self.assertIn("function goToPage(page)", template)

    def test_list_endpoint_returns_and_clamps_pagination_metadata(self):
        flask_app = Flask(__name__)
        captured = {}

        def fake_rows(*_args, **kwargs):
            captured.update(kwargs)
            return [{"ID": 201}]

        endpoint = _load_list_endpoint(
            {
                "datetime": datetime,
                "timedelta": timedelta,
                "request": request,
                "jsonify": jsonify,
                "_TK_CUSTOMER_SERVICE_PAGE_SIZE": 100,
                "_tk_parse_shop_names_from_request": lambda: [],
                "_tk_parse_importers_from_request": lambda: [],
                "_tk_parse_order_nos_from_request": lambda: [],
                "_tk_customer_service_query_total": lambda *_args: 201,
                "_tk_customer_service_query_rows": fake_rows,
            }
        )

        with flask_app.test_request_context(
            "/api/tk_customer_service/list"
            "?start_date=2026-07-01&end_date=2026-07-29&page=99"
        ):
            payload = endpoint().get_json()

        self.assertTrue(payload["success"])
        self.assertEqual(payload["page"], 3)
        self.assertEqual(payload["page_size"], 100)
        self.assertEqual(payload["total"], 201)
        self.assertEqual(payload["total_pages"], 3)
        self.assertEqual(captured["page"], 3)
        self.assertEqual(captured["page_size"], 100)


if __name__ == "__main__":
    unittest.main()
