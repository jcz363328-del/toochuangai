import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from Department.视觉设计部.xiaoha import canvas_a_plus as nodes
from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features import seedream_tools
from tests.test_seedream_tools import png, upload


def handle(payload):
    raw = json.dumps(payload).encode()
    handler = SimpleNamespace(headers={'Content-Length': str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
    query = 'auth_user=tester&auth_token=' + site.build_auth_token('tester')
    site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler, query)
    return handler.send_json.call_args.args[0]


class CanvasSeedreamToolsTests(unittest.TestCase):
    def test_shared_layer_editor_assets_are_whitelisted(self):
        handler = site.JimengStaticRequestHandler.__new__(site.JimengStaticRequestHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.send_error = Mock()
        prefix = site.INFINITE_CANVAS_STATIC_ROUTE_PREFIX + '/api/layer-editor/'
        for asset, mime in [('index.html', 'text/html'), ('editor.js', 'text/javascript'),
                            ('style.css', 'text/css'), ('vendor/konva-10.13.0.min.js', 'text/javascript')]:
            with self.subTest(asset=asset):
                handler.path = prefix + asset + '?host=canvas'
                handler.wfile = io.BytesIO()
                handler.do_GET()
                handler.send_response.assert_called_with(200)
                handler.send_header.assert_any_call('Content-Type', mime + '; charset=utf-8')
                self.assertGreater(len(handler.wfile.getvalue()), 100)
        for asset in ['../seedream_tools.py', '%2e%2e/seedream_tools.py', 'vendor/../../seedream_tools.py', 'result.json']:
            handler.path = prefix + asset
            handler.wfile = io.BytesIO()
            handler.do_GET()
            handler.send_error.assert_called_with(404)
            self.assertEqual(handler.wfile.getvalue(), b'')

    def test_layer_endpoint_preserves_order_alpha_geometry_and_recognized_text(self):
        assets = {'base': png(), 'layer': png((80, 60), (255, 0, 0, 128), 'RGBA')}
        layer = {'source': 'layer', 'z_index': 1, 'name': '商品',
                 'bounding_box': {'absolute': [100, 100, 180, 160]}, 'text_recognition': {'text': '新品'}}
        result = {'images': ['layer', 'base'], 'layers': [layer, {'source': 'base', 'z_index': 0}]}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(site, 'ensure_feature_output_dir', return_value=Path(directory)), \
             patch.object(site, 'load_image_bytes_from_url', side_effect=lambda source: (assets[source] if source in assets else Path(source).read_bytes(), 'image/png')), \
             patch.object(site, 'call_ark_seedream_images_api', return_value=result) as provider, \
             patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r):
            response = handle({'feature': 'seedream_layers', 'images': [site.image_bytes_to_data_url(png(), 'image/png')],
                               'seedream': {'size': 'auto', 'maxImages': 100, 'textRecognition': True}})
        self.assertTrue(response['success'])
        self.assertEqual(len(response['images']), 2)
        self.assertEqual([item['z_index'] for item in response['layers']], [0, 1])
        self.assertNotIn('source', response['layers'][1])
        self.assertEqual(response['layers'][1]['bounding_box'], layer['bounding_box'])
        self.assertEqual(response['layers'][1]['text_recognition'], {'text': '新品'})
        self.assertEqual(response['layerDocument']['layers'][1], {
            'id': 'layer-1', 'x': 100, 'y': 100, 'width': 80, 'height': 60, 'visible': True, 'locked': False})
        self.assertTrue(response['layerDocument']['layers'][0]['locked'])
        raw, _ = site.decode_data_url(response['images'][1])
        self.assertEqual(raw, assets['layer'])
        with Image.open(io.BytesIO(raw)) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 0, 0, 128))
        self.assertEqual(provider.call_args.args[0], '')
        self.assertTrue(provider.call_args.kwargs['layer_decomposition'])
        self.assertEqual(provider.call_args.kwargs['layer_decomposition_options'], {'max_images': 100, 'text_recognition': True})

    def test_mark_endpoint_builds_annotation_and_passes_region_only_instructions(self):
        original = png()
        marks = [{'type': 'arrow', 'points': [[100, 100], [700, 700]]}]
        with patch.object(site, 'call_ark_seedream_images_api', return_value={'images': ['output']}) as provider, \
             patch.object(seedream_tools, 'persist_result', side_effect=lambda api, context, result: result), \
             patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r), \
             patch.object(site, 'load_image_bytes_from_url', return_value=(original, 'image/png')):
            response = handle({'feature': 'seedream_mark_edit', 'images': [site.image_bytes_to_data_url(original, 'image/png')],
                               'seedream': {'marks': marks, 'regionNotes': {'0': '替换为蓝色商品'}, 'background': 'transparent', 'size': '1.5K'}})
        self.assertTrue(response['success'])
        prompt, files = provider.call_args.args
        self.assertIn('替换为蓝色商品', prompt)
        self.assertIn('成品中移除标记', prompt)
        self.assertEqual(len(files), 2)
        self.assertEqual(files[0]['data'], original)
        self.assertNotEqual(files[0]['data'], files[1]['data'])
        self.assertEqual(provider.call_args.kwargs['background'], 'transparent')
        self.assertEqual(provider.call_args.kwargs['size'], '1.5K')
        self.assertFalse(provider.call_args.kwargs['layer_decomposition'])

    def test_eight_auxiliary_references_leave_room_for_annotation(self):
        files = [upload(png(color=color)) for color in ['white', 'red', 'blue', 'green', 'yellow', 'black', 'pink', 'gray', 'orange']]
        with patch.object(site, 'call_ark_seedream_images_api', return_value={'images': ['output']}) as provider, \
             patch.object(seedream_tools, 'persist_result', side_effect=lambda api, context, result: result), \
             patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r):
            nodes.run_node(site, site.get_feature_by_key('seedream_mark_edit'), files, '修改框内背景', 'tester',
                           seedream_settings={'marks': [{'type': 'rect', 'points': [[100, 100], [800, 800]]}]})
        sent = provider.call_args.args[1]
        self.assertEqual(len(sent), 10)
        self.assertEqual([item['data'] for item in sent[2:]], [item['data'] for item in files[1:]])
        self.assertIn('参考图1对应图3', provider.call_args.args[0])
        self.assertIn('参考图8对应图10', provider.call_args.args[0])

    def test_reference_labels_stay_stable_with_and_without_drawn_marks(self):
        images = [site.image_bytes_to_data_url(png(color=color), 'image/png') for color in ('white', 'green', 'blue')]
        for with_marks in (False, True):
            with self.subTest(with_marks=with_marks), \
                 patch.object(site, 'call_ark_seedream_images_api', return_value={'images': ['output']}) as provider, \
                 patch.object(seedream_tools, 'persist_result', side_effect=lambda api, context, result: result), \
                 patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r), \
                 patch.object(site, 'load_image_bytes_from_url', return_value=(png(), 'image/png')):
                settings = {'marks': [{'type': 'point', 'points': [[120, 150]]}],
                            'regionNotes': {'0': '使用参考图2的花纹'}} if with_marks else {}
                response = handle({'feature': 'seedream_mark_edit', 'images': images, 'prompt': '保留参考图1的颜色', 'seedream': settings})
                self.assertTrue(response['success'])
                prompt, files = provider.call_args.args
                self.assertIn('参考图1对应图3、参考图2对应图4' if with_marks else '参考图1对应图2、参考图2对应图3', prompt)
                self.assertIn('保留参考图1的颜色', prompt)
                if with_marks:
                    self.assertIn('使用参考图2的花纹', prompt)
                self.assertEqual([image['data'] for image in files[-2:]], [png(color='green'), png(color='blue')])

    def test_missing_numbered_reference_does_not_call_provider(self):
        with patch.object(site, 'call_ark_seedream_images_api') as provider:
            response = handle({'feature': 'seedream_mark_edit', 'images': [site.image_bytes_to_data_url(png(), 'image/png')],
                               'prompt': '使用参考图1的花纹'})
            self.assertFalse(response['success'])
            self.assertIn('未接入参考图1', response['message'])
            provider.assert_not_called()

    def test_default_layer_settings_and_fixed_model(self):
        with patch.object(site, 'run_feature_job', return_value={'images': ['result']}) as run:
            nodes.run_node(site, site.get_feature_by_key('seedream_layers'), [upload()], '', 'tester', method='nano-banana-2')
        context = run.call_args.args[0]
        self.assertEqual(context['model'], site.ARK_SEEDREAM_MODEL)
        self.assertEqual(context['prompt'], '')
        self.assertEqual(context['seedream_options']['size'], 'auto')
        self.assertEqual(context['seedream_options']['layer_decomposition_options'], {'max_images': 30, 'text_recognition': False})

    def test_invalid_inputs_stop_before_job_submission(self):
        cases = [('seedream_layers', 0, {}, ''), ('seedream_layers', 2, {}, ''),
                 ('seedream_mark_edit', 10, {}, 'edit'), ('seedream_mark_edit', 1, {}, ''),
                 ('seedream_mark_edit', 1, {'marks': [{'type': 'point', 'points': [[1000, 0]]}]}, 'edit'),
                 ('seedream_mark_edit', 1, {'regionNotes': []}, 'edit'),
                 ('seedream_mark_edit', 1, {'background': 'unknown'}, 'edit'),
                 ('seedream_mark_edit', 1, {'size': 'auto'}, 'edit'),
                 ('seedream_layers', 1, {'maxImages': 101}, ''), ('seedream_layers', 1, {'maxImages': True}, ''),
                 ('seedream_layers', 1, {'size': '4K'}, ''), ('seedream_layers', 1, {'textRecognition': 'yes'}, '')]
        for key, count, settings, prompt in cases:
            with self.subTest(key=key, settings=settings, count=count), patch.object(site, 'run_feature_job') as run:
                with self.assertRaises(ValueError):
                    nodes.run_node(site, site.get_feature_by_key(key), [{}] * count, prompt, 'tester', seedream_settings=settings)
                run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
