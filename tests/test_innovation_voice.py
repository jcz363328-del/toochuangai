import io
import json
import unittest
import wave
from unittest.mock import Mock, patch

from flask import Flask
from innovation import voice_assistant as voice


def wav_bytes(seconds=1, rate=16000, channels=1):
    target = io.BytesIO()
    with wave.open(target, 'wb') as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b'\x10\x00' * int(rate * seconds) * channels)
    return target.getvalue()


class InnovationVoiceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = 'test-only'
        self.app.add_url_rule('/config', view_func=voice.voice_config)
        self.app.add_url_rule('/transcribe', view_func=voice.voice_transcribe, methods=['POST'])
        self.app.add_url_rule('/draft', view_func=voice.voice_draft, methods=['POST'])
        self.client = self.app.test_client()
        self.settings = patch.object(voice, '_config', return_value={
            'base': 'https://provider.invalid/v1', 'key': 'private-test-key', 'model': 'test-model'})
        self.settings.start()
        self.addCleanup(self.settings.stop)
        voice._requests.clear()
        with self.client.session_transaction() as state:
            state['feishu_user_id'] = 'qa-user'
        data = self.client.get('/config').get_json()
        self.headers = {'X-Voice-CSRF': data['csrf']}

    def draft(self, text='人工核对订单很慢，希望自动比对并列出异常订单。'):
        return self.client.post('/draft', json={'text': text}, headers=self.headers)

    def transcribe(self, data=None):
        return self.client.post('/transcribe', data={'audio': (io.BytesIO(wav_bytes() if data is None else data), 'voice.wav')}, headers=self.headers)

    def completion(self, data=None):
        if data is None:
            data = {'title': '自动核单', 'problem': '人工核单慢', 'solution': '自动比对并列出异常订单'}
        return Mock(status_code=200, json=lambda: {'choices': [{'message': {'content': json.dumps(data)}}]})

    def test_authentication_required_for_every_endpoint(self):
        with self.client.session_transaction() as state:
            state.clear()
        with patch.object(voice.requests, 'post') as provider:
            self.assertEqual(self.client.get('/config').status_code, 401)
            self.assertEqual(self.draft().status_code, 401)
            self.assertEqual(self.transcribe().status_code, 401)
            provider.assert_not_called()

    def test_csrf_is_required_and_config_exposes_no_credentials(self):
        result = self.client.get('/config')
        self.assertEqual(result.headers['Cache-Control'], 'no-store')
        self.assertNotIn('private-test-key', result.get_data(as_text=True))
        with patch.object(voice.requests, 'post') as provider:
            self.assertEqual(self.client.post('/draft', json={'text': '测试文本内容'}).status_code, 403)
            self.assertEqual(self.client.post('/transcribe').status_code, 403)
            self.assertEqual(self.client.post('/draft', json={'text': '测试文本内容'}, headers={'X-Voice-CSRF': '错误令牌'}).status_code, 403)
            provider.assert_not_called()

    def test_transcription_uses_normalized_audio_in_memory(self):
        with patch.object(voice.requests, 'post', return_value=Mock(status_code=200, json=lambda: {'text': '<|zh|><|NEUTRAL|>自动核对订单'})) as provider:
            result = self.transcribe()
            self.assertEqual(result.get_json()['text'], '自动核对订单')
            args, kwargs = provider.call_args
            self.assertTrue(args[0].endswith('/audio/transcriptions'))
            self.assertEqual(kwargs['files']['file'][1], wav_bytes())
            self.assertFalse(kwargs['allow_redirects'])
            self.assertEqual(result.headers['Cache-Control'], 'no-store')

    def test_invalid_audio_is_rejected_before_provider(self):
        with patch.object(voice.requests, 'post') as provider:
            for audio in (b'not a wave', wav_bytes(.1), wav_bytes(rate=8000), wav_bytes(channels=2), wav_bytes()[:-30]):
                with self.subTest(length=len(audio)):
                    self.assertEqual(self.transcribe(audio).status_code, 400)
            provider.assert_not_called()

    def test_oversized_audio_is_rejected(self):
        with patch.object(voice.requests, 'post') as provider:
            self.assertEqual(self.transcribe(b'0' * (voice.MAX_AUDIO_BYTES + 1)).status_code, 413)
            provider.assert_not_called()

    def test_silence_and_nontext_provider_responses_are_rejected(self):
        for value in ('', '<|zh|><|nospeech|>', None, {'text': 'bad'}):
            with self.subTest(value=value), patch.object(voice.requests, 'post', return_value=Mock(status_code=200, json=lambda: {'text': value})):
                self.assertEqual(self.transcribe().status_code, 422)

    def test_draft_only_and_missing_information_remains_empty(self):
        draft = {'title': '自动核单', 'problem': '人工核单慢', 'solution': ''}
        with patch.object(voice.requests, 'post', return_value=self.completion(draft)) as provider:
            result = self.draft()
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.get_json()['draft'], {**draft, 'departments': [], 'category': ''})
            self.assertEqual(result.get_json()['missing'], ['solution'])
            self.assertEqual(provider.call_count, 1)
            self.assertEqual(provider.call_args.kwargs['json']['messages'][1]['content'], '人工核对订单很慢，希望自动比对并列出异常订单。')
            self.assertNotIn('tools', provider.call_args.kwargs['json'])

    def test_spoken_departments_and_category_are_validated_and_normalized(self):
        draft = {'title': '自动核单', 'problem': '人工核单慢', 'solution': '自动比对',
                 'departments': ['AI部', '人力资源与行政部', '流程与AI部'], 'category': '工作内容及流程创新'}
        with patch.object(voice.requests, 'post', return_value=self.completion(draft)) as provider:
            response = self.draft('承接部门是AI部和人力资源与行政部，类别是流程创新，人工核单慢，需要自动比对。')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['draft']['departments'], ['流程与AI部', '人力资源与行政部'])
        self.assertEqual(response.get_json()['draft']['category'], '工作内容及流程创新')
        prompt = provider.call_args.kwargs['json']['messages'][0]['content']
        self.assertIn('不根据业务背景猜测', prompt)
        options = self.client.get('/config').get_json()
        self.assertIn('流程与AI部', options['departments'])
        self.assertEqual(options['categories'], voice.VOICE_CATEGORIES)

    def test_unknown_or_malformed_routing_cannot_enter_a_draft(self):
        base = {'title': '自动核单', 'problem': '人工核单慢', 'solution': '自动比对'}
        for routing in ({'departments': 'AI部'}, {'departments': [None]}, {'departments': ['虚构部门']},
                        {'category': '任意类别'}, {'category': None}):
            with self.subTest(routing=routing), patch.object(voice.requests, 'post', return_value=self.completion({**base, **routing})):
                self.assertEqual(self.draft().status_code, 502)

    def test_untrusted_model_output_must_match_schema(self):
        for data in ([], {'title': 'test'}, {'title': 't', 'problem': {}, 'solution': 's'}, {'title': 't'*101, 'problem': 'p', 'solution': 's'}):
            with self.subTest(data=data), patch.object(voice.requests, 'post', return_value=self.completion(data)):
                self.assertEqual(self.draft().status_code, 502)

    def test_model_truncation_is_rejected(self):
        response = self.completion()
        data = response.json(); data['choices'][0]['finish_reason'] = 'length'
        response.json = lambda: data
        with patch.object(voice.requests, 'post', return_value=response):
            self.assertEqual(self.draft().status_code, 502)

    def test_invalid_text_is_rejected_before_provider(self):
        with patch.object(voice.requests, 'post') as provider:
            for value in ('', '短', 'a'*8001, 42, {'bad': 'input'}):
                with self.subTest(value_type=type(value)):
                    self.assertEqual(self.draft(value).status_code, 400)
            provider.assert_not_called()

    def test_provider_failures_do_not_expose_bodies_or_credentials(self):
        with patch.object(voice.requests, 'post', return_value=Mock(status_code=401, text='private-test-key')):
            result = self.draft()
            self.assertEqual(result.status_code, 502)
            self.assertNotIn('private-test-key', result.get_data(as_text=True))
        with patch.object(voice.requests, 'post', side_effect=voice.requests.Timeout('private-test-key')):
            self.assertEqual(self.draft().status_code, 504)

    def test_concurrency_and_per_user_rate_limit(self):
        with patch.object(voice._slots, 'acquire', return_value=False), patch.object(voice.requests, 'post') as provider:
            self.assertEqual(self.draft().status_code, 503)
            provider.assert_not_called()
        voice._requests.clear()
        with patch.object(voice.requests, 'post', return_value=self.completion()) as provider:
            for _ in range(20):
                self.assertEqual(self.draft().status_code, 200)
            self.assertEqual(self.draft().status_code, 429)
            self.assertEqual(provider.call_count, 20)

    def test_unconfigured_services_fail_gracefully(self):
        with patch.object(voice, '_ready', return_value=False), patch.object(voice.requests, 'post') as provider:
            self.assertFalse(self.client.get('/config').get_json()['audio_available'])
            self.assertEqual(self.draft().status_code, 503)
            self.assertEqual(self.transcribe().status_code, 503)
            provider.assert_not_called()


if __name__ == '__main__':
    unittest.main()
