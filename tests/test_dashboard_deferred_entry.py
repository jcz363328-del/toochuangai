import unittest
from unittest.mock import patch

import app as site
from flask import session


class DeferredDashboardTests(unittest.TestCase):
    def test_signed_in_entry_does_not_wait_for_permissions(self):
        for path, view in [('/', site.index), ('/dashboard', site.dashboard), ('/dashboard?desktop=1', site.dashboard)]:
            bodies = []
            for user_agent in ['Mozilla/5.0 Windows NT 10.0', 'iPhone Mobile', 'Android Mobile']:
                with self.subTest(path=path, user_agent=user_agent), site.app.test_request_context(path, headers={'User-Agent': user_agent}):
                    session['feishu_user_id'] = 'ou_test'
                    session['feishu_user_name'] = '测试用户'
                    with patch.object(site, '_render_dashboard', side_effect=AssertionError('must not load permissions')):
                        response = view()
                    self.assertEqual(response.status_code, 200)
                    body = response.get_data(as_text=True)
                    self.assertIn('dashboardLoadingStatus', body)
                    self.assertIn('id="dashboardIntro"', body)
                    self.assertIn('/static/branding/connection-logo-motion.svg', body)
                    self.assertIn('"deferred": true', body)
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    bodies.append(body)
            self.assertEqual(bodies[0], bodies[1])
            self.assertEqual(bodies[0], bodies[2])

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

    def test_anonymous_devices_share_login_path(self):
        for user_agent in ['Mozilla/5.0 Windows NT 10.0', 'iPhone Mobile', 'Android Mobile']:
            with self.subTest(user_agent=user_agent), site.app.test_request_context('/dashboard', headers={'User-Agent': user_agent}):
                with patch.object(site, '_render_dashboard', return_value='original') as render:
                    self.assertEqual(site.dashboard(), 'original')
                render.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
