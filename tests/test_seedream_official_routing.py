import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha import generation_settings as settings
from Department.视觉设计部.xiaoha import canvas_api_proxy as canvas


class SeedreamOfficialRoutingTests(unittest.TestCase):
    def test_portal_bootstrap_routes_seedream_through_authenticated_official_proxy(self):
        from Department.视觉设计部.canvas_routes import api_infinite_canvas_bootstrap_config
        for ark_only in (False,True):
            with self.subTest(ark_only=ark_only):
                keys={'ARK_API_KEY':'ark-secret'}
                if not ark_only:
                    keys.update(OPENROUTER_API_KEY='openrouter-test',OMNIAKEY_API_KEY='omnia-test')
                result=api_infinite_canvas_bootstrap_config(username='tester',auth_token='signature',
                    _INFINITE_CANVAS_LEGACY_IMAGE_MODELS=['bytedance-seed/seedream-4.5'],
                    _INFINITE_CANVAS_OMNIAKEY_IMAGE_MODELS=['gemini-nano-banana-2.1'],
                    _INFINITE_CANVAS_OMNIAKEY_MODEL='gemini-nano-banana-2.1',
                    _INFINITE_CANVAS_OPENROUTER_IMAGE_MODELS=['bytedance-seed/seedream-4.5'],
                    _INFINITE_CANVAS_OPENROUTER_TEXT_MODELS=['google/gemini-2.5-flash'],env=keys.get,jsonify=lambda value:value)
                config=result['config']
                self.assertIn(settings.SEEDREAM_MODEL,config['imageModelsNext'])
                self.assertNotIn('seedream-4.5',json.dumps(config))
                channel=next(c for c in config['channels'] if settings.SEEDREAM_MODEL in c['models'])
                self.assertEqual(channel['baseUrl'],'/infinite-canvas/api/omnia/v1')
                self.assertTrue(channel['apiKey'].startswith('xh1.'))
                self.assertNotIn('ark-secret',json.dumps(config))
                if ark_only:
                    self.assertEqual(config['imageModelNext'],settings.SEEDREAM_MODEL)

    def test_official_model_in_all_choices_and_legacy_names_match(self):
        self.assertEqual(settings.SEEDREAM_MODEL, 'doubao-seedream-5-5-261028')
        self.assertIn('doubao-seedream-5-0-pro-260628', settings.SEEDREAM_MODEL_ALIASES)
        self.assertIn(settings.SEEDREAM_MODEL, settings.IMAGE_MODELS)
        self.assertIn(settings.SEEDREAM_MODEL, site.MODEL_OPTIONS)
        self.assertIn(settings.SEEDREAM_MODEL, site.INFINITE_CANVAS_IMAGE_MODELS)
        for model in settings.SEEDREAM_MODEL_ALIASES:
            self.assertTrue(site.is_ark_seedream_model(model))
            self.assertEqual(site.resolve_omnia_image_model(model), '')
        self.assertEqual(settings.resolution_options(settings.SEEDREAM_MODEL), ('1K', '1.5K', '2K'))

    def test_every_image_entry_routes_legacy_and_current_model_to_official(self):
        for model in settings.SEEDREAM_MODEL_ALIASES:
            for name in ('call_omnia_sync_image_api', 'call_omnia_media_image_api', 'call_omnia_image_api', 'call_openrouter_images_api'):
                with self.subTest(model=model, entry=name), patch.object(site, 'call_ark_seedream_images_api', return_value={'images': ['ok']}) as ark, patch.object(
                    site.requests, 'post', side_effect=AssertionError('No third-party network allowed')
                ):
                    result = getattr(site, name)(model, '编辑', [], '3:2', '1.5K')
                    self.assertEqual(result['images'], ['ok'])
                    self.assertEqual(ark.call_args.kwargs['size'], '1.5K')
                    self.assertIn('3:2', ark.call_args.args[0])

    def test_job_selection_overrides_hardcoded_nano_before_provider_routing(self):
        @settings.with_job_image_settings
        def run(context):
            return site.call_openrouter_images_api(site.NANO_BANANA_MODEL, 'draw', resolution='4K')
        with patch.object(site, 'call_ark_seedream_images_api', return_value={'images': ['ok']}) as ark:
            run({'generation_settings': {'model': settings.SEEDREAM_MODEL, 'resolution': '1K'}})
        self.assertEqual(ark.call_args.kwargs['size'], '1K')

    def test_text_to_image_uses_byte_dance_endpoint_without_image_field(self):
        response = Mock(status_code=200)
        response.json.return_value = {'data': [{'url': 'https://example.test/result.png'}]}
        with patch.object(site, 'load_ark_api_key', return_value='test-key'), patch.object(site.requests, 'post', return_value=response) as post:
            result = site.call_openrouter_images_api(settings.SEEDREAM_MODEL, '蓝天下的一棵树', resolution='1K')
        self.assertEqual(post.call_args.args[0], site.ARK_IMAGES_URL)
        payload = post.call_args.kwargs['json']
        self.assertNotIn('image', payload)
        self.assertEqual(payload['model'], settings.SEEDREAM_MODEL)
        self.assertEqual(payload['size'], '1K')
        self.assertEqual(payload['output_format'], 'png')
        self.assertEqual(payload['background'], 'opaque')
        self.assertEqual(payload['optimize_prompt_options'], {'mode': 'standard'})
        self.assertFalse(payload['watermark'])
        self.assertEqual(result['images'], ['https://example.test/result.png'])

    def test_unsupported_resolution_fails_before_network(self):
        with patch.object(site, 'load_ark_api_key', return_value='test-key'), patch.object(site.requests, 'post') as post:
            for size in ('4K', '512x512', '8192x8192', '2881x2880', '1280x719', '16001x1000', '0x2048'):
                with self.subTest(size=size), self.assertRaises(ValueError):
                    site.call_ark_seedream_images_api('draw', size=size)
        post.assert_not_called()

    def test_new_pixel_budget_accepts_uhd_and_preserves_canvas_dimensions(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {'data': [{'url': 'https://example.test/result.png'}]}
        for width, height in ((3840,2160),(2880,2880),(1280,720),(11520,720)):
            size=f'{width}x{height}'
            with self.subTest(size=size),patch.object(site,'load_ark_api_key',return_value='test'),patch.object(site.requests,'post',return_value=response) as post:
                site.call_ark_seedream_images_api('draw',size=size,background='auto')
                self.assertEqual(post.call_args.kwargs['json']['size'],size)
                self.assertEqual(post.call_args.kwargs['json']['background'],'auto')
                self.assertEqual(settings.seedream_size_for_canvas(width,height),size)

    def test_saved_5_pro_model_generates_with_5_5_model(self):
        response=Mock(status_code=200,headers={})
        response.json.return_value={'data':[{'url':'https://example.test/result.png'}]}
        with patch.object(site,'load_ark_api_key',return_value='test'),patch.object(site.requests,'post',return_value=response) as post:
            site.call_openrouter_images_api('doubao-seedream-5-0-pro-260628','draw')
        self.assertEqual(post.call_args.args[0],site.ARK_IMAGES_URL)
        self.assertEqual(post.call_args.kwargs['json']['model'],'doubao-seedream-5-5-261028')

    def test_canvas_uses_same_official_route(self):
        from tests.test_canvas_api_proxy import fake_site
        runtime = fake_site()
        runtime.call_seedream_official_image_api = Mock(return_value={'images': ['data:image/png;base64,aW1hZ2U=']})
        result = canvas.generate_canvas_images(runtime, '/images/generations', {'model': settings.SEEDREAM_MODEL, 'prompt': 'draw', 'quality': 'medium'}, [])
        self.assertEqual(len(result['data']), 1)
        runtime.call_seedream_official_image_api.assert_called_once()
        runtime.call_omnia_image_api.assert_not_called()
        runtime.call_omnia_sync_image_api.assert_not_called()

    def test_canvas_seedream_size_validation_and_high_quality(self):
        from tests.test_canvas_api_proxy import fake_site
        runtime=fake_site()
        runtime.call_seedream_official_image_api=Mock(return_value={'images':['data:image/png;base64,aW1hZ2U=']})
        for size,quality,expected in [('11520x720','medium','11520x720'),('3840x2160','high','3840x2160'),('auto','high','2880x2880')]:
            with self.subTest(size=size):
                canvas.generate_canvas_images(runtime,'/images/generations',{'model':settings.SEEDREAM_MODEL,'prompt':'draw','size':size,'quality':quality},[])
                self.assertEqual(runtime.call_seedream_official_image_api.call_args.kwargs['size'],expected)
        for size in ['800x832','2881x2880','2000x100']:
            runtime.call_seedream_official_image_api.reset_mock()
            with self.subTest(size=size),self.assertRaises(canvas.CanvasRequestError):
                canvas.generate_canvas_images(runtime,'/images/generations',{'model':settings.SEEDREAM_MODEL,'prompt':'draw','size':size},[])
            runtime.call_seedream_official_image_api.assert_not_called()

    def test_canvas_hd_and_image_feature_handlers_use_new_model_and_usage_name(self):
        from tests.test_seedream_tools import png
        data_url=site.image_bytes_to_data_url(png(),'image/png')
        query='auth_user=tester&auth_token='+site.build_auth_token('tester')
        for hd in (True,False):
            payload={'method':'seedream-5-5','image':data_url,'images':[data_url],'feature':'remove_eyelashes'}
            raw=json.dumps(payload).encode()
            handler=SimpleNamespace(headers={'Content-Length':str(len(raw))},rfile=io.BytesIO(raw),send_json=Mock())
            with self.subTest(hd=hd),patch.object(site,'call_ark_seedream_images_api',return_value={'images':[data_url]}) as ark,patch.object(site,'finalize_portrait_hd_result',side_effect=lambda result,source:result),patch.object(site,'process_batch_group',return_value={'images':[data_url]}) as process,patch.object(site,'record_infinite_canvas_usage') as usage:
                if hd:
                    site.JimengStaticRequestHandler.serve_infinite_canvas_model_hd(handler,query)
                    ark.assert_called_once()
                    process.assert_not_called()
                else:
                    site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler,query)
                    self.assertEqual(process.call_args.args[0]['model'],'doubao-seedream-5-5-261028')
                self.assertTrue(handler.send_json.call_args.args[0]['success'])
                self.assertIn('Seedream 5.5',handler.send_json.call_args.args[0]['channel'])
                self.assertEqual(usage.call_args.kwargs['model'],'doubao-seedream-5-5-261028')
