import unittest
from datetime import date
from unittest.mock import MagicMock, patch
from flask import Flask, g, session

from Department.流程与AI部 import developer_product_sales as module
from app import app
from pathlib import Path


class DeveloperProductSalesTests(unittest.TestCase):
    def test_parse_range_validation(self):
        self.assertEqual(module._parse_range("2026-10-01", "2026-10-02"), (date(2026, 10, 1), date(2026, 10, 2)))
        with self.assertRaises(ValueError):
            module._parse_range("2026-10-03", "2026-10-02")

    def test_store_must_be_a_positive_integer(self):
        self.assertEqual(module._parse_store("37"), 37)
        for value in ("", "abc", "0", "-1", "1.5"):
            with self.assertRaises(ValueError):
                module._parse_store(value)

    def test_page_has_no_default_store(self):
        source = (Path(__file__).resolve().parents[1] / "templates" / "流程与AI部/developer_product_sales.html").read_text(encoding="utf-8")
        self.assertIn('placeholder="请输入店铺号"', source)
        self.assertNotIn('value="{{ default_store }}"', source)
        self.assertNotIn(";load();", source)

    @patch.object(module.pytds, "connect")
    def test_query_uses_parameterized_current_developer(self, connect):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(1200, 240, 0.2), (650000,)]
        cursor.fetchall.return_value = [(date(2026, 10, 1), 1200, 240, 0.2)]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        connect.return_value.__enter__.return_value = connection

        result = module._query_sales("陈梓琪", 82, date(2026, 10, 1), date(2026, 10, 2))

        self.assertEqual(result["developer"], "陈梓琪")
        self.assertEqual(result["store"], 82)
        self.assertEqual(result["progress"], 1.3)
        self.assertEqual(cursor.execute.call_count, 3)
        for call in cursor.execute.call_args_list:
            sql, params = call.args
            self.assertIn("%(developer)s", sql)
            self.assertNotIn("陈梓琪", sql)
            self.assertEqual(params["developer"], "陈梓琪")
            self.assertEqual(params["store"], 82)

    def test_page_reads_current_feishu_user_name(self):
        app.config.update(TESTING=True, SECRET_KEY="developer-sales-test")
        client = app.test_client()
        with client.session_transaction() as flask_session:
            flask_session["feishu_user_id"] = "ou_test"
            flask_session["feishu_user_name"] = "当前用户"
        with patch.object(module, "require_permission"):
            pass
        with app.test_request_context():
            session = __import__("flask").session
            session["feishu_user_name"] = "当前用户"
            self.assertEqual(module._developer_name(), "当前用户")

    def test_switched_identity_takes_priority(self):
        with app.test_request_context():
            session = __import__("flask").session
            flask_g = __import__("flask").g
            session["feishu_user_name"] = "真实用户"
            session["permission_debug_user_name"] = "会话切换用户"
            self.assertEqual(module._developer_name(), "会话切换用户")

            flask_g.permission_debug_state = {"user_name": "Cookie切换用户"}
            self.assertEqual(module._developer_name(), "Cookie切换用户")


class DeveloperSelectionTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
        self.app.secret_key = "developer-selection-test"
        self.app.add_url_rule("/", endpoint="dashboard", view_func=lambda: "home")
        self.app.add_url_rule("/auth", endpoint="feishu_auth", view_func=lambda: "auth")
        self.app.register_blueprint(module.developer_product_sales_bp)
        self.client = self.app.test_client()
        self.login("普通开发人")
        self.departments = patch.object(module.permission_manager, "get_user_departments", return_value=[]).start()
        self.permission = patch.object(module.permission_manager, "check_user_permission", return_value=(True, "ok")).start()
        self.addCleanup(patch.stopall)

    def login(self, name):
        with self.client.session_transaction() as state:
            state["feishu_user_id"] = "ou_test"
            state["feishu_user_name"] = name

    def test_ai_members_and_yang_yue_can_select(self):
        for department in ("流程与AI部", "AI部"):
            with self.subTest(department=department):
                self.departments.return_value = [{"name": department}]
                response = self.client.get("/ai/developer-product-sales")
                self.assertEqual(response.status_code, 200)
                self.assertIn('id="developer"', response.get_data(as_text=True))
        self.departments.return_value = [{"name": "运营一部"}]
        self.login("杨悦")
        self.permission.return_value = (False, "no ai department permission")
        response = self.client.get("/ai/developer-product-sales")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="developer"', response.get_data(as_text=True))

    def test_ordinary_user_keeps_own_identity_and_manual_store(self):
        response = self.client.get("/ai/developer-product-sales")
        source = response.get_data(as_text=True)
        self.assertNotIn('id="developer"', source)
        self.assertIn('placeholder="请输入店铺号"', source)

    def test_signed_switched_identity_controls_selection(self):
        with self.app.test_request_context():
            session.update(feishu_user_id="real_ai", feishu_user_name="杨悦")
            g.permission_debug_state = {"user_name": "普通用户", "departments": ["运营一部"]}
            self.assertFalse(module._can_select_developer())
        with self.app.test_request_context():
            session.update(feishu_user_id="real", feishu_user_name="普通用户")
            g.permission_debug_state = {"user_name": "模拟AI成员", "departments": ["流程与AI部"]}
            self.assertTrue(module._can_select_developer())

    def test_session_switched_identity_does_not_inherit_ai_membership(self):
        self.departments.return_value = [{"name": "流程与AI部"}]
        with self.app.test_request_context():
            session.update(feishu_user_id="real_ai", feishu_user_name="AI成员",
                           permission_debug_user_name="普通用户", permission_debug_departments=["运营一部"])
            self.assertFalse(module._can_select_developer())

    def test_department_lookup_failure_and_invalid_department_do_not_grant_selection(self):
        self.departments.return_value = [{"name": "流程与AI部", "status": "invalid"}]
        with self.app.test_request_context():
            session.update(feishu_user_id="member", feishu_user_name="普通用户")
            self.assertFalse(module._can_select_developer())
        self.departments.side_effect = RuntimeError("lookup failed")
        with self.app.test_request_context():
            session.update(feishu_user_id="member", feishu_user_name="普通用户")
            self.assertFalse(module._can_select_developer())

    @patch.object(module, "_load_developers")
    def test_options_forbidden_for_ordinary_users(self, load_developers):
        response = self.client.get("/api/ai/developer-product-sales/options")
        self.assertEqual(response.status_code, 403)
        load_developers.assert_not_called()

    @patch.object(module, "_load_developer_stores", return_value=[{"store": 37, "name": "示例店铺"}])
    @patch.object(module, "_load_developers", return_value=["陈梓琪", "其他开发人"])
    def test_options_return_selected_developer_stores(self, developers, stores):
        self.login("杨悦")
        response = self.client.get("/api/ai/developer-product-sales/options?developer=陈梓琪")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["developer"], "陈梓琪")
        self.assertEqual(data["stores"], [{"store": 37, "name": "示例店铺"}])
        stores.assert_called_once_with("陈梓琪")

    @patch.object(module, "_load_developer_stores")
    @patch.object(module, "_load_developers", return_value=["陈梓琪"])
    def test_unknown_developer_is_rejected(self, developers, stores):
        self.login("杨悦")
        response = self.client.get("/api/ai/developer-product-sales/options?developer=不存在")
        self.assertEqual(response.status_code, 400)
        stores.assert_not_called()

    @patch.object(module, "_query_sales")
    def test_ordinary_user_cannot_forge_developer(self, query_sales):
        response = self.client.get("/api/ai/developer-product-sales?developer=其他人&store=37&start=2026-10-01&end=2026-10-02")
        self.assertEqual(response.status_code, 403)
        query_sales.assert_not_called()

    @patch.object(module, "_query_sales", return_value={"developer": "普通开发人", "store": 82})
    def test_ordinary_user_can_query_own_sales(self, query_sales):
        response = self.client.get("/api/ai/developer-product-sales?store=82&start=2026-10-01&end=2026-10-02")
        self.assertEqual(response.status_code, 200)
        query_sales.assert_called_once_with("普通开发人", 82, date(2026, 10, 1), date(2026, 10, 2))

    @patch.object(module, "_query_sales", return_value={"developer": "陈梓琪", "store": 37})
    @patch.object(module, "_load_developer_stores", return_value=[{"store": 37, "name": "示例店铺"}])
    def test_selected_developer_and_auto_store_are_used(self, stores, query_sales):
        self.login("杨悦")
        response = self.client.get("/api/ai/developer-product-sales?developer=陈梓琪&start=2026-10-01&end=2026-10-02")
        self.assertEqual(response.status_code, 200)
        query_sales.assert_called_once_with("陈梓琪", 37, date(2026, 10, 1), date(2026, 10, 2))

    @patch.object(module, "_query_sales")
    @patch.object(module, "_load_developer_stores", return_value=[{"store": 37, "name": "示例店铺"}])
    def test_unmatched_store_is_rejected(self, stores, query_sales):
        self.login("杨悦")
        response = self.client.get("/api/ai/developer-product-sales?developer=陈梓琪&store=82&start=2026-10-01&end=2026-10-02")
        self.assertEqual(response.status_code, 400)
        query_sales.assert_not_called()

    @patch.object(module, "_query_sales")
    @patch.object(module, "_load_developer_stores", return_value=[])
    def test_missing_store_is_reported_without_querying_sales(self, stores, query_sales):
        self.login("杨悦")
        response = self.client.get("/api/ai/developer-product-sales?developer=未匹配&start=2026-10-01&end=2026-10-02")
        self.assertEqual(response.status_code, 400)
        self.assertIn("没有匹配店铺", response.get_json()["message"])
        query_sales.assert_not_called()

    @patch.object(module.pytds, "connect")
    def test_store_lookup_uses_dictionary_store_and_parameterized_developer(self, connect):
        cursor = MagicMock()
        cursor.fetchall.return_value = [(37, " 示例店铺 "), (82, None)]
        connect.return_value.__enter__.return_value.cursor.return_value = cursor
        self.assertEqual(module._load_developer_stores("开发人'"), [
            {"store": 37, "name": "示例店铺"}, {"store": 82, "name": ""}])
        sql, params = cursor.execute.call_args.args
        self.assertIn("dbo.PinPaiDianPu", sql)
        self.assertIn("zd.Dian = dp.Dian", sql)
        self.assertNotIn("开发人'", sql)
        self.assertEqual(params, {"developer": "开发人'"})

    def test_login_is_still_required(self):
        with self.client.session_transaction() as state:
            state.clear()
        response = self.client.get("/api/ai/developer-product-sales/options", base_url="https://example.com")
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
