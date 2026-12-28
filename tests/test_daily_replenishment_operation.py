import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import patch

from openpyxl import load_workbook

import app as app_module
import daily_replenishment as base
import daily_replenishment_operation as operation
from tests.test_daily_replenishment import build_sample_dataset
from tests.shipping_reference_fixture import REFERENCE


class DailyReplenishmentOperationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.audit_start = patch.object(operation.purchase_audit, "_start")
        self.audit_finish = patch.object(operation.purchase_audit, "_write_result")
        self.audit_start.start()
        self.audit_finish.start()
        self.addCleanup(self.audit_start.stop)
        self.addCleanup(self.audit_finish.stop)
        navigation = patch.object(operation, 'default_replenishment_platform', return_value='amazon')
        navigation.start()
        self.addCleanup(navigation.stop)
        self.old_dir = app_module.app.config.get("DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR")
        app_module.app.config.update(
            TESTING=True,
            DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR=self.temp_dir.name,
        )
        self.client = app_module.app.test_client()
        with self.client.session_transaction() as session:
            session["feishu_user_id"] = "dev_operation_test_user"
            session["feishu_user_name"] = "测试用户"

    def test_scoping_does_not_copy_hidden_rows_or_unrequested_sheets(self):
        class NoCopy:
            def __deepcopy__(self, memo):
                raise AssertionError("Unauthorized or unrequested data was copied")
        source = {"sheets": {
            base.SHEET_NAME: {"columns": ["SKU", "店铺"],
                              "rows": [["A", 1, {"x": [1]}], ["B", 2, NoCopy()]],
                              "comments": {"0": {"0": "visible"}, "1": NoCopy()},
                              "styles": {"0": {"0": ["visible"]}, "1": NoCopy()}},
            "每日库存": {"rows": [["B", NoCopy()]]},
            "unknown": {"rows": [[NoCopy()]]},
        }}
        access = {"read_stores": {"1"}, "visible_skus": {"A"}}
        result = operation._scope_snapshot_payload(source, access, sheet_names={base.SHEET_NAME})
        self.assertEqual({base.SHEET_NAME}, set(result["sheets"]))
        main = result["sheets"][base.SHEET_NAME]
        self.assertEqual(1, len(main["rows"]))
        main["rows"][0][2]["x"].append(2)
        main["styles"]["0"]["0"].append("changed")
        self.assertEqual([1], source["sheets"][base.SHEET_NAME]["rows"][0][2]["x"])
        self.assertEqual(["visible"], source["sheets"][base.SHEET_NAME]["styles"]["0"]["0"])

    def test_initial_and_lazy_requests_reauthorize_and_reject_old_versions(self):
        payload = {"sheets": {
            base.SHEET_NAME: {"columns": ["SKU", "店铺"], "rows": [["A", 1], ["B", 2]]},
            "每日库存": {"columns": ["SKU", "数量"], "rows": [["A", 10], ["B", 20]]},
        }}
        with app_module.app.app_context():
            path = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(path, payload)
        access = {"read_stores": {"1"}, "write_stores": set(), "visible_skus": {"A"}, "can_write": False}
        url = "/api/ai/daily-replenishment-operation/data"
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")), patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)) as permissions:
            initial = self.client.get(url + "?view=initial")
            self.assertEqual(200, initial.status_code)
            body = initial.get_json()
            self.assertEqual({base.SHEET_NAME}, set(body["sheets"]))
            self.assertIn("每日库存", body["available_sheets"])
            version = body["snapshot"]["client_cache_key"]
            lazy = self.client.get(url, query_string={"sheet": "每日库存", "version": version})
            self.assertEqual([["A", 10]], lazy.get_json()["sheets"]["每日库存"]["rows"])
            self.assertEqual(400, self.client.get(url, query_string={"sheet": "unknown"}).status_code)
            access["read_stores"] = {"2"}
            access["visible_skus"] = {"B"}
            self.assertEqual(409, self.client.get(url, query_string={"sheet": "每日库存", "version": version}).status_code)
            changed = self.client.get(url, query_string={"sheet": "每日库存"})
            self.assertEqual([["B", 20]], changed.get_json()["sheets"]["每日库存"]["rows"])
            self.assertEqual(5, permissions.call_count)
        self.assertEqual(payload["sheets"], operation.load_snapshot(path)["sheets"])

    def test_json_snapshot_roundtrip_without_excel_or_response_metadata(self):
        with app_module.app.app_context():
            path = operation.get_shared_snapshot_path()
            payload = operation._sheet_payload({"main": build_sample_dataset(), "sheets": {}})
            payload["stores"] = ["private response metadata"]
            with patch.object(operation, "load_workbook", side_effect=AssertionError("Excel read")):
                operation.save_json_snapshot(path, payload)
                operation._snapshot_cache.clear()
                restored = operation.load_snapshot_cached(path)
            self.assertEqual(".json", path.suffix)
            self.assertEqual(payload["sheets"], restored["sheets"])
            self.assertNotIn("stores", restored)
            self.assertFalse(path.with_suffix(".xlsx").exists())

    def test_database_decimal_values_roundtrip_as_json_numbers(self):
        main = build_sample_dataset()
        main["rows"][0]["values"][4] = Decimal("123.50")
        dataset = {"main": main, "sheets": {"低毛利率": {
            "columns": ["SKU", "近期销售额", "近期毛利", "毛利率"],
            "rows": [["SKU-A", Decimal("1234.56"), Decimal("78.90"), Decimal("0.0639")]],
        }}}
        path = Path(self.temp_dir.name) / "decimal-snapshot.json"
        payload = operation._sheet_payload(dataset)
        # Also cover nested values written directly by snapshot update routes.
        payload["generation"]["decimal_total"] = Decimal("9007199254740993")
        operation.save_json_snapshot(path, payload)
        restored = operation.load_snapshot(path)
        self.assertEqual(123.5, restored["sheets"][base.SHEET_NAME]["rows"][0][4])
        self.assertEqual(["SKU-A", 1234.56, 78.9, 0.0639], restored["sheets"]["低毛利率"]["rows"][0])
        self.assertEqual(9007199254740993, restored["generation"]["decimal_total"])
        self.assertIsInstance(restored["generation"]["decimal_total"], int)

    def test_concurrent_cold_reads_share_one_parse_without_blocking_other_snapshots(self):
        shared = Path(self.temp_dir.name) / "shared.json"
        other = Path(self.temp_dir.name) / "other.json"
        for path in (shared, other):
            path.write_text('{"sheets":{}}', encoding="utf-8")
        started, release = Event(), Event()
        original = operation.load_snapshot

        def slow_read(path):
            if path == shared:
                started.set()
                self.assertTrue(release.wait(5))
            return original(path)

        with patch.object(operation, "load_snapshot", side_effect=slow_read) as parse, \
                ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(operation.load_snapshot_cached, shared)
            try:
                self.assertTrue(started.wait(2))
                second = pool.submit(operation.load_snapshot_cached, shared)
                self.assertEqual({}, pool.submit(operation.load_snapshot_cached, other).result(2)["sheets"])
            finally:
                release.set()
            first.result()["sheets"]["edited"] = {}
            self.assertEqual({}, second.result()["sheets"])
            self.assertEqual(2, parse.call_count)

    def test_json_snapshot_failed_write_preserves_previous_version(self):
        path = Path(self.temp_dir.name) / "snapshot.json"
        payload = {"sheets": {"main": {"rows": [[1]]}}}
        operation.save_json_snapshot(path, payload)
        before = path.read_bytes()
        with patch.object(operation.os, "replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                operation.save_json_snapshot(path, {"sheets": {}})
        self.assertEqual(before, path.read_bytes())
        self.assertEqual([path], list(path.parent.iterdir()))

    def test_legacy_excel_snapshot_remains_readable_and_new_json_takes_priority(self):
        with app_module.app.app_context():
            path = operation.get_shared_snapshot_path()
            legacy = path.with_suffix(".xlsx")
            operation.save_operation_workbook({"main": build_sample_dataset(), "sheets": {}}, legacy)
            self.assertEqual(legacy, operation.get_shared_today_snapshot())
            payload = operation.load_snapshot(legacy)
            operation.save_json_snapshot(path, payload)
            self.assertEqual(path, operation.get_shared_today_snapshot())
            self.assertEqual(payload["sheets"], operation.load_snapshot(path)["sheets"])

    def test_table_preferences_persist_across_clients_and_are_user_scoped(self):
        url = "/api/ai/daily-replenishment-operation/preferences"
        payload = {"version": 1, "sheets": {"日常补货": {"order": ["SKU", "@status"], "filters": {"SKU": ["A"]}, "hidden": ["工厂"]}}, "quick": "order"}
        self.assertEqual(200, self.request("PUT", url, json=payload).status_code)
        # New browser/client instance reads the on-disk record.
        self.client = app_module.app.test_client()
        with self.client.session_transaction() as session:
            session["feishu_user_id"] = "dev_operation_test_user"
        self.assertEqual(payload, self.request("GET", url).get_json()["preferences"])
        with self.client.session_transaction() as session:
            session["feishu_user_id"] = "dev_another_user"
            session["feishu_user_name"] = "另一用户"
        self.assertIsNone(self.request("GET", url).get_json()["preferences"])
        self.assertEqual(400, self.request("PUT", url, json={"version": 2}).status_code)
        with self.client.session_transaction() as session:
            session["feishu_user_id"] = "dev_operation_test_user"
        self.assertEqual(payload, self.request("GET", url).get_json()["preferences"])

    def test_shipping_reference_is_read_only_scoped_and_country_specific(self):
        self.enterContext(patch.object(operation, 'get_shipping_reference', return_value=REFERENCE))
        url = "/api/ai/daily-replenishment-operation/shipping-reference?sku=A"
        def execute(sql):
            if 'shipping_reference_local' in sql:
                return [500]
            return [("美国", 500, 10), ("英国", 120, 10)]
        access = {"visible_skus": {"A"}, "read_stores": {"1"}, "write_stores": set(), "can_write": False}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")), patch.object(operation, 'scoped_query_executor', return_value=(execute, access)):
            response = self.client.get(url)
            self.assertEqual(200, response.status_code)
            body = response.get_json()
            self.assertEqual(500, body['local_stock'])
            self.assertEqual(('2026-10-10', '2026-12-08', 60),
                             (body['reference_start'], body['reference_end'], body['reference_window_days']))
            self.assertEqual(['美国', '英国'], [r['country'] for r in body['countries']])
            self.assertTrue(all(route['country'] == row['country'] for row in body['countries'] for route in row['routes']))
            self.assertEqual(403, self.client.get(url.replace('sku=A', 'sku=B')).status_code)
            self.assertEqual(405, self.client.post(url).status_code)

    def test_shipping_p90_endpoints_use_shared_reference_and_platform_permissions(self):
        from Department.运营部 import shipping_reference
        for platform in ('daily-replenishment-operation', 'daily-replenishment-tiktok', 'walmart-replenishment'):
            url = '/api/ai/' + platform + '/shipping-p90'
            with self.subTest(platform=platform), \
                    patch.object(app_module.permission_manager, 'check_user_permission', return_value=(True, 'test')), \
                    patch.object(shipping_reference, 'get_reference', return_value=REFERENCE) as query:
                response = self.client.get(url)
                self.assertEqual(200, response.status_code)
                self.assertEqual(REFERENCE, response.get_json()['reference'])
                self.assertEqual('private, no-store', response.headers['Cache-Control'])
                query.assert_called_once_with()
                self.assertEqual(405, self.client.post(url).status_code)
            with patch.object(app_module.permission_manager, 'check_user_permission', return_value=(False, 'denied')), \
                    patch.object(shipping_reference, 'get_reference') as query:
                self.assertEqual(403, self.client.get(url).status_code)
                query.assert_not_called()

    def test_order_quantity_recalculates_days_in_json_and_excel_snapshots(self):
        self.enterContext(app_module.app.app_context())
        access = {"read_stores": {"2"}}
        for suffix in (".json", ".xlsx"):
            with self.subTest(suffix=suffix):
                dataset = build_sample_dataset()
                row = dataset["rows"][0]["values"]
                row[4:7] = [150, 90, 50]  # FBA is already included in total stock.
                row[8], row[13], row[14] = 10, 200, 999
                path = Path(self.temp_dir.name) / ("coverage" + suffix)
                operation.save_operation_workbook({"main": dataset, "sheets": {}}, path)
                for quantity, expected_days in ((200, 40), (300, 50), (0, 20), (205, 40), (215, 42)):
                    previous = operation.load_snapshot_cached(path, copy_payload=False)
                    original_row = list(previous["sheets"][base.SHEET_NAME]["rows"][0])
                    operation._save_snapshot_quantity_changes(path, access, [{"index": 0, "quantity": quantity}])
                    saved = operation.load_snapshot(path)["sheets"][base.SHEET_NAME]["rows"]
                    self.assertEqual((quantity, expected_days), (saved[0][13], saved[0][14]))
                    self.assertEqual(original_row, previous["sheets"][base.SHEET_NAME]["rows"][0])
                    self.assertEqual(dataset["rows"][2]["values"], saved[2])
                    self.assertEqual(saved, operation.load_snapshot_cached(path)["sheets"][base.SHEET_NAME]["rows"])

                row[8] = 0
                operation.save_operation_workbook({"main": dataset, "sheets": {}}, path)
                operation._save_snapshot_quantity_changes(path, access, [{"index": 0, "quantity": 300}])
                self.assertEqual(999, operation.load_snapshot(path)["sheets"][base.SHEET_NAME]["rows"][0][14])

    def test_fba_generation_includes_daily_sku_arrivals_once(self):
        queries = []

        def execute(sql):
            if "sheet_fba_shipping" in sql:
                return [
                    ["美国", "A", "美国", store, "ASIN", sku, 80, 20, 50, 150, 15, 10, 10, 30, 13, 1, None, "MSKU", 9, None]
                    for store, sku in [(1, "SKU-A"), (2, "SKU-A"), (1, "SKU-B")]
                ]
            if "GongChangFaHuo" in sql:
                queries.append(" ".join(sql.split()))
                return [("SKU-A", 72)]
            return []

        settings = dict(as_of_date=date.today(), sales_start=date(2026, 1, 1), sales_end=date(2026, 1, 15), recent_days=15)
        fba = base.generate_button_sheets(settings, query_executor=execute)["FBA发货"]
        self.assertEqual(1, len(queries))
        self.assertIn("SUM(ShuLiang) AS 今日到货量", queries[0])
        self.assertIn("WHERE RiQi = CAST(GETDATE() AS DATE) GROUP BY SKU", queries[0])
        self.assertEqual(["本地库存", "今日到货量", "15天销量"], fba["columns"][8:11])
        self.assertEqual([72, 72, 0], [row[9] for row in fba["rows"]])
        self.assertEqual([30, 13], fba["rows"][0][14:16])
        self.assertTrue(all(len(row) == len(fba["columns"]) for row in fba["rows"]))
        base.load_fba_today_arrivals({"FBA发货": fba}, query_executor=lambda sql: [("SKU-A", 93)])
        self.assertEqual(1, fba["columns"].count("今日到货量"))
        self.assertEqual([50, 93, 150], fba["rows"][0][8:11])

    def test_fba_arrivals_refresh_old_snapshot_after_scoping_and_in_excel(self):
        payload = {"sheets": {
            base.SHEET_NAME: {"columns": ["SKU", "店铺"], "rows": [["A", 1]]},
            "FBA发货": {"columns": ["国", "分类", "仓", "店", "SKU", "本地库存", "发货量"],
                        "rows": [["美国", "A", "美", 1, "A", 10, 12], ["美国", "A", "美", 2, "B", 30, 40]]},
        }}
        with app_module.app.app_context():
            path = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(path, payload)
        access = {"read_stores": {"1"}, "write_stores": set(), "visible_skus": {"A"}, "can_write": False}
        lookups = []

        def execute(sql):
            self.assertIn("GongChangFaHuo", sql)
            lookups.append(sql)
            return [("A", 50 + len(lookups)), ("B", 999)]

        url = "/api/ai/daily-replenishment-operation"
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")), \
                patch.object(operation, "scoped_query_executor", return_value=(execute, access)):
            initial = self.client.get(url + "/data?view=initial").get_json()
            self.assertEqual([], lookups)
            response = self.client.get(url + "/data", query_string={"sheet": "FBA发货", "version": initial["snapshot"]["client_cache_key"]})
            sheet = response.get_json()["sheets"]["FBA发货"]
            self.assertEqual(["本地库存", "今日到货量", "发货量"], sheet["columns"][-3:])
            self.assertEqual([["美国", "A", "美", 1, "A", 10, 51, 12]], sheet["rows"])
            download = self.client.get(url + "/download")
            workbook = load_workbook(BytesIO(download.data))
            self.addCleanup(workbook.close)
            ws = workbook["FBA发货"]
            self.assertEqual(2, ws.max_row)
            self.assertEqual("今日到货量", ws["G1"].value)
            self.assertEqual(52, ws["G2"].value)
            self.assertEqual(12, ws["H2"].value)
            self.assertEqual("solid", ws["H2"].fill.patternType)
            self.assertIsNone(ws["G2"].fill.patternType)
        self.assertEqual(2, len(lookups))
        self.assertEqual(payload["sheets"], operation.load_snapshot_cached(path)["sheets"])
        self.assertEqual(payload["sheets"], operation.load_snapshot(path)["sheets"])

    def test_fba_quantity_persists_to_own_snapshot_and_recalculates_days(self):
        columns = ['国','店','SKU','ASIN','MSKU','FBA库存','FBA在途','日均销量','发货量','发货后FBA可售天数']
        with app_module.app.app_context():
            shared = operation.get_shared_snapshot_path()
            operation.save_operation_workbook({'main':build_sample_dataset(), 'sheets':{'FBA发货':{'columns':columns,'rows':[['美国',1,'SKU-A','ASIN-A','MSKU-A',100,20,10,0,12]]}}, 'generation':{}}, shared)
        record = {'国':'美国','店':1,'SKU':'SKU-A','ASIN':'ASIN-A','MSKU':'MSKU-A'}
        response = self.request('POST','/api/ai/daily-replenishment-operation/fba-quantity',json={'record':record,'quantity':80})
        self.assertEqual(200,response.status_code,response.get_json())
        self.assertEqual(20,response.get_json()['after_days'])
        with app_module.app.app_context():
            row = operation.load_snapshot(operation.get_today_snapshot(user_name='测试用户'))['sheets']['FBA发货']['rows'][0]
            original = operation.load_snapshot(shared)['sheets']['FBA发货']['rows'][0]
        self.assertEqual(80,row[8])
        self.assertEqual(20,row[9])
        self.assertEqual(0,original[8])
        for value in (-1,True,1.5,2147483648):
            self.assertEqual(400,self.request('POST','/api/ai/daily-replenishment-operation/fba-quantity',json={'record':record,'quantity':value}).status_code)
        self.assertEqual(403,self.request('POST','/api/ai/daily-replenishment-operation/fba-quantity',json={'record':dict(record,店=2),'quantity':1}).status_code)
        self.assertEqual(409,self.request('POST','/api/ai/daily-replenishment-operation/fba-quantity',json={'record':dict(record,SKU='missing'),'quantity':1}).status_code)

    def tearDown(self):
        if self.old_dir is None:
            app_module.app.config.pop("DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR", None)
        else:
            app_module.app.config["DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR"] = self.old_dir
        self.temp_dir.cleanup()

    def request(self, method, path, **kwargs):
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            access = {"read_stores": {"1"}, "write_stores": {"1"}, "can_write": True}
            with patch.object(operation, "get_store_permissions", return_value=access), \
                    patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                return self.client.open(path, method=method, **kwargs)

    def test_sellfox_create_uses_login_identity_and_server_fields(self):
        with app_module.app.app_context():
            dataset=build_sample_dataset()
            dataset["rows"][0]["values"][1]=1
            dataset["rows"][0]["values"][13]=120
            operation.save_operation_workbook({"main":dataset,"sheets":{},"generation":{}},operation.get_shared_snapshot_path())
        with patch.object(operation,"_purchase_plan_sku_map",return_value={"SKU-A":"BUY-A"}), patch.object(operation,"_purchase_plan_notes",return_value={}), patch.object(operation.sellfox_purchase,"create_once",return_value=({"planNo":"TEST"},False)) as create, patch.object(operation,"_scope_snapshot_payload",wraps=operation._scope_snapshot_payload) as scope:
            response=self.request("POST","/api/ai/daily-replenishment-operation/purchase-plan/create",json={"items":[{"index":0,"quantity":150}],"userName":"伪造用户","operationType":1})
        self.assertEqual(200,response.status_code,response.get_json())
        self.assertEqual({base.SHEET_NAME},scope.call_args.kwargs['sheet_names'])
        self.assertIn('sellfox_ms',response.get_json()['timings'])
        body=create.call_args.args[0]
        self.assertEqual("测试用户",body["userName"])
        self.assertEqual(0,body["operationType"])
        self.assertEqual(operation.PURCHASE_PLAN_WAREHOUSE,body["warehouseName"])
        self.assertEqual("BUY-A",body["items"][0]["sku"])
        self.assertEqual(150,body["items"][0]["planNum"])
        self.assertNotIn("partyAName",body["items"][0])
        self.assertNotIn("shopName",body["items"][0])
        self.assertIn("店铺编号：1",body["items"][0]["note"])

    def test_sellfox_create_rejects_unwritable_store(self):
        with app_module.app.app_context():
            dataset=build_sample_dataset()
            dataset["rows"][0]["values"][1]=1
            dataset["rows"][0]["values"][13]=120
            operation.save_operation_workbook({"main":dataset,"sheets":{},"generation":{}},operation.get_shared_snapshot_path())
        access={"read_stores":{"1"},"write_stores":{"2"},"can_write":True}
        with patch.object(app_module.permission_manager,"check_user_permission",return_value=(True,"test")), patch.object(operation,"scoped_query_executor",return_value=(None,access)), patch.object(operation,"_purchase_plan_sku_map",return_value={}), patch.object(operation,"_purchase_plan_notes",return_value={}), patch.object(operation.sellfox_purchase,"create_once") as create:
            response=self.client.post("/api/ai/daily-replenishment-operation/purchase-plan/create",json={"items":[{"index":0,"quantity":120}]})
        self.assertEqual(403,response.status_code)
        create.assert_not_called()

    def test_ab_product_saves_database_and_snapshot(self):
        with app_module.app.app_context():
            snapshot = operation.get_shared_snapshot_path()
            dataset = build_sample_dataset()
            dataset["rows"][0]["values"][1] = 1
            operation.save_operation_workbook({"main": dataset, "sheets": {}, "generation": {}}, snapshot)
        with patch.object(operation, "dui_db") as write, patch.object(base, "sf_db", return_value=[("12-2",)]):
            response = self.request("POST", "/api/ai/daily-replenishment-operation/ab-product",
                                    json={"sku":"SKU-A", "group":12, "type":2})
        self.assertEqual(200, response.status_code, response.get_json())
        main = response.get_json()["sheets"][base.SHEET_NAME]
        self.assertEqual("12-2", main["rows"][0][main["columns"].index("AB品")])
        self.assertIn("UPDLOCK,HOLDLOCK", write.call_args.args[0])
        self.assertEqual(("SKU-A",12,2,"SKU-A",12,"SKU-A",12,2), write.call_args.kwargs["params"])
        with app_module.app.app_context():
            persisted = operation.load_snapshot(operation.get_today_snapshot(user_name="测试用户"))
        self.assertEqual("12-2", persisted["sheets"][base.SHEET_NAME]["rows"][0][19])

    def test_ab_product_rejects_bad_values_and_unwritable_sku(self):
        with patch.object(operation, "dui_db") as write:
            for group, kind in ((0,1),(True,1),(1.5,1),(1,3),(1,True),(2147483648,2)):
                response = self.request("POST", "/api/ai/daily-replenishment-operation/ab-product",
                                        json={"sku":"SKU-A", "group":group, "type":kind})
                self.assertEqual(400, response.status_code)
            with app_module.app.app_context():
                operation.save_operation_workbook({"main":build_sample_dataset(),"sheets":{},"generation":{}}, operation.get_shared_snapshot_path())
            response = self.request("POST", "/api/ai/daily-replenishment-operation/ab-product", json={"sku":"UNKNOWN","group":1,"type":1})
            self.assertEqual(403, response.status_code)
            write.assert_not_called()

    def test_add_note_persists_actor_and_preserves_existing_remark(self):
        with app_module.app.app_context():
            snapshot = operation.get_shared_snapshot_path()
            dataset = build_sample_dataset()
            dataset["rows"][0]["values"][1] = 1
            operation.save_operation_workbook({"main": dataset, "sheets": {}, "generation": {}}, snapshot)
        with patch.object(operation, "dui_db") as write:
            response = self.request("POST", "/api/ai/daily-replenishment-operation/notes",
                                    json={"sku": "SKU-A", "note": "下周跟进", "user_name": "伪造用户"})
        self.assertEqual(200, response.status_code, response.get_json())
        remark = response.get_json()["sheets"][base.SHEET_NAME]["rows"][0][17]
        self.assertIn("旧备注", remark)
        self.assertIn("下周跟进（测试用户", remark)
        self.assertEqual("测试用户", write.call_args.kwargs["params"][-1])
        with app_module.app.app_context():
            persisted = operation.load_snapshot(operation.get_today_snapshot(user_name="测试用户"))
        self.assertEqual(remark, persisted["sheets"][base.SHEET_NAME]["rows"][0][17])

    def test_add_note_rejects_invalid_input_and_unwritable_sku(self):
        with patch.object(operation, "dui_db") as write:
            for note in ("", " " , "字" * 1001):
                response = self.request("POST", "/api/ai/daily-replenishment-operation/notes", json={"sku":"SKU-A", "note":note})
                self.assertEqual(400, response.status_code)
            with app_module.app.app_context():
                snapshot = operation.get_shared_snapshot_path()
                operation.save_operation_workbook({"main": build_sample_dataset(), "sheets": {}, "generation": {}}, snapshot)
            response = self.request("POST", "/api/ai/daily-replenishment-operation/notes", json={"sku":"UNKNOWN", "note":"跟进"})
            self.assertEqual(403, response.status_code)
            write.assert_not_called()

    def test_clearance_records_actor_time_preserves_remark_and_zeroes_order(self):
        with app_module.app.app_context():
            snapshot = operation.get_shared_snapshot_path()
            dataset = build_sample_dataset()
            dataset["rows"][0]["values"][1] = 1
            operation.save_operation_workbook({"main": dataset, "sheets": {}, "generation": {}}, snapshot)
        with patch.object(operation, "dui_db") as write, patch.object(base, "sf_db", return_value=[]):
            response = self.request("POST", "/api/ai/daily-replenishment-operation/clearance", json={"sku": "SKU-A", "user_name": "伪造用户"})
        self.assertEqual(200, response.status_code, response.get_json())
        body = response.get_json()
        self.assertIn("登记人：测试用户", body["note"])
        self.assertRegex(body["note"], r"清货登记：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        main = body["sheets"][base.SHEET_NAME]
        row = main["rows"][0]
        self.assertIn("旧备注", row[17])
        self.assertIn(body["note"], row[17])
        self.assertEqual(0, row[13])
        self.assertIn("mark-clearance", main["styles"]["0"]["3"])
        self.assertIn("BEGIN TRANSACTION", write.call_args.args[0])
        self.assertIn("测试用户", write.call_args.kwargs["params"])
        with app_module.app.app_context():
            persisted = operation.load_snapshot(operation.get_today_snapshot(user_name="测试用户"))
        self.assertIn(body["note"], persisted["sheets"][base.SHEET_NAME]["rows"][0][17])

    def test_clearance_rejects_sku_without_writable_store(self):
        with app_module.app.app_context():
            snapshot = operation.get_shared_snapshot_path()
            dataset = build_sample_dataset()
            dataset["rows"][0]["values"][1] = 1
            operation.save_operation_workbook({"main": dataset, "sheets": {}, "generation": {}}, snapshot)
        with patch.object(operation, "dui_db") as write:
            response = self.request("POST", "/api/ai/daily-replenishment-operation/clearance", json={"sku": "OTHER"})
        self.assertEqual(403, response.status_code)
        write.assert_not_called()

    def test_page_is_independent_from_daily_replenishment(self):
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")), \
                patch.object(operation, "get_store_permissions", return_value={"read_stores": {"1"}, "can_write": False}), \
                patch.object(operation, "_visible_skus", side_effect=AssertionError("Do not load SKUs for HTML")), \
                patch.object(operation, "_resolve_snapshot_for_user", side_effect=AssertionError("Do not rebuild for HTML")), \
                patch.object(operation, "load_snapshot_cached", side_effect=AssertionError("Do not parse for HTML")):
            response = self.client.get("/ai/daily-replenishment-operation")
        self.assertEqual(200, response.status_code)
        html = response.get_data(as_text=True)
        self.assertIn("智能补货中心-亚马逊", html)
        self.assertIn("/api/ai/daily-replenishment-operation/refresh", html)
        self.assertIn("正在读取今日补货数据", html)
        self.assertNotIn('id="shippingPlan"', html)
        self.assertIn(operation._client_cache_prefix("dev_operation_test_user"), html)

    def test_all_column_filters_support_multiple_values(self):
        response = self.request("GET", "/ai/daily-replenishment-operation")
        self.assertEqual(200, response.status_code)
        html = response.get_data(as_text=True)
        self.assertIn('class="filter-option"', html)
        self.assertIn('type="checkbox"', html)
        self.assertIn("selected.includes(String(x.row[i]??''))", html)
        self.assertIn("已选 ${selected.length} 项", html)
        self.assertNotIn('<select class="column-filter', html)

    def test_complete_sheet_chain_is_generated_and_saved(self):
        def fake_query(sql):
            if "daily_replenishment:core" in sql:
                return []
            return []

        with app_module.app.app_context():
            with patch.object(operation, "_settings", return_value=base.get_generation_settings(as_of_date=date(2026, 9, 17))):
                dataset = operation.generate_operation_dataset(query_executor=fake_query)
            dataset["main"] = build_sample_dataset()
            path = Path(self.temp_dir.name) / "operation.xlsx"
            operation.save_operation_workbook(dataset, path)

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            self.assertEqual(list(operation.SHEET_ORDER), workbook.sheetnames[:7])
        finally:
            workbook.close()

    def test_permission_is_separate(self):
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(False, "denied")) as check:
            response = self.client.get("/ai/daily-replenishment-operation")
        self.assertEqual(302, response.status_code)
        check.assert_called_once_with("dev_operation_test_user", "daily_replenishment_operation")

    def test_operator_store_lookup_uses_feishu_name(self):
        def fake_query(sql):
            self.assertIn("DianQuanXian", sql)
            self.assertIn("YunYing", sql)
            self.assertIn("测试用户", sql)
            return [(12, 2), (18, 1)]

        self.assertEqual({"12", "18"}, operation.get_operator_stores("测试用户", query_executor=fake_query))

    def test_scoped_executor_filters_store_and_sku_sheets(self):
        def fake_query(sql):
            if "store_permissions" in sql:
                return [(12, 2)]
            if "visible_skus" in sql:
                return [("SKU-A",)]
            if "daily_replenishment:core" in sql:
                return [("甲", 12, "C", "SKU-A"), ("乙", 18, "D", "SKU-B")]
            if "sheet_inventory_detail" in sql:
                return [("LOC", "SKU-A", 3), ("LOC", "SKU-B", 4)]
            return []

        execute, access = operation.scoped_query_executor("测试用户", query_executor=fake_query)

        self.assertEqual({"12"}, access["read_stores"])
        self.assertFalse(access["can_write"])
        self.assertEqual(1, len(execute("/* daily_replenishment:core */")))
        self.assertEqual(1, len(execute("/* daily_replenishment:sheet_inventory_detail */")))

    def test_sea_shipping_recommendation_uses_strict_average_threshold(self):
        sql = operation._sea_shipping_recommendation_sql()

        self.assertIn("HAVING SUM", sql)
        self.assertIn(">600", sql)
        self.assertEqual(
            [
                {"sku": "SKU-A", "avg_daily_sales": 20.1},
                {"sku": "SKU-B", "avg_daily_sales": 32.0},
            ],
            operation._normalize_sea_shipping_rows(
                [("SKU-A", 20.1), ("@SKU-B", 32), ("SKU-C", 20)]
            ),
        )

    def test_sea_shipping_recommendations_are_scoped_and_can_be_added(self):
        access = {
            "read_stores": {"1"},
            "write_stores": {"1"},
            "visible_skus": {"SKU-A"},
            "can_write": True,
        }

        def fake_execute(sql):
            if "sea_shipping_active" in sql:
                return []
            return [("SKU-A", 21.5), ("SKU-B", 32.0)]

        with app_module.app.app_context():
            operation.save_operation_workbook({
                "main": build_sample_dataset(),
                "sheets": {operation.SEA_RECOMMENDATION_SHEET: {
                    "columns": ["SKU", "日均销量"], "rows": [["SKU-A", 21.5], ["SKU-B", 32.0]],
                }}, "generation": {},
            }, operation.get_shared_snapshot_path())

        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(fake_execute, access)):
                response = self.client.get(
                    "/api/ai/daily-replenishment-operation/sea-shipping-recommendations"
                )

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            [{"sku": "SKU-A", "avg_daily_sales": 21.5}],
            response.get_json()["items"],
        )

        captured = []
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(fake_execute, access)):
                with patch.object(operation, "dui_db", side_effect=captured.append):
                    response = self.client.post(
                        "/api/ai/daily-replenishment-operation/sea-shipping-recommendations",
                        json={"skus": ["SKU-A"]},
                    )

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.get_json()["added"])
        self.assertIn("[SKU]", captured[0])
        self.assertIn("ZhengChang", captured[0])
        self.assertIn("GETDATE()", captured[0])
        self.assertIn("ShanChuShiJian", captured[0])
        self.assertIn("NULL", captured[0])

    def test_sea_shipping_recommendations_reject_write_without_permission(self):
        access = {
            "read_stores": {"1"},
            "write_stores": set(),
            "visible_skus": {"SKU-A"},
            "can_write": False,
        }
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                response = self.client.post(
                    "/api/ai/daily-replenishment-operation/sea-shipping-recommendations",
                    json={"skus": ["SKU-A"]},
                )

        self.assertEqual(403, response.status_code)

    def test_current_user_name_falls_back_to_open_id_mapping(self):
        with self.client.session_transaction() as flask_session:
            flask_session.pop("feishu_user_name", None)
            flask_session["feishu_user_id"] = "ou_test_operator"
        with app_module.app.test_request_context("/"):
            operation.session["feishu_user_id"] = "ou_test_operator"
            name = operation._current_user_name(query_executor=lambda sql: [("张三",)])

        self.assertEqual("张三", name)

    def test_switched_identity_takes_priority_over_real_login_name(self):
        with app_module.app.test_request_context("/"):
            operation.session["feishu_user_name"] = "周俊成"
            operation.session["permission_debug_user_name"] = "李筱"

            name = operation._current_user_name(query_executor=lambda sql: [])

        self.assertEqual("李筱", name)

    def test_cookie_request_identity_takes_priority_over_session_identity(self):
        with app_module.app.test_request_context("/"):
            operation.session["feishu_user_name"] = "周俊成"
            operation.session["permission_debug_user_name"] = "李筱"
            operation.g.permission_debug_state = {
                "user_name": "孙洁",
                "user_open_id": "ou_sunjie",
                "departments": ["运营一部"],
            }

            name = operation._current_user_name(query_executor=lambda sql: [])

        self.assertEqual("孙洁", name)

    def test_operator_without_stores_gets_empty_scope_instead_of_forbidden(self):
        execute, access = operation.scoped_query_executor("无店铺运营", query_executor=lambda sql: [])

        self.assertEqual(set(), access["read_stores"])
        self.assertEqual([], execute("/* daily_replenishment:core */ SELECT 1"))

    def test_zhou_juncheng_permissions_come_from_dianquanxian(self):
        captured = []

        def fake_query(sql):
            captured.append(sql)
            return [(2, 1), (2, 2), (3, 2), (4, 1)]

        access = operation.get_store_permissions("周俊成", query_executor=fake_query)

        self.assertEqual({"2", "3", "4"}, access["read_stores"])
        self.assertEqual({"2", "4"}, access["write_stores"])
        self.assertTrue(access["can_write"])
        self.assertIn("DianQuanXian", captured[0])
        self.assertIn("YunYing", captured[0])

    def test_read_only_user_cannot_refresh(self):
        access = {"read_stores": {"12"}, "write_stores": set(), "can_write": False}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                response = self.client.post("/api/ai/daily-replenishment-operation/refresh")

        self.assertEqual(403, response.status_code)
        self.assertIn("只有阅读权限", response.get_json()["message"])

    def test_refresh_job_runs_in_background_thread_with_app_context(self):
        with patch.object(base, 'sf_db', return_value=[]):
            with patch.object(base, "resolve_source_path", return_value=None):
                response = self.request("POST", "/api/ai/daily-replenishment-operation/refresh")

            self.assertEqual(202, response.status_code)
            job_id = response.get_json()["jobId"]

            payload = None
            deadline = time.time() + 20
            while time.time() < deadline:
                status = self.request("GET", f"/api/ai/daily-replenishment-operation/refresh/{job_id}")
                body = status.get_json()
                if body.get("status") == "failed":
                    self.fail(f"刷新任务在后台线程失败：{body.get('message')}")
                # 任务完成时该接口直接返回 payload 本身，没有 status 字段
                if body.get("generation") and body.get("sheets"):
                    payload = body
                    break
                time.sleep(0.05)

            self.assertIsNotNone(payload, "刷新任务未在超时时间内完成")
            self.assertTrue(payload.get("success"))
            self.assertIn("FBA发货", payload["sheets"])

    def test_main_sheet_payload_preserves_excel_comments(self):
        main = build_sample_dataset()
        main["header_comments"] = {"4": "库存表头批注"}
        main["rows"][0]["comments"] = {"4": "本地：10\nFBA：20"}
        dataset = {"main": main, "sheets": {}, "generation": main["generation"]}

        payload = operation._sheet_payload(dataset)
        sheet = payload["sheets"][base.SHEET_NAME]

        self.assertEqual("库存表头批注", sheet["header_comments"]["4"])
        self.assertEqual("本地：10\nFBA：20", sheet["comments"]["0"]["4"])


    def test_shared_snapshot_payload_is_filtered_for_current_operator(self):
        payload = {
            "sheets": {
                base.SHEET_NAME: {
                    "rows": [["甲", "12", "A", "SKU-A"], ["乙", "18", "B", "SKU-B"]],
                    "comments": {"0": {"4": "A"}, "1": {"4": "B"}},
                },
                "库存明细": {"rows": [["LOC", "SKU-A", 1], ["LOC", "SKU-B", 2]], "comments": {}},
            }
        }
        access = {"read_stores": {"12"}, "visible_skus": {"SKU-A"}}

        scoped = operation._scope_snapshot_payload(payload, access)

        self.assertEqual(1, len(scoped["sheets"][base.SHEET_NAME]["rows"]))
        self.assertEqual("12", scoped["sheets"][base.SHEET_NAME]["rows"][0][1])
        self.assertEqual([["LOC", "SKU-A", 1]], scoped["sheets"]["库存明细"]["rows"])
        self.assertEqual({"0": {"4": "A"}}, scoped["sheets"][base.SHEET_NAME]["comments"])

    def test_shared_snapshot_does_not_guess_from_operator_file_sizes(self):
        snapshot_root = Path(self.temp_dir.name) / "_每日快照"
        snapshot_root.joinpath("operator-a").mkdir(parents=True)
        snapshot_root.joinpath("operator-b").mkdir(parents=True)
        smaller = snapshot_root / "operator-a" / f"{date.today():%Y%m%d}日常补货运营.xlsx"
        larger = snapshot_root / "operator-b" / f"{date.today():%Y%m%d}日常补货运营.xlsx"
        smaller.write_bytes(b"small operator snapshot")
        larger.write_bytes(b"full scope snapshot with more rows")

        with app_module.app.app_context():
            selected = operation.get_shared_today_snapshot()

        self.assertIsNone(selected)

    def test_own_snapshot_is_still_filtered_for_current_operator(self):
        payload = {
            "sheets": {
                base.SHEET_NAME: {
                    "columns": ["运营", "店铺", "站点", "SKU"],
                    "rows": [["周雪", "12", "A", "SKU-A"], ["其他运营", "18", "B", "SKU-B"]],
                    "comments": {},
                },
            },
            "generation": {},
        }
        access = {
            "read_stores": {"12"},
            "write_stores": set(),
            "visible_skus": {"SKU-A"},
            "can_write": False,
        }

        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "_current_user_name", return_value="周雪"):
                with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                    with patch.object(operation, "_resolve_snapshot_for_user", return_value=(Path("own.xlsx"), False)):
                        with patch.object(operation, "load_snapshot_cached", return_value=payload):
                            with patch.object(operation, "_snapshot_payload", return_value={"available": True}):
                                response = self.client.get("/api/ai/daily-replenishment-operation/data")

        self.assertEqual(200, response.status_code)
        rows = response.get_json()["sheets"][base.SHEET_NAME]["rows"]
        self.assertEqual([["周雪", "12", "A", "SKU-A"]], rows)


    def test_sales_trend_returns_daily_series_for_visible_sku(self):
        access = {"read_stores": {"12"}, "write_stores": set(), "can_write": False, "visible_skus": {"SKU-A"}}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(
                operation,
                "scoped_query_executor",
                return_value=(
                    lambda sql: [
                        ("SKU-A", date(2026, 9, 1), 3),
                        ("SKU-A", date(2026, 9, 2), 5),
                        ("SKU-B", date(2026, 9, 2), 7),
                    ],
                    access,
                ),
            ):
                with patch.object(
                    operation,
                    "_settings",
                    return_value={
                        "sales_start": date(2026, 9, 1),
                        "sales_end": date(2026, 9, 10),
                        "sales_source": "付款",
                        "recent_days": 15,
                    },
                ):
                    response = self.client.get(
                        "/api/ai/daily-replenishment-operation/sales-trend?sku=SKU-A&start=2026-09-01&end=2026-09-03"
                    )

        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertEqual(["2026-09-01", "2026-09-02", "2026-09-03"], [item["date"] for item in body["days"]])
        self.assertEqual([3, 5, 0], [item["qty"] for item in body["days"]])
        self.assertEqual(8, body["sum"])

    def test_sales_trend_returns_series_for_multiple_skus(self):
        access = {"read_stores": {"12"}, "write_stores": set(), "can_write": False, "visible_skus": {"SKU-A", "SKU-B"}}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(
                operation,
                "scoped_query_executor",
                return_value=(
                    lambda sql: [
                        ("SKU-A", date(2026, 9, 1), 3),
                        ("SKU-B", date(2026, 9, 2), 7),
                    ],
                    access,
                ),
            ):
                with patch.object(
                    operation,
                    "_settings",
                    return_value={
                        "sales_start": date(2026, 9, 1),
                        "sales_end": date(2026, 9, 10),
                        "sales_source": "付款",
                        "recent_days": 15,
                    },
                ):
                    response = self.client.get(
                        "/api/ai/daily-replenishment-operation/sales-trend"
                        "?skus=SKU-A,SKU-B&start=2026-09-01&end=2026-09-02"
                    )

        self.assertEqual(200, response.status_code)
        series = response.get_json()["series"]
        self.assertEqual({"SKU-A", "SKU-B"}, set(series))
        self.assertEqual([3, 0], [item["qty"] for item in series["SKU-A"]])
        self.assertEqual([0, 7], [item["qty"] for item in series["SKU-B"]])

    def test_sales_trend_rejects_sku_outside_scope(self):
        access = {"read_stores": {"12"}, "write_stores": set(), "can_write": False, "visible_skus": {"SKU-A"}}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                response = self.client.get("/api/ai/daily-replenishment-operation/sales-trend?sku=SKU-B")

        self.assertEqual(403, response.status_code)
        self.assertIn("店铺权限", response.get_json()["message"])

    def test_sales_trend_rejects_bad_date_range(self):
        access = {"read_stores": {"12"}, "write_stores": set(), "can_write": False, "visible_skus": {"SKU-A"}}
        with patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test")):
            with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)):
                with patch.object(
                    operation,
                    "_settings",
                    return_value={
                        "sales_start": date(2026, 9, 1),
                        "sales_end": date(2026, 9, 10),
                        "sales_source": "付款",
                        "recent_days": 15,
                    },
                ):
                    response = self.client.get(
                        "/api/ai/daily-replenishment-operation/sales-trend?sku=SKU-A&start=2026-01-01&end=2026-03-01"
                    )

        self.assertEqual(400, response.status_code)


if __name__ == "__main__":
    unittest.main()
