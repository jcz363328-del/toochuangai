import hashlib
import unittest
from unittest.mock import Mock, patch

from flask import Flask
from innovation import feishu_voice as bridge
from innovation import voice_assistant as voice


class FeishuVoiceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = 'test-only'
        self.app.add_url_rule('/config', view_func=voice.voice_config)
        self.app.add_url_rule('/sign', view_func=bridge.voice_feishu_config, methods=['POST'])
        self.app.add_url_rule('/diagnostic', view_func=bridge.voice_feishu_diagnostic, methods=['POST'])
        self.client = self.app.test_client()
        self.settings = patch.object(bridge, 'get_feishu_config', return_value={
            'app_id': 'test-app', 'app_secret': 'server-only-secret'})
        self.settings.start(); self.addCleanup(self.settings.stop)
        bridge._cached_ticket = None
        voice._requests.clear()
        with self.client.session_transaction() as state:
            state['feishu_user_id'] = 'test-user'
            state['feishu_identity_app_id'] = 'test-app'
            state['innovation_voice_csrf'] = 'test-csrf'
        self.headers = {'X-Voice-CSRF': 'test-csrf', 'Origin': 'http://localhost'}

    def sign(self, url='http://localhost/innovation/manage?section=meeting-draw&x=%E4%B8%AD#anchor'):
        return self.client.post('/sign', json={'url': url}, headers=self.headers)

    def responses(self):
        return [Mock(status_code=200, json=lambda: {'code': 0, 'tenant_access_token': 'private-token'}),
                Mock(status_code=200, json=lambda: {'code': 0, 'data': {'ticket': 'private-ticket', 'expire_in': 7200}})]

    def test_diagnostic_logs_only_numeric_code_and_requires_authentication_and_csrf(self):
        body = {'stage': 'config', 'code': 333448, 'message': 'private-ticket server-only-secret'}
        with self.assertLogs(self.app.logger, level='WARNING') as logs:
            result = self.client.post('/diagnostic', json=body, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertIn('stage=config code=333448', '\n'.join(logs.output))
        self.assertNotIn('private-ticket', '\n'.join(logs.output))
        self.assertNotIn('server-only-secret', '\n'.join(logs.output))
        self.assertEqual(self.client.post('/diagnostic', json=body).status_code, 403)
        with self.client.session_transaction() as state:
            state.clear()
        self.assertEqual(self.client.post('/diagnostic', json=body, headers=self.headers).status_code, 401)

    def test_diagnostic_rejects_arbitrary_stages_and_non_numeric_codes(self):
        for body in [None, [], {'stage': 'private-ticket', 'code': 333448},
                     {'stage': 'config', 'code': True}, {'stage': 'config', 'code': '333448'},
                     {'stage': 'config', 'code': 10**10}]:
            with self.subTest(body=body), patch.object(self.app.logger, 'warning') as log:
                self.assertEqual(self.client.post('/diagnostic', json=body, headers=self.headers).status_code, 400)
                log.assert_not_called()

    def test_signing_preserves_url_and_uses_milliseconds_unique_nonces_and_cached_ticket(self):
        url = 'http://localhost/innovation/manage?b=%E4%B8%AD&a=2'
        with patch.object(bridge.requests, 'post', side_effect=self.responses()) as remote:
            first = self.sign(url + '#fragment'); second = self.sign(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(remote.call_count, 2)
        params = first.get_json()
        self.assertGreater(params['timestamp'], 10**12)
        self.assertNotEqual(params['nonceStr'], second.get_json()['nonceStr'])
        expected = f"jsapi_ticket=private-ticket&noncestr={params['nonceStr']}&timestamp={params['timestamp']}&url={url}"
        self.assertEqual(params['signature'], hashlib.sha1(expected.encode()).hexdigest())
        self.assertEqual(params['appId'], 'test-app')
        self.assertEqual(first.headers['Cache-Control'], 'no-store')
        for sensitive in ['server-only-secret', 'private-token', 'private-ticket']:
            self.assertNotIn(sensitive, first.get_data(as_text=True))
        self.assertEqual(remote.call_args.kwargs['headers']['Authorization'], 'Bearer private-token')
        self.assertFalse(remote.call_args.kwargs['allow_redirects'])

    def test_authentication_csrf_and_app_identity(self):
        with patch.object(bridge.requests, 'post') as remote:
            self.assertEqual(self.client.post('/sign', json={'url': 'http://localhost/innovation/'}).status_code, 403)
            with self.client.session_transaction() as state:
                state['feishu_identity_app_id'] = 'different-app'
            self.assertEqual(self.sign().status_code, 403)
            with self.client.session_transaction() as state:
                state.clear()
            self.assertEqual(self.sign().status_code, 401)
            remote.assert_not_called()

    def test_foreign_or_invalid_urls_never_reach_provider(self):
        with patch.object(bridge.requests, 'post') as remote:
            for url in [None, 4, 'https://localhost/innovation/', 'http://elsewhere.test/innovation/',
                        'http://localhost:80@elsewhere.test/innovation/', 'http://localhost/ai/',
                        'http://localhost/innovation-not-a-page', 'http://localhost:99999/innovation/',
                        'http://localhost/innovation/\n', 'http://localhost/innovation/\\x', 'x' * 4097]:
                with self.subTest(url=url):
                    self.assertEqual(self.sign(url).status_code, 400)
            self.headers['Origin'] = 'https://elsewhere.test'
            self.assertEqual(self.sign().status_code, 400)
            remote.assert_not_called()

    def test_ticket_expiry_and_secret_rotation_refetch(self):
        with patch.object(bridge.requests, 'post', side_effect=self.responses() * 3) as remote:
            self.assertEqual(self.sign().status_code, 200)
            key, ticket, _ = bridge._cached_ticket
            bridge._cached_ticket = (key, ticket, 0)
            self.assertEqual(self.sign().status_code, 200)
            bridge.get_feishu_config.return_value['app_secret'] = 'rotated-secret'
            self.assertEqual(self.sign().status_code, 200)
            self.assertEqual(remote.call_count, 6)

    def test_config_and_provider_errors_do_not_leak_credentials(self):
        with patch.object(bridge.requests, 'post', return_value=Mock(status_code=200, json=lambda: {
                'code': 123, 'msg': 'server-only-secret private-token'})):
            response = self.sign()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('server-only-secret', response.get_data(as_text=True))
        bridge.get_feishu_config.return_value = {}
        self.assertEqual(self.sign().status_code, 503)


if __name__ == '__main__':
    unittest.main()
