import unittest
from unittest.mock import patch

import app as site
from flask import session


class DeferredDashboardTests(unittest.TestCase):
    def test_signed_in_entry_does_not_wait_for_permissions(self):
        with site.app.test_request_context('/dashboard?desktop=1'):
            session['feishu_user_id'] = 'ou_test'
            session['feishu_user_name'] = '测试用户'
            with patch.object(site, '_render_dashboard', side_effect=AssertionError('must not load permissions')):
                response = site.dashboard()
            self.assertEqual(response.status_code, 200)
            self.assertIn('dashboardLoadingStatus', response.get_data(as_text=True))
            self.assertIn('"deferred": true', response.get_data(as_text=True))
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_bootstrap_requires_login(self):
        with site.app.test_request_context('/api/dashboard/bootstrap'):
            response, status = site.dashboard_bootstrap()
            self.assertEqual(status, 401)
            self.assertIn('/feishu/auth', response.get_json()['auth_url'])

    def test_bootstrap_uses_existing_dashboard_permission_path(self):
        with site.app.test_request_context('/api/dashboard/bootstrap'):
            session['feishu_user_id'] = 'ou_test'
            with patch.object(site, '_render_dashboard', return_value='<main>authorized</main>') as render:
                response = site.dashboard_bootstrap()
            render.assert_called_once_with()
            self.assertEqual(response.get_json()['html'], '<main>authorized</main>')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_anonymous_and_mobile_keep_original_login_path(self):
        for path, headers, logged_in in [('/dashboard', {}, False),
                ('/dashboard', {'User-Agent': 'iPhone Mobile'}, True)]:
            with self.subTest(headers=headers), site.app.test_request_context(path, headers=headers):
                if logged_in:
                    session['feishu_user_id'] = 'ou_test'
                with patch.object(site, '_render_dashboard', return_value='original') as render:
                    self.assertEqual(site.dashboard(), 'original')
                render.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
