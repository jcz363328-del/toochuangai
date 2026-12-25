import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Department.视觉设计部.xiaoha import canvas_a_plus as node_api
from Department.视觉设计部.xiaoha import openrouter_image_site as site


class CanvasAPlusNodeTests(unittest.TestCase):
    def test_seedream_5_5_canvas_entries_select_official_model(self):
        self.assertEqual(site.INFINITE_CANVAS_MODEL_HD_METHOD_SEEDREAM,'seedream-5-5')
        for key in ['a_plus_first_screen_selling_points','seedream_coordinate_edit']:
            with self.subTest(key=key),patch.object(site,'run_feature_job',return_value={'images':['ok']}) as run,patch.object(site,'get_uploaded_input_dimensions',return_value=(3840,2160)):
                node_api.run_node(site,site.get_feature_by_key(key),[{},{}],'edit','tester',method='seedream-5-5',font_boxes=[[10,20,100,200]])
                context=run.call_args.args[0]
                self.assertEqual(context['model'],'doubao-seedream-5-5-261028')
                if key=='seedream_coordinate_edit':
                    self.assertEqual(context['seedream_options']['size'],'3840x2160')

    def test_every_a_plus_node_reuses_its_job_and_preserves_input_order(self):
        for key in node_api.FEATURE_KEYS:
            feature = site.get_feature_by_key(key)
            files = [{'name': str(i), 'data': b'test', 'type': 'image/png'} for i in range(2 if key == 'seedream_coordinate_edit' else max(1, feature['min_images']))]
            with self.subTest(key=key), patch.object(site, 'run_feature_job', return_value={'images': ['one', 'two']}) as run, \
                 patch.object(site, 'get_uploaded_input_dimensions', return_value=(1464, 2400)), \
                 patch.object(site, 'analyze_hero_style_reverse_reference', return_value={'prompt': 'analyzed'}):
                result = node_api.run_node(site, feature, files, 'design notes', 'tester', font_boxes=[[10, 20, 100, 200]] if key == 'seedream_coordinate_edit' else None, mobile_screen_count=3)
                context = run.call_args.args[0]
                if key == 'mobile_adaptation':
                    self.assertEqual(site.decode_data_url(context['main_image_a_plus_desktop_source'])[0], files[0]['data'])
                    self.assertEqual(context['target_size'], (600, 1350))
                else:
                    self.assertEqual(context['uploaded_files'], files)
                self.assertEqual(context['account_name'], 'tester')
                self.assertEqual(result['images'], ['one', 'two'])
                self.assertEqual(context['max_output_images'], 1)
                if key == 'seedream_coordinate_edit':
                    self.assertEqual(context['seedream_options']['size'], '1464x2400')
                if key == 'a_plus_hero_style_reverse':
                    self.assertEqual(context['prompt'], 'analyzed')

    def test_retired_tools_rejected_before_canvas_generation(self):
        query = 'auth_user=tester&auth_token=' + site.build_auth_token('tester')
        for key in ('hero_free_fusion', 'main_image_a_plus', 'amazon_a_plus'):
            with self.subTest(key=key), patch.object(site, 'run_feature_job') as run:
                raw = json.dumps({'feature': key, 'images': ['data:image/png;base64,eA==']}).encode()
                handler = SimpleNamespace(headers={'Content-Length': str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
                site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler, query)
                self.assertFalse(handler.send_json.call_args.args[0]['success'])
                with self.assertRaisesRegex(ValueError, '不支持'):
                    node_api.run_node(site, site.get_feature_by_key(key), [{}, {}], '', 'tester')
                run.assert_not_called()

    def test_invalid_reference_counts_do_not_submit_billable_work(self):
        for key, count in [('amazon_to_walmart_a_plus', 2), ('a_plus_reference_lab', 0),
                           ('poster_fusion', 1), ('poster_fusion', 5),
                           ('a_plus_style_model_replace', 1), ('a_plus_first_screen_selling_points', 1)]:
            with self.subTest(key=key), patch.object(site, 'run_feature_job') as run:
                with self.assertRaises(ValueError):
                    node_api.run_node(site, site.get_feature_by_key(key), [{}] * count, '', 'tester')
                run.assert_not_called()

    def test_poster_fusion_handler_passes_ratio_and_rules_to_provider(self):
        for percent in (None, 0, 35, 100):
            with self.subTest(percent=percent):
                payload = {'feature': 'poster_fusion', 'images': ['data:image/png;base64,eA=='] * 3, 'prompt': '保留金属质感'}
                if percent is not None:
                    payload['posterFusionPrimaryReferencePercent'] = percent
                raw = json.dumps(payload).encode()
                handler = SimpleNamespace(headers={'Content-Length': str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
                query = 'auth_user=tester&auth_token=' + site.build_auth_token('tester')
                with patch.object(site, 'call_openrouter_images_api', return_value={'images': ['result']}) as call, \
                     patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r), \
                     patch.object(site, 'load_image_bytes_from_url', return_value=(b'result', 'image/png')):
                    site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler, query)
                self.assertTrue(handler.send_json.call_args.args[0]['success'])
                sent = call.call_args.kwargs
                expected = 80 if percent is None else percent
                self.assertIn(f'第1张图参考{expected}%；第2张起的所有参考图合计参考{100 - expected}%', sent['prompt'])
                self.assertIn('保留金属质感', sent['prompt'])
                self.assertIn('主标题有且仅有一个', sent['prompt'])
                self.assertEqual(len(sent['uploaded_files']), 3)
                self.assertEqual(sent['aspect_ratio'], '4:3')

    def test_poster_fusion_invalid_percent_does_not_submit_billable_work(self):
        for percent in (-1, 101, None, True, '80', 12.5):
            with self.subTest(percent=percent), patch.object(site, 'run_feature_job') as run:
                with self.assertRaisesRegex(ValueError, '参考程度'):
                    node_api.run_node(site, site.get_feature_by_key('poster_fusion'), [{}, {}], '', 'tester', primary_reference_percent=percent)
                run.assert_not_called()

    def test_invalid_selling_point_order_is_rejected_before_generation(self):
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        with patch.object(site, 'run_feature_job') as run:
            with self.assertRaisesRegex(ValueError, '展示顺序'):
                node_api.run_node(site, feature, [{}, {}], '', 'tester', selling_point_order=['参数'])
            run.assert_not_called()
        self.assertNotIn('selling_point_order', feature)

    def test_authenticated_handler_returns_every_output_image(self):
        payload = {'feature': 'amazon_to_walmart_a_plus', 'images': ['data:image/png;base64,eA==']}
        raw = json.dumps(payload).encode()
        handler = SimpleNamespace(headers={'Content-Length': str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
        query = 'auth_user=tester&auth_token=' + site.build_auth_token('tester')
        with patch.object(node_api, 'run_node', return_value={'images': ['one', 'two', 'three', 'four']}), \
             patch.object(site, 'load_image_bytes_from_url', side_effect=lambda url: (url.encode(), 'image/png')):
            site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler, query)
        response = handler.send_json.call_args.args[0]
        self.assertTrue(response['success'])
        self.assertEqual(len(response['images']), 4)

    def test_psd_download_rejects_path_traversal_or_invalid_token(self):
        handler = SimpleNamespace(send_json=Mock())
        for query in ['file=../../secret.psd', 'auth_user=tester&file=' + 'a' * 32 + '.psd']:
            node_api.serve_psd(handler, site, query)
            self.assertEqual(handler.send_json.call_args.kwargs['status'], 403)

    def test_psd_download_checks_owner_and_serves_saved_file(self):
        import tempfile
        from pathlib import Path
        from urllib.parse import urlsplit
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / 'original.psd'
            original.write_bytes(b'8BPS-test')
            with patch.object(site, 'ensure_feature_output_dir', return_value=Path(folder)):
                url = node_api.prepare_psd_download(site, {'psd_path': str(original)}, 'tester')
                handler = SimpleNamespace(send_json=Mock(), send_response=Mock(), send_header=Mock(), end_headers=Mock(), wfile=io.BytesIO())
                node_api.serve_psd(handler, site, urlsplit(url).query)
                self.assertEqual(handler.wfile.getvalue(), b'8BPS-test')
                handler.send_response.assert_called_once_with(200)
                node_api.serve_psd(handler, site, urlsplit(url).query.replace('auth_user=tester', 'auth_user=other'))
                self.assertEqual(handler.send_json.call_args.kwargs['status'], 403)

    def test_workspace_url_is_scoped_without_changing_normal_canvas(self):
        self.assertIn('workspace=a_plus', site.build_infinite_canvas_url('http://localhost:8000', 8502, 'tester', 'a_plus'))
        self.assertNotIn('workspace=', site.build_infinite_canvas_url('http://localhost:8000', 8502, 'tester'))


if __name__ == '__main__':
    unittest.main()
