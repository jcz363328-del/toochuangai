import copy
import tempfile
import unittest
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

    def test_invalid_values_never_overwrite_saved_parameters(self):
        initial = dict(operation.OPERATION_PARAMETER_DEFAULTS)
        self.client.put(URL, json=initial)
        for field, value in [("target_a", 0), ("target_b", 366), ("target_c", 2.5),
                             ("low_margin_listing_days", True), ("low_margin_recent_days", "30"),
                             ("low_margin_threshold", -0.01), ("low_margin_threshold", 1.01)]:
            self.assertEqual(400, self.client.put(URL, json=dict(initial, **{field:value})).status_code)
        self.assertEqual(400, self.client.put(URL, json=dict(initial, owner="dev_PARAM_B")).status_code)
        self.assertEqual(initial, self.client.get(URL).get_json()["parameters"])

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

    def test_embedded_page_recalculates_legacy_shared_context(self):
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
