import unittest
from unittest.mock import Mock

from flask import Flask, Response, request, session

from core.portal_session_pages import attach_workspace_resume
from Department.视觉设计部.portal_links import visual_design_image_tool


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.app.add_url_rule('/example', 'example', lambda: '')

    def render(self, user='one', *, agent='Lark', debug=False, headers=None, method='GET', status=200):
        with self.app.test_request_context('/example', method=method, headers={'User-Agent': agent, **(headers or {})}):
            session['feishu_user_id'] = user
            response = Response('<html><head></head><body></body></html>', status=status,
                                headers={'Cache-Control': 'no-store'}, mimetype='text/html')
            return attach_workspace_resume(response, request=request, session=session, identity=lambda: {'enabled': debug})

    def test_owner_is_scoped_to_signed_in_feishu_document(self):
        first = self.render()
        self.assertEqual(first.headers['Cache-Control'], 'no-store')
        self.assertIn(b'workspace_resume.js', first.data)
        self.assertRegex(first.get_data(as_text=True), r'data-owner="[a-f0-9]{32}"')
        self.assertEqual(first.data, self.render(agent='Feishu').data)
        self.assertEqual(first.data, self.render(agent='Chrome', headers={'X-Lark-Open-Id': 'one'}).data)
        self.assertNotEqual(first.data, self.render('two').data)
        for options in [dict(user=''), dict(debug=True), dict(agent='Chrome'), dict(method='POST'),
                        dict(status=403), dict(headers={'Sec-Fetch-Dest': 'iframe'})]:
            with self.subTest(**options):
                self.assertNotIn(b'workspace_resume.js', self.render(**options).data)

    def test_xiaoha_uses_fresh_entry_and_only_relays_a_tool_name(self):
        for feature in ['jimeng_hd_upscale', 'hd_batch', 'evil&auth_token=old', '../other', 'x' * 100, '']:
            with self.subTest(feature=feature), self.app.test_request_context(
                '/example', query_string={'feature': feature, 'auth_user': 'old', 'auth_token': 'old'},
            ):
                result = visual_design_image_tool(
                    _build_lashforge_entry_url=lambda name: '/lashforge/?auth_token=fresh',
                    _ensure_lashforge_watchdog_started=Mock(), _is_feishu_request=lambda: True,
                    _is_lashforge_reachable=lambda **kw: True, _normalize_feishu_user_name=Mock(),
                    redirect=lambda url: url, render_template=Mock(), request=request, session=session,
                )
                tail = '&feature=' + feature if feature in ('jimeng_hd_upscale', 'hd_batch') else ''
                self.assertEqual(result, '/lashforge/?auth_token=fresh' + tail)
