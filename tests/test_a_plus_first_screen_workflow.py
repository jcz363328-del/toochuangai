from __future__ import annotations

import inspect
import io
import json
import re
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features.first_screen_selling_points import build_fusion_prompt, normalize_display_order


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

    def assert_compact_fusion_layout(self, prompt):
        for rule in ("顺着商品轮廓", "大小错落", "等高卡片", "约半行到一行", "不靠拉大间距",
                     "按元素提取", "不同参考图的元素可以自由组合", "顺序只控制阅读先后",
                     "共用同一片连续背景", "分隔线", "硬切", "禁止跨图拼凑同一卖点"):
            self.assertIn(rule, prompt)
        for old_rule in ("统一对齐线与组间距", "沿纵向均衡排", "仅一组时适当放大居中",
                         "图文成组", "顺序只决定图文组的位置", "组间以正文行高"):
            self.assertNotIn(old_rule, prompt)

    def test_original_inputs_sent_together_and_model_image_returned_intact(self):
        files = [self.upload(Image.new("RGB", (160, 640), color), color + ".png")
                 for color in ("pink", "red", "blue")]
        generated = {"images": [site.image_bytes_to_data_url(files[0]["data"], "image/png")], "usage": {"count": 1}}
        with patch.object(site, "call_openrouter_images_api", return_value=generated) as provider:
            result = site.run_first_screen_selling_points_job({"model": "test", "uploaded_files": files})
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["uploaded_files"], files)
        self.assertEqual(result, generated)

    def test_identical_materials_share_one_input_without_losing_original_numbers(self):
        base, first, second = [self.upload(Image.new("RGB", (90, 160), color), color + ".png")
                               for color in ("pink", "navy", "red")]
        files = [base, first, dict(first, name="copy.png"), second, first]
        url = site.image_bytes_to_data_url(base["data"], base["type"])
        with patch.object(site, "call_openrouter_images_api", return_value={"images": [url]}) as provider:
            site.run_first_screen_selling_points_job({
                "model": site.NANO_BANANA_MODEL, "uploaded_files": files,
                "feature": {"selling_point_order": "按素材顺序"}, "a_plus_first_screen_requirements": "优先保留素材3的细节",
            })
        provider.assert_called_once()
        sent = provider.call_args.kwargs
        self.assertEqual(sent["uploaded_files"], [base, first, second])
        self.assertEqual(len(files), 5)
        self.assertIn("素材1对应图2、素材2对应图2、素材3对应图3、素材4对应图2", sent["prompt"])
        self.assertIn("按素材顺序从上到下", sent["prompt"])
        self.assert_compact_fusion_layout(sent["prompt"])
        self.assertEqual(sent["prompt"].count("优先保留素材3的细节"), 1)
        self.assertNotIn("产品参数 → 主要卖点", sent["prompt"])

    def test_order_presets_and_custom_sequence_do_not_repeat_stages(self):
        for value in (None, "", "   "):
            self.assertEqual(normalize_display_order(value), "产品参数 → 主要卖点")
        for order in ("主要卖点 → 产品参数", "长度➡️弯度、长度，佩戴效果", "长度 -> 弯度 > 长度,佩戴效果"):
            with self.subTest(order=order):
                prompt = build_fusion_prompt("", display_order=order)
                self.assertIn("主要卖点 → 产品参数" if order.startswith("主要") else "长度 → 弯度 → 佩戴效果", prompt)
                self.assertNotIn("产品参数 → 主要卖点", prompt)
                self.assertIn("缺少依据的类别直接跳过", prompt)
                self.assert_compact_fusion_layout(prompt)
        for invalid in ([], {}, False, "参数\n卖点", "长" * 101):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "展示顺序"):
                build_fusion_prompt("", display_order=invalid)

    def test_seedream_preserves_custom_base_dimensions(self):
        base = self.upload(Image.new("RGB", (91, 213)), "base.png")
        context = {"model": site.ARK_SEEDREAM_MODEL, "uploaded_files": [base, base]}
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
        self.assertTrue(921600 <= w * h <= 8294400)
        self.assertEqual(seedream_size_for_canvas(1024, 2048), "1024x2048")
        with self.assertRaises(ValueError):
            seedream_size_for_canvas(100, 1800)

    def test_both_entries_send_full_template_and_same_layout_to_seedream(self):
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)
        base = Image.new("RGB", (1464, 3600), "linen")
        base.paste("navy", (0, 0, base.width, 1200))
        files = [self.upload(base, "base.png"), self.upload(Image.new("RGB", (120, 60), "red"), "item.png")]
        urls = [site.image_bytes_to_data_url(f["data"], f["type"]) for f in files]
        notes = "保留暖棕色，强调自然过渡"
        order = "弯度 → 长度 → 佩戴效果"
        workbench_feature = dict(feature, target_size_text="1464*3600", selling_point_order=order)
        context = dict(feature=workbench_feature, model=site.ARK_SEEDREAM_MODEL, output_mode="image",
                       uploaded_files=files, a_plus_first_screen_requirements=notes,
                       prompt=site.build_prompt(workbench_feature, notes, "自动", ""))
        payload = dict(feature=feature["key"], prompt=notes, method="seedream-5-5", images=urls, sellingPointOrder=order)
        raw = json.dumps(payload).encode()
        handler = SimpleNamespace(headers={"Content-Length": str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
        query = "auth_user=tester&auth_token=" + site.build_auth_token("tester")
        with patch.object(site, "finalize_feature_job_result", side_effect=lambda c, r, j: r), \
                patch.object(site, "call_ark_seedream_images_api", return_value={"images": urls[:1]}) as ark, \
                patch.object(site, "call_openrouter_images_api") as nano:
            self.assertEqual(site.run_feature_job(context)["images"], urls[:1])
            site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(handler, query)
            self.assertEqual(handler.send_json.call_args.args[0]["images"], urls[:1])
        nano.assert_not_called()
        self.assertEqual(ark.call_count, 2)
        self.assertEqual(ark.call_args_list[0].args[0], ark.call_args_list[1].args[0])
        for request in ark.call_args_list:
            self.assertEqual(request.kwargs["size"], "1464x3600")
            prompt, inputs = request.args
            self.assertEqual([i["data"] for i in inputs], [i["data"] for i in files])
            self.assertEqual(prompt.count(notes), 1)
            self.assertEqual(prompt.count(order), 1)
            self.assertNotIn("产品参数 → 主要卖点", prompt)
            for rule in ("第1张", "第2张", "边框", "首尾字母", "下半", "左右", "1464×3600"):
                self.assertIn(rule, prompt)
            self.assert_compact_fusion_layout(prompt)
            self.assertNotIn("灰色补边", prompt)

    def test_nano_does_not_crop_twice_when_result_already_matches_base(self):
        # 9:16 needs only a few pixels of padding here. A ratio tolerance alone
        # cannot tell a padded response from a native, unpadded one.
        base = Image.new("RGB", (445, 800), "linen")
        base.paste("red", (0, 0, 1, base.height))
        base.paste("blue", (444, 0, 445, base.height))
        template = self.upload(base, "base.png")
        url = site.image_bytes_to_data_url(template["data"], template["type"])
        with patch.object(site, "call_openrouter_images_api", return_value={"images": [url]}) as provider:
            result = site.run_first_screen_selling_points_job(
                {"model": site.NANO_BANANA_MODEL, "uploaded_files": [template, template]})
        self.assertEqual(provider.call_args.kwargs["aspect_ratio"], "9:16")
        self.assertEqual(result["images"], [url])

    def test_long_template_recovers_all_corners_after_native_size_generation(self):
        base = Image.new("RGB", (1464, 3600), "linen")
        corners = [(0, 0), (1384, 0), (0, 3520), (1384, 3520)]
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        for (x, y), color in zip(corners, colors):
            base.paste(color, (x, y, x+80, y+80))
        files = [self.upload(base, "base.png"), self.upload(Image.new("RGB", (80, 50)), "item.png")]
        original = list(files)
        feature = site.get_feature_by_key(site.A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY)

        def generate(**request):
            self.assertEqual(request["aspect_ratio"], "9:16")
            self.assertIn("灰色补边", request["prompt"])
            self.assert_compact_fusion_layout(request["prompt"])
            self.assertEqual(request["uploaded_files"][1:], files[1:])
            with Image.open(io.BytesIO(request["uploaded_files"][0]["data"])) as canvas:
                self.assertEqual(canvas.size, expected_size)
                output = canvas.resize(native_size, Image.Resampling.NEAREST)
            cx, cy = output.width // 2, output.height // 2
            output.paste("black", (cx-8, cy-8, cx+8, cy+8))
            data = self.upload(output, "result.png")["data"]
            return {"images": [site.image_bytes_to_data_url(data, "image/png")], "usage": {"count": 1}}

        for model, expected_size, native_size in (
            (site.NANO_BANANA_MODEL, (2025, 3600), (1152, 2048)),
            ("gpt-image-2.6-sunburst", (3600, 3600), (2048, 2048)),
        ):
            with self.subTest(model=model), patch.object(site, "call_openrouter_images_api", side_effect=generate) as call:
                result = site.run_feature_job(dict(feature=feature, model=model, uploaded_files=files,
                                                   output_mode="image", _defer_feature_finalize=True))
                call.assert_called_once()
                self.assertEqual(files, original)
                self.assertEqual(result["usage"], {"count": 1})
                with Image.open(io.BytesIO(site.load_image_bytes_from_url(result["images"][0])[0])) as output:
                    self.assertEqual(output.size, base.size)
                    for (x, y), color in zip(corners, colors):
                        self.assertEqual(output.getpixel((x+10, y+10)), color)
                    self.assertEqual(output.getpixel((732, 1800)), (0, 0, 0))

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
        prompt = site.build_prompt(feature, "", "自动", "")
        self.assertTrue(prompt.startswith(feature["default_prompt"]))
        self.assert_compact_fusion_layout(prompt)
        for rule in ("产品参数 → 主要卖点", "每个卖点只出现一次", "底稿已有的卖点不再新增", "同义表述",
                     "禁止直接拼贴主图", "禁止跨图拼凑", "同图多个卖点也要分别配对", "不新增无关装饰", "粒子光效"):
            self.assertIn(rule, prompt)
        self.assertNotIn("一个主卖点", prompt)
        self.assertNotIn("尽可能利用所有素材", prompt)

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
