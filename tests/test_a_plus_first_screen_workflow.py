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

    def test_original_inputs_sent_together_and_model_image_returned_intact(self):
        files = [self.upload(Image.new("RGB", (160, 640), color), color + ".png")
                 for color in ("pink", "red", "blue")]
        generated = {"images": [site.image_bytes_to_data_url(files[0]["data"], "image/png")], "usage": {"count": 1}}
        with patch.object(site, "call_openrouter_images_api", return_value=generated) as provider:
            result = site.run_first_screen_selling_points_job({"model": "test", "uploaded_files": files})
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["uploaded_files"], files)
        self.assertEqual(result, generated)

    def test_seedream_preserves_custom_base_dimensions(self):
        base = self.upload(Image.new("RGB", (91, 213)), "base.png")
        context = {"model": site.ARK_SEEDREAM_5_PRO_MODEL, "uploaded_files": [base, base]}
        for dimensions in [(182, 426), (182, 425)]:
            data = self.upload(Image.new("RGB", dimensions), "out.png")["data"]
            url = site.image_bytes_to_data_url(data, "image/png")
            with patch.object(site, "call_seedream_official_image_api", return_value={"images": [url]}) as provider:
                if dimensions == (182, 426):
                    result = site.run_first_screen_selling_points_job(context)
                    output, _ = site.load_image_bytes_from_url(result["images"][0])
                    with Image.open(io.BytesIO(output)) as image:
                        self.assertEqual(image.size, (91, 213))
                else:
                    with self.assertRaisesRegex(RuntimeError, "比例不符"):
                        site.run_first_screen_selling_points_job(context)
                self.assertEqual(provider.call_args.kwargs["size"], "637x1491")

    def test_seedream_long_canvas_request_size(self):
        from Department.视觉设计部.xiaoha.generation_settings import seedream_size_for_canvas
        w, h = map(int, seedream_size_for_canvas(1464, 4200).split("x"))
        self.assertEqual(w * 4200, h * 1464)
        self.assertTrue(921600 <= w * h <= 4624220)
        self.assertEqual(seedream_size_for_canvas(1024, 2048), "1024x2048")
        with self.assertRaises(ValueError):
            seedream_size_for_canvas(100, 1800)

    def test_missing_materials_are_rejected_without_model_request(self):
        base = self.upload(Image.new('RGB', (80, 320), 'pink'), 'base.png')
        for files in ([], [base]):
            with self.subTest(count=len(files)), patch.object(site, 'call_openrouter_images_api') as provider:
                with self.assertRaisesRegex(RuntimeError, '至少一张卖点素材'):
                    site.run_first_screen_selling_points_job({'uploaded_files': files, 'model': site.NANO_BANANA_MODEL})
                provider.assert_not_called()

    def test_empty_generation_response_is_reported(self):
        base = self.upload(Image.new('RGB', (80, 320), 'pink'), 'base.png')
        with patch.object(site, 'build_first_screen_fill_mask', return_value=Image.new('L', (80, 320), 255)), patch.object(site, 'call_openrouter_images_api', return_value={'images': []}) as provider:
            with self.assertRaisesRegex(RuntimeError, '卖点融合未返回图片'):
                site.run_first_screen_selling_points_job({'uploaded_files': [base, base], 'model': site.NANO_BANANA_MODEL})
        provider.assert_called_once()

    def test_feature_requires_base_and_optional_material_selection_without_crop(self) -> None:
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        self.assertEqual(feature['min_images'], 2)
        self.assertEqual(feature['max_input_images'], 10)
        self.assertEqual(feature['default_prompt'], '保留底稿尺寸和原有元素，把一个主卖点自然融入纸面留白。尽可能利用所有素材元素，保持整体协调、衔接自然。产品等比呈现，图文完整，避免裁断、遮挡或局部缺失，输出整图。')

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
