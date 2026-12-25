import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import requests

from department_permissions import FeishuPermissionManager


class PermissionUserSearchPerformanceTests(unittest.TestCase):
    @patch("department_permissions.pytds.connect")
    def test_permission_refresh_can_resolve_saved_member_when_feishu_is_unavailable(self, connect):
        cursor = connect.return_value.cursor.return_value
        cursor.fetchone.return_value = ("ou_fixture", "测试成员")
        manager = FeishuPermissionManager()
        manager.get_user_info_by_user_id = Mock(return_value=None)
        manager.get_user_departments = Mock(return_value=[])
        result = manager.search_user_by_id_or_email("ou_fixture")
        self.assertEqual(result["user_id"], "ou_fixture")
        self.assertEqual(
            cursor.execute.call_args.args[1],
            (1, "ou_fixture", 1, "ou_fixture", 1, "ou_fixture", 1, "ou_fixture"),
        )
        self.assertIn("dbo.feishu_id_tc", cursor.execute.call_args.args[0])

    @patch("department_permissions.pytds.connect")
    def test_chinese_name_uses_local_mapping_before_feishu(self, connect):
        cursor = Mock()
        cursor.fetchone.return_value = ("ou_test_user", "蔡晶")
        connection = Mock()
        connection.cursor.return_value = cursor
        connect.return_value = connection

        manager = FeishuPermissionManager()
        manager.get_user_info_by_user_id = Mock(
            side_effect=AssertionError("中文姓名不应先请求飞书用户详情")
        )
        manager.get_user_departments = Mock(
            return_value=[{"name": "AI部"}]
        )

        result = manager.search_user_by_id_or_email("蔡晶")

        self.assertEqual(result["user_id"], "ou_test_user")
        self.assertEqual(result["name"], "蔡晶")
        self.assertEqual(result["departments"], ["AI部"])
        self.assertIn("dbo.feishu_id_tc", cursor.execute.call_args.args[0])
        manager.get_user_info_by_user_id.assert_not_called()
        manager.get_user_departments.assert_called_once_with("ou_test_user")
        connection.close.assert_called_once()

    @patch("department_permissions.requests.Session")
    def test_feishu_requests_reuse_connection_and_keep_auth_per_request(self, session_factory):
        http = session_factory.return_value
        manager = FeishuPermissionManager()

        manager._feishu_request("GET", "https://open.feishu.cn/test", headers={'Authorization': 'Bearer one'})
        manager._feishu_request("GET", "https://open.feishu.cn/test", headers={'Authorization': 'Bearer two'}, timeout=3)

        session_factory.assert_called_once_with()
        self.assertEqual(http.request.call_count, 2)
        self.assertEqual(http.request.call_args_list[0].kwargs['timeout'], 8)
        self.assertEqual(http.request.call_args_list[0].kwargs['headers'], {'Authorization': 'Bearer one'})
        http.request.assert_called_with(
            method="GET",
            url="https://open.feishu.cn/test",
            headers={'Authorization': 'Bearer two'},
            timeout=3,
        )
        http.headers.update.assert_not_called()

    def test_http_sessions_are_thread_local_and_respect_environment_proxy(self):
        manager = FeishuPermissionManager()
        main = manager._feishu_http_session()
        self.addCleanup(main.close)
        self.assertTrue(main.trust_env)
        with ThreadPoolExecutor(max_workers=1) as executor:
            worker = executor.submit(manager._feishu_http_session).result()
            self.addCleanup(worker.close)
            self.assertIsNot(main, worker)
            self.assertIs(worker, executor.submit(manager._feishu_http_session).result())

    @patch("department_permissions.requests.Session")
    def test_proxy_error_retries_with_separate_direct_pool(self, session_factory):
        proxied, direct = Mock(), Mock()
        session_factory.side_effect = [proxied, direct]
        proxied.request.side_effect = requests.exceptions.ProxyError('offline')
        manager = FeishuPermissionManager()
        result = manager._feishu_request('GET', 'https://open.feishu.cn/test')
        self.assertIs(result, direct.request.return_value)
        self.assertFalse(direct.trust_env)
        direct.request.assert_called_once_with(method='GET', url='https://open.feishu.cn/test', timeout=8)

    @patch("department_permissions.requests.Session")
    def test_non_proxy_errors_do_not_retry_authorization_code_exchange(self, session_factory):
        session_factory.return_value.request.side_effect = requests.exceptions.Timeout()
        manager = FeishuPermissionManager()
        with self.assertRaises(requests.exceptions.Timeout):
            manager._feishu_request('POST', 'https://open.feishu.cn/test')
        self.assertEqual(session_factory.return_value.request.call_count, 1)

    def test_direct_department_match_skips_unnecessary_hierarchy_queries(self):
        manager = FeishuPermissionManager()
        manager._resolve_effective_departments = Mock(return_value=(['流程与AI部'], False))
        manager._resolve_effective_department_rows = Mock(return_value=[])
        manager._get_tree_inherited_departments = Mock(side_effect=AssertionError('No hierarchy lookup needed'))
        allowed, _ = manager._check_direct_permission_row(
            {'function_name': 'tool', 'bumen': '流程与AI部'}, {'valid_departments': ['流程与AI部']})
        self.assertTrue(allowed)
        manager._get_tree_inherited_departments.assert_not_called()


if __name__ == "__main__":
    unittest.main()
