import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from flask import session

import app as site


USER_AGENTS = ['Mozilla/5.0 Windows NT 10.0', 'iPhone Mobile', 'Android Mobile']


class UnifiedPortalPagesTests(unittest.TestCase):
    def test_old_mobile_links_preserve_query_parameters(self):
        for old_path, view, target in [
            ('/dashboard/mobile', site.dashboard_mobile, '/dashboard'),
            ('/dashboard/xiaotu-report-center-mobile', site.dashboard_xiaotu_report_center_mobile.__wrapped__, '/dashboard/xiaotu-report-center'),
        ]:
            with self.subTest(path=old_path), site.app.test_request_context(
                old_path + '?edit_wendangid=report-123&tag=a&tag=b', headers={'User-Agent': 'iPhone Mobile'}
            ):
                response = view()
                self.assertEqual(response.status_code, 302)
                location = urlsplit(response.location)
                self.assertEqual(location.path, target)
                self.assertEqual(parse_qs(location.query), {'edit_wendangid': ['report-123'], 'tag': ['a', 'b']})

    def test_report_center_renders_same_page_and_edit_state_on_all_devices(self):
        bodies = []
        for user_agent in USER_AGENTS:
            with self.subTest(user_agent=user_agent), site.app.test_request_context(
                '/dashboard/xiaotu-report-center?edit_wendangid=report-123', headers={'User-Agent': user_agent}
            ):
                session['feishu_user_id'] = 'ou_test'
                session['feishu_user_name'] = '测试用户'
                with patch.object(site, '_get_feishu_user_access_token', return_value='test-token'):
                    html = site.dashboard_xiaotu_report_center.__wrapped__()
                self.assertIn('report-123', html)
                self.assertIn('quickExportReportsBtn', html)
                self.assertIn('report-settings', html)
                bodies.append(html)
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(bodies[0], bodies[2])

    def test_report_center_requires_authorization_on_all_devices(self):
        for user_agent in USER_AGENTS:
            with self.subTest(user_agent=user_agent), site.app.test_request_context(
                '/dashboard/xiaotu-report-center', headers={'User-Agent': user_agent}
            ):
                session['feishu_user_id'] = 'ou_test'
                with patch.object(site, '_get_feishu_user_access_token', return_value=''):
                    response = site.dashboard_xiaotu_report_center.__wrapped__()
                self.assertEqual(response.status_code, 302)
                self.assertEqual(urlsplit(response.location).path, '/feishu/auth')
                self.assertEqual(session['post_auth_redirect'], '/dashboard/xiaotu-report-center')

    def test_report_edit_returns_unified_entry_on_all_devices(self):
        for user_agent in USER_AGENTS:
            with self.subTest(user_agent=user_agent), site.app.test_request_context(
                '/api/xiaotu/report_prepare_edit', method='POST', json={'wendangid': 'report-123'},
                headers={'User-Agent': user_agent},
            ):
                session['feishu_user_id'] = 'ou_test'
                session['feishu_user_name'] = '测试用户'
                with patch.object(site._report_status, 'reserve_recall', return_value=None), \
                     patch.object(site, '_xiaotu_get_report_row', return_value={'xingming': '测试用户'}), \
                     patch.object(site, '_xiaotu_get_report_delivery_status', return_value={'can_recall_edit': True}), \
                     patch.object(site, '_xiaotu_collect_report_card_message_entries', return_value=[]), \
                     patch.object(site, '_xiaotu_forget_report_card_messages'), \
                     patch.object(site, '_xiaotu_set_report_edit_ready_session'):
                    result = site.api_xiaotu_report_prepare_edit.__wrapped__().get_json()
                self.assertTrue(result['success'])
                self.assertEqual(result['data']['redirect_url'], '/dashboard/xiaotu-report-center?edit_wendangid=report-123')

    def test_restore_identity_uses_unified_dashboard_for_old_mobile_parameter(self):
        with site.app.test_request_context('/permission/debug/clear?mobile=1'):
            session['feishu_user_id'] = 'ou_test'
            session['permission_debug_user_name'] = '模拟用户'
            response = site.permission_debug_clear()
            self.assertEqual(response.location, '/dashboard')
            self.assertNotIn('permission_debug_user_name', session)


if __name__ == '__main__':
    unittest.main()
