import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import app as site
from core import dashboard_spark as spark
import requests


class DashboardChatTests(unittest.TestCase):
    def test_anonymous_user_returns_to_chat_after_login(self):
        with site.app.test_request_context('/dashboard/ai-chat'):
            site.session.clear()
            response = site.dashboard_ai_chat()
            self.assertEqual(response.status_code, 302)
            location = urlsplit(response.location)
            self.assertEqual(location.path, site.url_for('feishu_auth'))
            self.assertEqual(parse_qs(location.query)['next'], ['/dashboard/ai-chat'])

    def test_history_is_scoped_to_signed_in_and_switched_identity(self):
        def render(user_id, name='', open_id=''):
            with site.app.test_request_context('/dashboard/ai-chat'):
                site.session.update(feishu_user_id=user_id, feishu_user_name='原始用户')
                state = {'current_user_name': name, 'current_user_open_id': open_id}
                with patch.object(site, '_permission_debug_session_state', return_value=state):
                    response = site.dashboard_ai_chat()
                self.assertTrue(response.cache_control.no_store)
                self.assertTrue(response.cache_control.private)
                body = response.get_data(as_text=True)
                self.assertIn(name or '原始用户', body)
                self.assertNotIn(user_id, body)
                self.assertIn('NVIDIA DGX Spark', body)
                self.assertIn('不联网搜索', body)
                self.assertNotIn('预览模式', body)
                self.assertNotIn('SPARK_API_KEY', body)
                self.assertNotIn(spark.BASE_URL, body)
                self.assertIn('href="/dashboard"', body)
                return re.search(r'data-history-key="([a-f0-9]{64})"', body).group(1)

        original = render('ou_chat_test_a')
        self.assertEqual(original, render('ou_chat_test_a'))
        self.assertNotEqual(original, render('ou_chat_test_b'))
        self.assertNotEqual(original, render('ou_chat_test_a', '切换用户', 'ou_chat_test_c'))
        self.assertNotEqual(render('ou_chat_test_a', '甲'), render('ou_chat_test_a', '乙'))


class SparkTests(unittest.TestCase):
    def setUp(self):
        # Never access a live model or a real secret in regression tests.
        self.enterContext(patch.object(spark, 'env', side_effect=lambda key, default='': {
            'SPARK_API_KEY': 'test-key'
        }.get(key, default)))
        self.enterContext(patch.object(site, '_chat_identity', return_value=('测试用户', 'test-owner')))
        session = self.enterContext(patch.object(spark.requests, 'Session'))
        self.http = session.return_value.__enter__.return_value
        self.http.headers = {}
        self.upstream = self.http.post.return_value
        self.upstream.status_code = 200
        self.upstream.headers = {'Content-Type': 'text/event-stream'}
        self.turn = {'role': 'user', 'content': '你好'}

    def call(self, body=None, *, signed_in=True, identity='test-owner', site_header='same-origin', check=False):
        path = '/api/dashboard/ai-chat'
        headers = {'X-Chat-Identity': identity, 'Sec-Fetch-Site': site_header}
        options = {'method': 'GET'} if check else {'method': 'POST', 'json': body if body is not None else {'messages': [self.turn]}}
        with site.app.test_request_context(path + ('/status' if check else ''), headers=headers, **options):
            if signed_in:
                site.session['feishu_user_id'] = 'test-user'
            return site.dashboard_ai_service()

    def test_guard_before_network(self):
        self.assertEqual(self.call(signed_in=False).status_code, 401)
        self.assertEqual(self.call(check=True, signed_in=False).status_code, 401)
        self.assertEqual(self.call(identity='previous').status_code, 403)
        self.assertEqual(self.call(site_header='cross-site').status_code, 403)
        for body in ([], {}, {'messages': []}, {'messages': [self.turn], 'model': 'other'},
                     {'messages': [{'role': 'system', 'content': 'a'}]}, {'messages': [self.turn] * 201},
                     {'messages': [self.turn] * 3}, {'messages': [{'role': 'user', 'content': ' '}]}):
            self.assertEqual(self.call(body).status_code, 400)
        self.assertEqual(self.call({'messages': [{'role': 'user', 'content': 'a' * 1048576}]}).status_code, 413)
        self.http.post.assert_not_called()
        self.http.get.assert_not_called()

    def test_status_only_exposes_availability(self):
        upstream = self.http.get.return_value
        upstream.status_code = 200
        upstream.json.return_value = {'data': [{'id': spark.MODEL}, {'id': 'other'}]}
        self.assertEqual(self.call(check=True).json, {'available': True})
        upstream.json.return_value = {'data': []}
        self.assertEqual(self.call(check=True).status_code, 503)

    def test_stream_filters_reasoning_and_uses_fixed_model(self):
        self.upstream.iter_lines.return_value = [
            b': ping', b'data: {"choices":[{"delta":{"reasoning":"private"}}]}',
            'data: {"choices":[{"delta":{"content":"中文"}}]}'.encode(),
            b'data: {"choices":[{"delta":{"content":"!"}}]}', b'data: [DONE]']
        history = [self.turn, {'role': 'assistant', 'content': '回答'}, self.turn]
        result = self.call({'messages': history})
        self.assertEqual(result.mimetype, 'text/event-stream')
        self.assertTrue(result.cache_control.no_store)
        self.assertEqual(result.headers['X-Accel-Buffering'], 'no')
        events = result.get_data(as_text=True).strip().split('\n\n')
        self.assertEqual(events[-1], 'data: [DONE]')
        self.assertEqual([json.loads(line[6:]) for line in events[:-1]], [{'content': '中文'}, {'content': '!'}])
        self.assertTrue(self.upstream.close.called)
        args, options = self.http.post.call_args
        self.assertEqual(args, (spark.BASE_URL + '/chat/completions',))
        self.assertFalse(options['allow_redirects'])
        self.assertTrue(options.get('verify', True))
        self.assertFalse(self.http.trust_env)
        self.assertEqual(self.http.headers['Authorization'], 'Bearer test-key')
        payload = json.loads(options['data'])
        self.assertEqual(payload['model'], 'gpt-oss:120b')
        self.assertTrue(payload['stream'])
        self.assertEqual(payload['messages'][1:], history)
        self.assertNotIn('tools', payload)

    def test_failure_messages_dont_echo_upstream(self):
        self.upstream.text = 'do-not-forward'
        for status, expected in ((302, 502), (401, 502), (429, 429), (503, 502)):
            self.upstream.status_code = status
            result = self.call()
            self.assertEqual(result.status_code, expected)
            self.assertNotIn('do-not-forward', result.get_data(as_text=True))
        self.http.post.side_effect = requests.Timeout('do-not-forward')
        self.assertEqual(self.call().status_code, 504)

    def test_unexpected_eof_and_cancel(self):
        self.upstream.iter_lines.return_value = [b'data: {"choices":[{"delta":{"content":"hi"}}]}']
        self.assertIn('中断', self.call().get_data(as_text=True))
        self.upstream.close.reset_mock()
        stream = self.call()
        next(iter(stream.response))
        stream.close()
        self.assertTrue(self.upstream.close.called)
