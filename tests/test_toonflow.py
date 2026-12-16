from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import app as site
from Department.流程与AI部 import toonflow


class ToonflowTests(unittest.TestCase):
    def test_requires_both_department_membership_and_grant(self):
        for member, granted in [(False, True), (True, False), (True, True)]:
            with self.subTest(member=member, granted=granted), site.app.test_request_context(
                '/ai/toonflow/api/settings/get', content_type='application/json'
            ), patch.object(site, '_can_access_ai_workspace', return_value=member), patch.object(
                site.permission_manager, 'check_user_permission', return_value=(granted, '')
            ) as check, patch.object(toonflow, 'proxy', return_value='ok') as proxy:
                site.session['feishu_user_id'] = 'test_toonflow'
                result = site.app.make_response(site.toonflow('api/settings/get'))
                check.assert_called_once_with('test_toonflow', 'ai_dept')
                if member and granted:
                    self.assertEqual(result.status_code, 200)
                    proxy.assert_called_once_with('api/settings/get')
                else:
                    self.assertEqual(result.status_code, 403)
                    proxy.assert_not_called()

    def test_unavailable_install_and_foreign_origin_never_contact_upstream(self):
        with TemporaryDirectory() as directory, patch.object(toonflow, 'HOME', Path(directory)), \
                patch.object(toonflow.requests, 'Session') as session:
            for headers, expected in [({}, 503), ({'Origin': 'https://example.org'}, 403),
                                      ({'Sec-Fetch-Site': 'cross-site'}, 403)]:
                with site.app.test_request_context('/ai/toonflow/api/settings/get', headers=headers):
                    result = site.app.make_response(toonflow.proxy('api/settings/get'))
                    self.assertEqual(result.status_code, expected)
            session.assert_not_called()

    def test_media_range_and_session_isolation(self):
        headers = {
            'Cookie': 'session=private', 'X-Portal-Key': 'untrusted',
            'X-Toonflow-Local-Client': '1', 'Range': 'bytes=2-4',
            'Referer': 'http://localhost/ai/toonflow/', 'X-Toonflow-Workspace': '1',
        }
        upstream = Mock(status_code=206, headers={
            'Content-Type': 'video/mp4', 'Content-Range': 'bytes 2-4/10', 'Content-Length': '3',
            'Set-Cookie': 'session=invalid', 'X-Toonflow-Settings-Revision': '5',
        })
        upstream.iter_content.return_value = iter([b'ab', b'c'])
        path = 'api/workspaces/files/read'
        with TemporaryDirectory() as directory, patch.object(toonflow, 'HOME', Path(directory)), \
                patch.object(toonflow.requests, 'Session') as session, \
                site.app.test_request_context('/ai/toonflow/' + path + '?path=a%2Bb.mp4', headers=headers):
            (Path(directory) / 'proxy.key').write_text('test-only', encoding='ascii')
            client = session.return_value.__enter__.return_value
            client.request.return_value = upstream
            with toonflow.proxy(path) as response:
                self.assertEqual(response.status_code, 206)
                self.assertEqual(response.data, b'abc')
                self.assertEqual(response.headers['Content-Range'], 'bytes 2-4/10')
                self.assertEqual(response.headers['Content-Length'], '3')
                self.assertEqual(response.headers['X-Toonflow-Settings-Revision'], '5')
                self.assertNotIn('Set-Cookie', response.headers)
            upstream.close.assert_called_once()
            self.assertFalse(client.trust_env)
            options = client.request.call_args.kwargs
            self.assertFalse(options['allow_redirects'])
            self.assertEqual(options['params'], b'path=a%2Bb.mp4')
            sent = options['headers']
            self.assertEqual(sent['Range'], 'bytes=2-4')
            self.assertEqual(sent['X-Portal-Key'], 'test-only')
            self.assertEqual(sent['X-Toonflow-Local-Client'], '0')
            self.assertNotIn('Cookie', sent)
