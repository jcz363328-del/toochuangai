from __future__ import annotations

import inspect
import io
import re
import unittest
from unittest.mock import patch

from PIL import Image

from Department.视觉设计部.xiaoha import openrouter_image_site as site


class APlusFirstScreenWorkflowTests(unittest.TestCase):
    def test_unified_workflow_always_uses_selling_points_generation(self) -> None:
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        for stage in (None, 'combined', 'selling_points', 'hero'):
            with self.subTest(stage=stage):
                context = {'feature': feature, 'uploaded_files': [{'name': 'hero'}, {'name': 'selling'}],
                           'output_mode': 'image', 'model': site.NANO_BANANA_MODEL,
                           'a_plus_first_screen_workflow_stage': stage}
                generated = {'images': ['model-result']}
                with patch.object(site, 'run_first_screen_selling_points_job', return_value=generated) as generate, \
                        patch.object(site, 'call_openrouter_images_api') as provider, \
                        patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r):
                    self.assertEqual(site.run_feature_job(context), generated)
                generate.assert_called_once_with(context)
                provider.assert_not_called()

    @staticmethod
    def upload(image, name):
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        return {'data': buffer.getvalue(), 'name': name, 'type': 'image/png'}

    def test_full_images_go_directly_to_model_and_result_is_returned_unchanged(self):
        base = Image.new('RGB', (160, 320))
        # Detailed artwork has no locally detectable safe blank rectangle.
        for y in range(base.height):
            for x in range(base.width):
                base.putpixel((x, y), (255, 245, 235) if (x + y) % 2 else (180, 160, 140))
        files = [self.upload(base, 'base.png'), self.upload(Image.new('RGB', (80, 100), 'blue'), 'selling.png')]
        provider_result = {'images': ['https://example.test/full-model-result.png'], 'text': 'done'}
        with patch.object(site, 'build_first_screen_fill_mask', side_effect=AssertionError('No local mask')) as mask, \
                patch.object(site, 'find_first_screen_safe_region', side_effect=AssertionError('No local bounds')) as bounds, \
                patch.object(site, 'preserve_first_screen_pixels', side_effect=AssertionError('No pixel composition')) as compose, \
                patch.object(site, 'load_image_bytes_from_url') as download, \
                patch.object(site, 'call_openrouter_images_api', return_value=provider_result) as provider:
            context = {
                'feature': site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY),
                'uploaded_files': files, 'output_mode': 'image', 'model': site.NANO_BANANA_MODEL,
                'a_plus_first_screen_requirements': '放在米色纸张中间，保持粉棕色风格',
                # Old queued contexts must not reactivate local detection.
                'a_plus_first_screen_keep_height': 9999,
                'target_size': (1464, 2400),
            }
            with patch.object(site, 'finalize_feature_job_result', side_effect=lambda c, r, j: r):
                result = site.run_feature_job(context)
        provider.assert_called_once()
        self.assertIs(result, provider_result)
        request = provider.call_args.kwargs
        self.assertEqual(request['uploaded_files'], files)
        self.assertEqual(request['aspect_ratio'], site.select_closest_aspect_ratio(base.size))
        self.assertEqual(request['resolution'], site.AMAZON_A_PLUS_NATIVE_IMAGE_SIZE)
        self.assertIn('第2张起是卖点素材', request['prompt'])
        self.assertIn('160×320', request['prompt'])
        self.assertIn('放在米色纸张中间，保持粉棕色风格', request['prompt'])
        self.assertIn('完整 A+ 图片', request['prompt'])
        for helper in (mask, bounds, compose, download):
            helper.assert_not_called()

    def test_missing_materials_are_rejected_without_model_request(self):
        base = self.upload(Image.new('RGB', (80, 160), 'pink'), 'base.png')
        for files in ([], [base]):
            with self.subTest(count=len(files)), patch.object(site, 'call_openrouter_images_api') as provider:
                with self.assertRaisesRegex(RuntimeError, '至少一张卖点素材'):
                    site.run_first_screen_selling_points_job({'uploaded_files': files, 'model': site.NANO_BANANA_MODEL})
                provider.assert_not_called()

    def test_empty_generation_response_is_reported(self):
        base = self.upload(Image.new('RGB', (80, 160), 'pink'), 'base.png')
        with patch.object(site, 'call_openrouter_images_api', return_value={'images': []}) as provider:
            with self.assertRaisesRegex(RuntimeError, '卖点融合未返回图片'):
                site.run_first_screen_selling_points_job({'uploaded_files': [base, base], 'model': site.NANO_BANANA_MODEL})
        provider.assert_called_once()

    def test_feature_requires_base_and_optional_material_selection_without_crop(self) -> None:
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        self.assertEqual(feature['min_images'], 2)
        self.assertEqual(feature['max_input_images'], 10)
        prompt = re.sub(r'\s+', '', feature['default_prompt'])
        self.assertIn('第1张', prompt)
        self.assertRegex(prompt, r'整张|所有|全部')
        self.assertIn('留白', prompt)
        self.assertRegex(prompt, r'不裁切|不得裁切|禁止裁切')
        self.assertRegex(prompt, r'放不下|无法完整|空间不足|不够|元素太大|比例不适合')
        self.assertRegex(prompt, r'省略|舍弃|不用|不采用')
        self.assertNotIn('元素时除外', prompt)

    def test_completed_hero_is_saved_separately_from_latest_result(self) -> None:
        source = inspect.getsource(site._feature_helpers.store_completed_background_job_result)
        self.assertIn('a_plus_first_screen_workflow_stage', source)
        self.assertIn('a_plus_first_screen_hero_results', source)

    def test_remove_text_request_cannot_override_original_image_protection(self) -> None:
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        prompt = site.build_prompt(feature, '去掉参考图上的所有文字', '自动', '')
        normalized = re.sub(r'\s+', '', prompt)
        self.assertIn('去掉参考图上的所有文字', prompt)
        self.assertIn('新增', prompt)
        self.assertIn('第1张', normalized)
        self.assertRegex(prompt, r'不能|不得|不允许')
        self.assertNotIn('最高优先级', prompt)
        self.assertNotIn('必须删除用户所指参考图中的全部目标文字', prompt)
        self.assertNotIn('元素时除外', prompt)

    def test_design_request_is_scoped_to_new_material_only(self) -> None:
        override = site.build_a_plus_first_screen_user_override('整体改成蓝色科技风')
        self.assertIn('整体改成蓝色科技风', override)
        self.assertIn('新增', override)
        self.assertIn('第1张', re.sub(r'\s+', '', override))
        self.assertRegex(override, r'不能|不得|不允许')
        self.assertNotIn('最高优先级', override)
        self.assertEqual(site.build_a_plus_first_screen_user_override('  '), '')


if __name__ == '__main__':
    unittest.main()
