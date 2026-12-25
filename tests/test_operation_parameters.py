import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import app as app_module
import daily_replenishment as base
import daily_replenishment_operation as operation
import smart_replenishment as smart
from tests.test_daily_replenishment import build_sample_dataset
from tests.test_smart_replenishment import make_row, empty_context


URL = "/api/ai/daily-replenishment-operation/parameters"


class OperationParametersTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.config = patch.dict(app_module.app.config, TESTING=True, DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR=self.directory.name)
        self.config.start()
        self.permission = patch.object(app_module.permission_manager, "check_user_permission", return_value=(True, "test"))
        self.permission.start()
        self.access = {"read_stores":{"12"}, "write_stores":{"12"}, "can_write":True, "visible_skus":{"SKU-A"}}
        permissions = patch.object(operation, "get_store_permissions", return_value=self.access)
        permissions.start()
        self.addCleanup(permissions.stop)
        self.scope = patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], self.access))
        self.scope.start()
        self.client = self.account("dev_PARAM_A")

    def tearDown(self):
        self.scope.stop()
        self.permission.stop()
        self.config.stop()
        self.directory.cleanup()

    def account(self, owner):
        client = app_module.app.test_client()
        with client.session_transaction() as session:
            session["feishu_user_id"] = owner
            session["feishu_user_name"] = "相同显示名"
        return client

    def test_parameters_survive_new_client_and_are_account_scoped(self):
        values = dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=120, low_margin_threshold=0.15)
        self.assertEqual(200, self.client.put(URL, json=values).status_code)
        self.assertEqual(values, self.account("dev_PARAM_A").get(URL).get_json()["parameters"])
        self.assertEqual(operation.OPERATION_PARAMETER_DEFAULTS, self.account("dev_PARAM_B").get(URL).get_json()["parameters"])
        self.assertTrue((Path(self.directory.name) / "operation_parameters.sqlite3").is_file())
        # New app context reads persisted storage; no process/session memory is used.
        with app_module.app.app_context():
            self.assertEqual(values, operation._operation_parameters(owner="dev_PARAM_A")[0])

    def test_feishu_switch_is_private_and_legacy_requests_keep_it(self):
        from Department.运营部 import replenishment_dispatch as notices
        values = operation.OPERATION_PARAMETER_DEFAULTS
        self.assertFalse(self.client.get(URL).get_json()["feishu_enabled"])
        with patch.object(notices, "schedule_notifications") as enqueue, \
             patch.object(operation, "_recalculate_personal_quantities", return_value=None) as recalc:
            first = self.client.put(URL, json=dict(values, feishu_enabled=True)).get_json()
            self.assertTrue(first["feishu_enabled"])
            recalc.assert_not_called()
            enqueue.assert_called_once_with(only_owner="dev_PARAM_A")
            self.assertFalse(self.account("dev_PARAM_B").get(URL).get_json()["feishu_enabled"])
            restored = self.account("dev_PARAM_A")
            self.assertTrue(restored.put(URL, json=values).get_json()["feishu_enabled"])
            for bad in (1, None, "false", []):
                self.assertEqual(400, restored.put(URL, json=dict(values, feishu_enabled=bad)).status_code)
            self.assertTrue(restored.get(URL).get_json()["feishu_enabled"])
            self.assertFalse(restored.put(URL, json=dict(values, feishu_enabled=False)).get_json()["feishu_enabled"])
            enqueue.assert_called_once()

    def test_purchase_stores_are_persistent_and_independent_of_calculation_and_subscription(self):
        from Department.运营部 import replenishment_dispatch as notices
        self.access.update(read_stores={"1", "2", "12", "30"}, write_stores={"2", "12", "30"})
        values = operation.OPERATION_PARAMETER_DEFAULTS
        initial = self.client.get(URL).get_json()
        self.assertEqual({"2", "12", "30"}, set(initial["write_stores"]))
        self.assertIsNone(initial["purchase_stores"])
        with patch.object(notices, "schedule_notifications") as enqueue, \
                patch.object(operation, "_recalculate_personal_quantities", return_value=None) as recalc:
            self.client.put(URL, json=dict(values, feishu_enabled=True))
            enqueue.reset_mock()
            result = self.client.put(URL, json=dict(values, purchase_stores=[" 12 ", "2", "12"])).get_json()
            self.assertTrue(result["feishu_enabled"])
            self.assertFalse(result["recalculated"])
            self.assertEqual(values, result["parameters"])
            self.assertCountEqual(["2", "12"], result["purchase_stores"])
            recalc.assert_not_called()
            enqueue.assert_not_called()
            restored = self.account("dev_PARAM_A")
            self.assertCountEqual(["2", "12"], restored.get(URL).get_json()["purchase_stores"])
            self.assertIsNone(self.account("dev_PARAM_B").get(URL).get_json()["purchase_stores"])
            # Legacy saves without a store field leave the selection untouched.
            self.assertCountEqual(["2", "12"], restored.put(URL, json=values).get_json()["purchase_stores"])
            self.assertEqual([], restored.put(URL, json=dict(values, purchase_stores=[])).get_json()["purchase_stores"])
            self.assertEqual([], self.client.get(URL).get_json()["purchase_stores"])

    def test_purchase_store_validation_and_permission_changes_never_broaden_selection(self):
        self.access["read_stores"].add("1")
        values = operation.OPERATION_PARAMETER_DEFAULTS
        self.client.put(URL, json=dict(values, purchase_stores=["12"]))
        for stores in (None, "12", {}, [12], [False], [" "], [["12"]]):
            response = self.client.put(URL, json=dict(values, purchase_stores=stores))
            self.assertEqual(400, response.status_code)
        for stores in (["1"], ["12", "999"]):
            response = self.client.put(URL, json=dict(values, target_a=110, purchase_stores=stores))
            self.assertEqual(403, response.status_code)
        self.assertEqual(values, self.client.get(URL).get_json()["parameters"])
        self.assertEqual(["12"], self.client.get(URL).get_json()["purchase_stores"])
        self.access["write_stores"] = {"1"}
        revoked = self.client.get(URL).get_json()
        self.assertEqual(["1"], revoked["write_stores"])
        self.assertEqual([], revoked["purchase_stores"])

    def test_feishu_read_only_and_failed_snapshot_cannot_enable(self):
        values = dict(operation.OPERATION_PARAMETER_DEFAULTS, target_b=111, feishu_enabled=True)
        with patch.dict(self.access, write_stores=set(), can_write=False):
            self.assertEqual(403, self.client.put(URL, json=values).status_code)
        with patch.object(operation, "_recalculate_personal_quantities", return_value={"sheets": {}}), \
             patch.object(operation, "save_json_snapshot", side_effect=OSError("disk full")):
            self.assertEqual(500, self.client.put(URL, json=values).status_code)
        result = self.client.get(URL).get_json()
        self.assertFalse(result["feishu_enabled"])
        self.assertEqual(operation.OPERATION_PARAMETER_DEFAULTS, result["parameters"])

    def test_sellfox_rechecks_saved_stores_against_snapshot_before_creating_a_plan(self):
        self.access.update(read_stores={"1", "2", "12"}, write_stores={"2", "12"})
        sheet = {"columns": ["运营", "店铺", "SKU", "订货量"],
                 "rows": [["甲", 1, "SKU-A", 100], ["乙", 2, "SKU-A", 120], ["丙", 12, "SKU-A", 130]]}
        with app_module.app.app_context():
            operation.save_json_snapshot(operation.get_shared_snapshot_path(), {"sheets": {base.SHEET_NAME: sheet}})
        values = operation.OPERATION_PARAMETER_DEFAULTS
        url = URL.removesuffix("parameters") + "purchase-plan/create"
        self.client.put(URL, json=dict(values, purchase_stores=["12"]))
        item = dict(index=2, store="12", sku="SKU-A", quantity=155)
        with patch.object(operation, "_purchase_plan_sku_map", return_value={}), \
                patch.object(operation, "_purchase_plan_notes", return_value={}), \
                patch.object(operation.purchase_audit, "_start") as audit, \
                patch.object(operation.purchase_audit, "_write_result"), \
                patch.object(operation.sellfox_purchase, "create_once", return_value=(["TEST"], True)) as remote:
            mixed = self.client.post(url, json={"items": [item, {"index": 1, "quantity": 99}],
                                                "purchase_stores": ["2", "12"]})
            self.assertEqual(409, mixed.status_code)
            forged = self.client.post(url, json={"items": [dict(item, index=1)]})
            self.assertEqual(400, forged.status_code)
            audit.assert_not_called()
            remote.assert_not_called()
            result = self.client.post(url, json={"items": [item]})
            self.assertEqual(200, result.status_code, result.get_json())
            sent = remote.call_args.args[0]["items"]
            self.assertEqual([155], [row["planNum"] for row in sent])
            self.assertIn("店铺编号：12", sent[0]["note"])
            self.access["write_stores"] = {"2"}
            self.assertEqual(403, self.client.post(url, json={"items": [item]}).status_code)
            self.access["write_stores"].add("12")
            self.client.put(URL, json=dict(values, purchase_stores=[]))
            self.assertEqual(409, self.client.post(url, json={"items": [item]}).status_code)
            remote.assert_called_once()
            audit.assert_called_once()

    def test_only_verified_reviewer_can_send_manual_card_without_enabling_push(self):
        from Department.运营部 import replenishment_dispatch as notices
        url = URL.removesuffix("parameters") + "feishu-test"
        client = self.account("ou_login")
        with client.session_transaction() as session:
            session["feishu_user_name"] = "周俊成"
        with patch.object(app_module, "_get_feishu_user_access_token", return_value="fixture"), \
                patch.object(notices, "account", return_value=("ou_login", "ou_msg")), \
                patch.object(notices, "send_test", return_value={"count": 3, "quantity": 4000,
                                                                "targets": {"A": 140, "B": 95, "C": 75}}) as send, \
                patch.object(notices, "schedule_notifications") as schedule:
            for data in ({"store": "4", "name": "其他人"}, {"store": "4", "trial": False}, {}, {"store": "1,2"}):
                self.assertEqual(400, client.post(url, json=data).status_code)
            self.assertEqual(403, self.client.post(url, json={"store": "4"}).status_code)
            impostor = self.account("ou_other")
            with impostor.session_transaction() as session:
                session["feishu_user_name"] = "周俊成"
            self.assertEqual(403, impostor.post(url, json={"store": "4"}).status_code)
            send.assert_not_called()
            result = client.post(url, json={"store": "4"})
            self.assertEqual(200, result.status_code)
            self.assertIn("4,000", result.get_json()["message"])
            self.assertIn("A 类 140 天、B 类 95 天、C 类 75 天", result.get_json()["message"])
            send.assert_called_once_with("4", "ou_login")
            self.assertFalse(client.get(URL).get_json()["feishu_enabled"])
            schedule.assert_not_called()
            with client.session_transaction() as session:
                session["permission_debug_user_open_id"] = "ou_login"
            self.assertEqual(403, client.post(url, json={"store": "4"}).status_code)
            send.assert_called_once()

    def test_local_trial_setting_does_not_enable_real_purchase_cards_for_dev_or_mock_users(self):
        import os
        from Department.运营部 import replenishment_dispatch as notices
        url = URL.removesuffix("parameters") + "feishu-test"
        client = self.account("dev_admin_user_001")
        with patch.dict(os.environ, REPLENISHMENT_FEISHU_LOCAL_TEST="4:测试人"), \
                patch.object(operation, "is_local_superadmin", return_value=True), \
                patch.object(notices, "send_test", return_value={"count": 3, "quantity": 4000}) as send:
            self.assertEqual(403, client.post(url, json={"store": "5"}).status_code)
            self.assertEqual(403, client.post(url, json={"store": "4"}).status_code)
            mock = self.account("dev_business_owner_001")
            with mock.session_transaction() as session:
                session["feishu_user_name"] = "周俊成"
            self.assertEqual(403, mock.post(url, json={"store": "4"}).status_code)
            send.assert_not_called()

    def test_manual_store_picker_requires_verified_login_write_permission_and_one_operator(self):
        from Department.运营部 import replenishment_dispatch as notices
        from Department.运营部 import replenishment_review as review
        page = "/ai/daily-replenishment-operation?platform=amazon"
        client = self.account("ou_login")
        with client.session_transaction() as session:
            session["feishu_user_name"] = "周俊成"
        with patch.object(app_module, "_get_feishu_user_access_token", return_value="fixture"), \
                patch.object(notices, "account", return_value=("ou_login", "ou_msg")), \
                patch.object(operation, "get_store_permissions", return_value={
                    "read_stores": {"12","2","4","5"}, "write_stores": {"12","2","4","5"}, "can_write": True}), \
                patch.object(review, "assignments", return_value={"12":{"运营甲"}, "2":{"运营乙"},
                             "3":{"只读店"}, "4":{"甲","乙"}, "5":set()}):
            html = client.get(page).get_data(as_text=True)
            picker = html.split('id="feishuTestStore"')[1].split("</select>")[0]
            self.assertIn('2 号店', picker)
            self.assertIn('12 号店', picker)
            self.assertNotIn('3 号店', picker)
            self.assertNotIn('4 号店', picker)
            self.assertNotIn('5 号店', picker)
            for other in (self.account("ou_user"), self.client):
                hidden = other.get(page).get_data(as_text=True)
                self.assertNotIn('id="feishuTestStore"', hidden)
                self.assertNotIn('立即发送测试', hidden)
                self.assertNotIn('/feishu-test', hidden)
                self.assertIn('id="feishuReminder"', hidden)

    def test_invalid_values_never_overwrite_saved_parameters(self):
        initial = dict(operation.OPERATION_PARAMETER_DEFAULTS)
        self.client.put(URL, json=initial)
        for field, value in [("target_a", 0), ("target_b", 366), ("target_c", 2.5),
                             ("low_margin_listing_days", True), ("low_margin_recent_days", "30"),
                             ("low_margin_threshold", -0.01), ("low_margin_threshold", 1.01)]:
            self.assertEqual(400, self.client.put(URL, json=dict(initial, **{field:value})).status_code)
        self.assertEqual(400, self.client.put(URL, json=dict(initial, owner="dev_PARAM_B")).status_code)
        self.assertEqual(initial, self.client.get(URL).get_json()["parameters"])

    def test_personal_sales_dates_apply_to_the_workspace_and_feishu_from_frozen_inputs(self):
        from Department.运营部 import replenishment_cards as cards
        from Department.运营部 import replenishment_review as review
        from Department.运营部 import replenishment_dispatch as dispatch
        dataset = build_sample_dataset()
        item = make_row(store="12", total=300, fba=60, pending=100, available=40, daily=10)
        row = item["values"]
        row[0], row[7], row[10], row[11] = "运营甲", 60, 6, 30
        dataset["rows"] = [item]
        dataset["generation"].update(shared_revision="frozen", as_of_date=date.today().isoformat(),
                                     sales_start="2026-09-02", recent_days=6)
        source = operation._sheet_payload({"main": dataset, "sheets": {}})
        context = empty_context(history={"SKU-A": [["2026-09-02", 30], ["2026-09-07", 30]]},
                                window_days=6, latest_sales={"SKU-A": 30})
        source["calculation_context"] = dict(context, clearance=[], ocean=[])
        owner = "dev_PARAM_A"
        with app_module.app.app_context(), patch.object(base, "sf_db", side_effect=AssertionError("live query")), \
                patch.object(dispatch, "schedule_notifications") as notify:
            shared = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(shared, source)
            original = shared.read_bytes()
            personal = operation._parameter_snapshot_path(owner)
            def save(days):
                response = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS,
                                                          sales_reference_days=days, feishu_enabled=True))
                self.assertEqual(200, response.status_code, response.get_json())
                return operation.load_snapshot(personal)

            self.assertEqual(dict(start="2026-09-02", end="2026-09-07", days=6, max_days=6),
                             self.client.get(URL).get_json()["sales_reference"])
            first = save(1)
            notify.assert_called_once_with(only_owner=owner)
            main = first["sheets"][base.SHEET_NAME]
            self.assertEqual("9.7-9.7销量", main["columns"][7])
            self.assertEqual([30, 30, None, 2, 10, 13], main["rows"][0][7:13])
            self.assertEqual(1, self.account(owner).get(URL).get_json()["parameters"]["sales_reference_days"])
            for value in [0, -1, True, "1", 2.5, 7, None]:
                bad = dict(operation.OPERATION_PARAMETER_DEFAULTS, sales_reference_days=value)
                self.assertEqual(400, self.client.put(URL, json=bad).status_code)
            self.assertEqual(1, self.client.get(URL).get_json()["sales_reference"]["days"])
            main["rows"][0][17] = "运营备注：今天新增"
            operation.save_json_snapshot(personal, first)
            second = save(2)
            r = second["sheets"][base.SHEET_NAME]["rows"][0]
            self.assertEqual([30, 15, None, 4, 20, 27], r[7:13])
            self.assertNotEqual(main["rows"][0][13], r[13])
            self.assertEqual("运营备注：今天新增", r[17])
            self.assertEqual("2026-09-06", second["generation"]["sales_start"])
            self.assertEqual(6, self.client.get(URL).get_json()["sales_reference"]["max_days"])
            snapshot = review.main_snapshot("运营甲", self.access, owner)
            plan = review.plan_for_store(snapshot, "12", "运营甲", date.today().isoformat())
            self.assertEqual(2, plan["sales_reference_days"])
            self.assertIn("日销按近 2 天", str(cards.render_card(cards.initial_state(plan))))
            self.assertEqual((15, 27, r[13], r[14]), tuple(plan["items"][0][k] for k in ("daily", "before", "quantity", "after")))
            other = review.main_snapshot("运营甲", self.access, "dev_PARAM_B")
            self.assertEqual(10, other["sheets"][base.SHEET_NAME]["rows"][0][8])
            # A previous client saving only the six existing parameters must preserve the choice.
            self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_b=96))
            self.assertEqual(2, self.client.get(URL).get_json()["sales_reference"]["days"])
            restored = save(6)
            self.assertEqual(row[7:13], restored["sheets"][base.SHEET_NAME]["rows"][0][7:13])
            self.assertEqual("运营备注：今天新增", restored["sheets"][base.SHEET_NAME]["rows"][0][17])
            self.assertEqual(original, shared.read_bytes())

    def test_reference_window_rolls_over_and_counts_a_day_without_sales(self):
        params = dict(operation.OPERATION_PARAMETER_DEFAULTS, sales_reference_days=1)
        with patch.dict(app_module.app.config, DAILY_REPLENISHMENT_RECENT_DAYS=4):
            self.assertEqual(400, self.client.put(URL, json=dict(params, sales_reference_days=5)).status_code)
            result = self.client.put(URL, json=params).get_json()
            self.assertFalse(result["recalculated"])
            self.assertEqual(4, result["sales_reference"]["max_days"])
        dataset = build_sample_dataset()
        dataset["rows"] = [make_row(store="12", fba=0)]
        dataset["generation"].update(shared_revision="day-two", sales_start="2026-12-30",
                                     sales_end="2027-01-02", as_of_date="2027-01-04", recent_days=4)
        payload = operation._sheet_payload({"main": dataset, "sheets": {}})
        payload["calculation_context"] = empty_context(history={"SKU-A": [["2027-01-01", 100]]},
                                                       clearance=[], ocean=[], latest_sales={"SKU-A": 100})
        with app_module.app.app_context():
            operation.save_json_snapshot(operation.get_shared_snapshot_path(), payload)
        data = self.client.get(URL.removesuffix("parameters") + "data").get_json()
        self.assertEqual("2027-01-02", data["generation"]["sales_start"])
        row = data["sheets"][base.SHEET_NAME]["rows"][0]
        self.assertEqual([0, 0, None, 0, 999, 999, 0, 999], row[7:15])
        saved = self.client.put(URL, json=dict(params, sales_reference_days=4)).get_json()
        self.assertEqual("2026-12-30", saved["sales_reference"]["start"])

    def test_legacy_site_totals_cannot_silently_mix_different_windows(self):
        dataset = build_sample_dataset()
        dataset["rows"] = [make_row(store="12")]
        source = operation._sheet_payload({"main": dataset, "sheets": {}})
        source["generation"]["shared_revision"] = "old-snapshot"
        source["calculation_context"] = empty_context(clearance=[], ocean=[], sites={"SKU-A": [
            {"country": "法国", "fba_days": 20, "fba_sales": 3}]})
        with app_module.app.app_context():
            operation.save_json_snapshot(operation.get_shared_snapshot_path(), source)
        result = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, sales_reference_days=3))
        self.assertEqual(409, result.status_code)
        self.assertIn("刷新一次", result.get_json()["message"])
        self.assertEqual(15, self.client.get(URL).get_json()["sales_reference"]["days"])

    def test_refresh_publishes_shared_basis_and_uses_saved_personal_targets(self):
        values = dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=120, target_b=100, target_c=90)
        self.client.put(URL, json=values)
        access = {"read_stores":{"12"}, "write_stores":{"12"}, "can_write":True, "visible_skus":{"SKU-A"}}
        dataset = {"main":build_sample_dataset(), "sheets":{}}
        with app_module.app.app_context():
            shared = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(shared, operation._sheet_payload(dataset))
        class InlineExecutor:
            def submit(self, fn): fn()
        with patch.object(operation, "scoped_query_executor", return_value=(lambda sql: [], access)), patch.object(base, "sf_db", return_value=[]), patch.object(base, "resolve_source_path", return_value=None), patch.object(operation, "generate_operation_dataset", return_value=dataset) as generate, patch.object(operation, "_refresh_executor", InlineExecutor()):
            response = self.client.post("/api/ai/daily-replenishment-operation/refresh")
            self.assertEqual(202, response.status_code, response.get_json())
            self.assertEqual(operation.OPERATION_PARAMETER_DEFAULTS, generate.call_args.kwargs["overrides"])
            job = operation._refresh_jobs[response.get_json()["jobId"]]
            self.assertEqual("completed", job["status"], job)
        self.assertIn("shared_revision", operation.load_snapshot(shared)["generation"])
        self.assertNotIn("operation_owner", operation.load_snapshot(shared)["generation"])
        with app_module.app.app_context():
            personal = operation._parameter_snapshot_path("dev_PARAM_A")
            self.assertTrue(personal.is_file())
            self.assertFalse(operation._parameter_snapshot_path("dev_PARAM_B").exists())
            self.assertEqual(values, operation.load_snapshot(personal)["generation"]["operation_parameters"])
        with app_module.app.test_request_context():
            from flask import session
            session["feishu_user_id"] = "dev_PARAM_A"
            self.assertEqual(personal, operation._resolve_snapshot_for_user("相同显示名", access=access)[0])
            session["feishu_user_id"] = "dev_PARAM_B"
            other, is_shared = operation._resolve_snapshot_for_user("相同显示名", access=access)
            self.assertFalse(is_shared)
            self.assertEqual(operation._parameter_snapshot_path("dev_PARAM_B"), other)
            self.assertEqual(operation.OPERATION_PARAMETER_DEFAULTS, operation.load_snapshot(other)["generation"]["operation_parameters"])

    def test_each_category_changes_the_actual_suggested_quantity(self):
        for category, original, available in [("A",80,60),("B",65,45),("C",55,35)]:
            rows = [make_row(category=category, available=available, daily=10)]
            default = smart.suggest(copy.deepcopy(rows), empty_context())["SKU-A"]["qty"]
            custom = smart.suggest(copy.deepcopy(rows), empty_context(), params={"target_"+category.lower():original+20})["SKU-A"]["qty"]
            self.assertEqual(200, default)
            self.assertEqual(400, custom)

    def test_embedded_page_defers_legacy_shared_recalculation_to_initial_data(self):
        dataset = build_sample_dataset()
        dataset["rows"] = [make_row(store="12", available=60, daily=10)]
        context = empty_context()
        context["params"].pop("target_unclassified")
        payload = operation._sheet_payload({"main": dataset, "sheets": {}})
        payload["generation"]["shared_revision"] = "legacy-params"
        payload["calculation_context"] = dict(context, ocean=[], clearance=[])
        with app_module.app.app_context():
            shared = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(shared, payload)
            original = shared.read_bytes()
        with patch.object(base, "sf_db", side_effect=AssertionError("Unexpected database query")):
            response = self.client.get("/ai/daily-replenishment-operation?embedded=1")
            with app_module.app.app_context():
                self.assertFalse(operation._parameter_snapshot_path("dev_PARAM_A").exists())
            data = self.client.get("/api/ai/daily-replenishment-operation/data?view=initial")
            self.assertEqual(200, data.status_code)
            self.assertEqual(200, data.get_json()["sheets"][base.SHEET_NAME]["rows"][0][13])
        self.assertEqual(200, response.status_code)
        self.assertIn("/api/ai/daily-replenishment-operation/refresh", response.get_data(as_text=True))
        with app_module.app.app_context():
            personal = operation.load_snapshot(operation._parameter_snapshot_path("dev_PARAM_A"))
        self.assertEqual(200, personal["sheets"][base.SHEET_NAME]["rows"][0][13])
        self.assertEqual(original, shared.read_bytes())

    def test_saving_parameters_recalculates_only_quantities_in_private_snapshot(self):
        dataset = build_sample_dataset()
        dataset["rows"] = [make_row(store="12", available=60, daily=10)]
        with app_module.app.app_context():
            shared = operation.get_shared_snapshot_path()
            operation.save_json_snapshot(shared, operation._sheet_payload({"main":dataset, "sheets":{}}))
            original = shared.read_bytes()
            source = operation.load_snapshot(shared)
        with patch.object(smart, "build_context", return_value=empty_context()):
            response = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=100))
        self.assertEqual(200, response.status_code, response.get_json())
        body = response.get_json()
        self.assertTrue(body["recalculated"])
        before = source["sheets"][base.SHEET_NAME]["rows"][0]
        with app_module.app.app_context():
            after = operation.load_snapshot(operation._parameter_snapshot_path("dev_PARAM_A"))["sheets"][base.SHEET_NAME]["rows"][0]
        self.assertNotIn("data", body)
        self.assertEqual(400, body["quantity_updates"][0]["quantity"])
        self.assertEqual(400, after[13])
        self.assertEqual(51, after[14])
        for index, value in enumerate(before):
            if index not in (13,14): self.assertEqual(value, after[index])
        self.assertEqual(original, shared.read_bytes())
        with app_module.app.app_context():
            private = operation.load_snapshot(operation._parameter_snapshot_path("dev_PARAM_A"))
        self.assertEqual(after, private["sheets"][base.SHEET_NAME]["rows"][0])
        self.assertIn("智能补货建议：400", private["sheets"][base.SHEET_NAME]["comments"]["0"]["13"])

    def test_calculation_failure_does_not_save_new_parameters(self):
        self.client.put(URL, json=operation.OPERATION_PARAMETER_DEFAULTS)
        with patch.object(operation, "_recalculate_personal_quantities", side_effect=RuntimeError("database unavailable")):
            response = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=120))
        self.assertEqual(500, response.status_code)
        self.assertEqual(operation.OPERATION_PARAMETER_DEFAULTS, self.client.get(URL).get_json()["parameters"])

    def test_repeated_target_changes_reuse_persistent_context_without_database_queries(self):
        dataset = build_sample_dataset()
        dataset["rows"] = [make_row(store="12", available=60, daily=10)]
        with app_module.app.app_context():
            operation.save_json_snapshot(operation.get_shared_snapshot_path(), operation._sheet_payload({"main":dataset, "sheets":{}}))
        with patch.object(smart, "build_context", return_value=empty_context()) as build:
            first = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=100))
        self.assertEqual(200, first.status_code)
        self.assertEqual(1, build.call_count)
        with patch.object(smart, "build_context", side_effect=AssertionError("unexpected database rebuild")):
            second = self.account("dev_PARAM_A").put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=120))
        self.assertEqual(200, second.status_code, second.get_json())
        self.assertEqual(600, second.get_json()["quantity_updates"][0]["quantity"])
        self.assertLess(len(second.data), 10000)
        self.assertNotIn("sheets", second.get_json())
        with patch.object(smart, "build_context", side_effect=AssertionError("unexpected database rebuild")):
            unchanged = self.client.put(URL, json=dict(operation.OPERATION_PARAMETER_DEFAULTS, target_a=120))
        self.assertEqual([], unchanged.get_json()["quantity_updates"])

    def test_context_cache_invalidates_when_inventory_changes(self):
        with app_module.app.app_context():
            settings = operation._settings()
            rows = [make_row(store="12")]
            with patch.object(smart, "build_context", return_value=empty_context()) as build:
                operation._quantity_calculation_context("dev_PARAM_A", settings, rows, {})
                rows[0]["values"][4] += 100
                operation._quantity_calculation_context("dev_PARAM_A", settings, rows, {})
            self.assertEqual(2, build.call_count)

    def test_scoped_context_queries_only_current_snapshot_skus(self):
        statements = []
        with app_module.app.app_context():
            settings = operation._settings()
        smart.build_context(settings, [make_row(sku="SKU-A")], query_executor=lambda sql: statements.append(sql) or [], restrict_skus=True)
        self.assertEqual(4, len(statements))
        self.assertTrue(all("SKU IN (N'SKU-A')" in sql for sql in statements))

    def test_database_generator_forwards_saved_targets_to_algorithm(self):
        with app_module.app.app_context():
            settings = operation._settings(overrides={"target_a":120, "target_b":100, "target_c":90})
            with patch.object(smart, "attach_suggestions", return_value={}) as calculate:
                base.generate_database_dataset(settings, query_executor=lambda sql: [])
        self.assertEqual(120, calculate.call_args.kwargs["params"]["target_a"])
        self.assertEqual(90, calculate.call_args.kwargs["params"]["sea_target_c"])

    def test_targets_reach_generation_and_ocean_targets(self):
        with app_module.app.app_context(), patch.object(base, "get_generation_settings", return_value={}):
            settings = operation._settings(overrides={"target_a":120, "target_b":100, "target_c":90})
        self.assertEqual(120, settings["target_a"])
        self.assertEqual(120, settings["sea_target_a"])
        self.assertEqual(100, settings["sea_target_b"])
        self.assertEqual(90, settings["sea_target_c"])


if __name__ == "__main__":
    unittest.main()
