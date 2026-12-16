import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from Department.流程与AI部 import toonflow_models as models
from tests.test_canvas_api_proxy import FakeHandler, fake_site


class ToonflowModelTests(unittest.TestCase):
    def setUp(self):
        self.site = fake_site()
        self.site.load_ark_api_key = lambda: 'private-key'
        self.site.INFINITE_CANVAS_TEXT_MODELS = ('team-chat',)
        self.site.OMNIA_IMAGE_MODEL_LABELS = {'nano': 'Nano Banana'}
        self.enterContext(patch.object(models, 'model_token', return_value='service-only'))
        self.enterContext(patch.object(models, 'video_key', return_value='private-key'))
        self.enterContext(patch.object(models, 'ai_runtime_config', return_value={
            'text_model': 'team/text', 'vision_model': 'team/vision',
            'base_url': 'https://example.invalid/v1', 'api_key': 'private-key',
        }))

    def test_catalog_does_not_expose_keys(self):
        handler = FakeHandler(token='Bearer service-only')
        handler.client_address = ('127.0.0.1', 1234)
        models.serve(handler, self.site, 'catalog')
        self.assertEqual(handler.status, 200)
        self.assertEqual([model['id'] for model in handler.json['text']], ['team/text', 'team/vision', 'team-chat'])
        self.assertEqual([model['type'] for model in handler.json['media']], ['image', 'image', 'video', 'video'])
        self.assertNotIn('private-key', json.dumps(handler.json))
        self.assertNotIn('service-only', json.dumps(handler.json))
        self.site.load_omnia_api_key = lambda: ''
        self.site.load_ark_api_key = lambda: ''
        models.video_key.return_value = ''
        self.assertEqual(models.catalog(self.site)['media'], [])

    def test_denies_foreign_clients_and_invalid_service_token(self):
        for peer, token in [('127.0.0.1', 'wrong'), ('192.0.2.1', 'service-only')]:
            with self.subTest(peer=peer):
                handler = FakeHandler(token='Bearer ' + token)
                handler.client_address = (peer, 1234)
                models.serve(handler, self.site, 'catalog')
                self.assertEqual(handler.status, 403)

    def test_text_refusal_preserves_rate_limit_and_never_replays_in_adapter(self):
        for reason, hint, expected in [
            ('TPM limit reached', '12', 12),
            ('too many requests', 'invalid', 0),
            ('too many requests', 'Thu, 01 Jan 1970 00:01:30 GMT', 60),
            ('insufficient_quota', '30', None),
            ('daily limit reached', '30', None),
        ]:
            with self.subTest(reason=reason, hint=hint), patch.object(models.requests, 'post') as post, \
                    patch.object(models.time, 'time', return_value=30):
                handler = FakeHandler({'model': 'team/text', 'stream': True}, token='Bearer service-only')
                handler.client_address = ('127.0.0.1', 1234)
                upstream = post.return_value.__enter__.return_value
                upstream.status_code = 429
                upstream.headers = {'Retry-After': hint}
                upstream.json.return_value = {'error': {'message': reason + ' private-key'}}
                models.serve(handler, self.site, 'chat/completions')
                post.assert_called_once()
                self.assertEqual(handler.status, 429)
                self.assertNotIn('private-key', str(handler.json))
                self.assertFalse(handler._canvas_response_started)
                error = handler.json['error']
                self.assertEqual(error.get('retry_after'), expected)
                self.assertEqual(error.get('code') == 'rate_limit_exceeded', expected is not None)

    def test_text_stream_uses_the_configured_model_and_url(self):
        handler = FakeHandler()
        with patch.object(models.requests, 'post') as post:
            with self.assertRaises(models.CanvasRequestError):
                models.stream_text(handler, self.site, {'model': 'unconfigured'})
            post.assert_not_called()
            upstream = post.return_value.__enter__.return_value
            upstream.status_code = 200
            upstream.headers = {'Content-Type': 'text/event-stream'}
            upstream.iter_content.return_value = [b'data: hello\n\n', b'data: [DONE]\n\n']
            models.stream_text(handler, self.site, {'model': 'team/text', 'stream': True})
            self.assertEqual(post.call_args.args[0], 'https://example.invalid/v1/chat/completions')
            self.assertEqual(handler.wfile.getvalue(), b'data: hello\n\ndata: [DONE]\n\n')
            self.assertFalse(post.call_args.kwargs['allow_redirects'])

    def test_image_reference_and_ratio_use_xiaoha(self):
        model = models.catalog(self.site)['media'][0]
        image = {'type': 'base64', 'mimeType': 'image/png', 'data': base64.b64encode(b'input').decode()}
        reply = models.generate_image(self.site, {'prompt': 'example', 'images': [image], 'ratio': '3:2'}, model)
        call = self.site.call_omnia_sync_image_api.call_args
        self.assertEqual(call.args[2][0]['data'], b'input')
        width, height = map(int, call.kwargs['size'].split('x'))
        self.assertEqual(2 * width, 3 * height)
        self.assertEqual(reply['assets'][0]['type'], 'base64')

    def test_video_poll_only_accepts_original_receipt_and_never_resubmits(self):
        body = {'model': models.MODEL_SEEDANCE_2_FAST, 'prompt': '{{ref 1}}', 'resolution': '1080p',
                'referenceOrder': [{'type': 'image', 'index': 0}],
                'images': [{'type': 'base64', 'mimeType': 'image/png', 'data': 'AQID'}]}
        with patch.object(models.requests, 'post') as submit, patch.object(models.requests, 'get') as poll:
            with self.assertRaises(models.CanvasRequestError):
                models.video_task(body)
            submit.assert_not_called()
            body['resolution'] = '720p'
            submit.return_value = SimpleNamespace(status_code=200, json=lambda: {'id': 'job-1'})
            receipt = models.video_task(body)
            self.assertEqual(submit.call_args.kwargs['json']['content'][0]['text'], '图片1')
            self.assertEqual(submit.call_args.kwargs['json']['content'][1]['role'], 'reference_image')
            with self.assertRaises(models.CanvasRequestError):
                models.video_task(dict(receipt, taskId='job-2'), poll=True)
            poll.assert_not_called()
            poll.return_value = SimpleNamespace(status_code=200, json=lambda: {'status': 'running'})
            self.assertTrue(models.video_task(receipt, poll=True)['pending'])
            poll.return_value.json = lambda: {'status': 'succeeded', 'content': {'video_url': 'https://example.invalid/v.mp4'}}
            self.assertEqual(models.video_task(receipt, poll=True)['assets'][0]['mediaType'], 'video')
            self.assertEqual(submit.call_count, 1)
