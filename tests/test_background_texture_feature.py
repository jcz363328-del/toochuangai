from __future__ import annotations

import inspect
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from Department.视觉设计部.xiaoha import openrouter_image_site as site


def original(name: str, size=(48, 36)) -> dict:
    data = io.BytesIO()
    Image.new("RGB", size, "blue").save(data, "PNG")
    return {"name": name, "data": data.getvalue(), "type": "image/png"}


class BackgroundTextureFeatureTests(unittest.TestCase):
    def test_feature_is_visible_with_texture_presets_and_custom_prompt_controls(self) -> None:
        feature = site.get_feature_by_key(site.BACKGROUND_TEXTURE_FEATURE_KEY)
        self.assertIsNotNone(feature)
        assert feature is not None
        self.assertEqual(feature["name"], "场景背景质感")
        self.assertEqual(feature["max_output_images"], 1)
        self.assertIn(feature["key"], site.BATCH_MULTI_IMAGE_FEATURE_KEYS)
        self.assertIn(site.BACKGROUND_TEXTURE_FEATURE_KEY, {
            item["key"] for item in site.get_visible_features()
        })
        self.assertGreaterEqual(len(site.BACKGROUND_TEXTURE_PRESETS), 10)

        render_source = inspect.getsource(site._feature_workbench.render_openrouter_feature)
        self.assertIn("st.multiselect", render_source)
        self.assertIn("background_texture_prompt", render_source)
        self.assertIn("开始更换质感", render_source)

    def test_selected_presets_and_direct_description_are_combined(self) -> None:
        instruction = site.build_background_texture_instruction(
            ["微水泥", "拉丝金属"],
            "暖灰色，纹理轻一些",
        )

        self.assertIn("微水泥", instruction)
        self.assertIn("拉丝金属", instruction)
        self.assertIn("暖灰色，纹理轻一些", instruction)
        self.assertIn("用户描述优先", instruction)
        self.assertIn("人物、商品", instruction)

    def test_generation_prompt_locks_subject_and_keeps_original_aspect_ratio(self) -> None:
        feature = site.get_feature_by_key(site.BACKGROUND_TEXTURE_FEATURE_KEY)
        assert feature is not None
        custom_prompt = site.build_background_texture_instruction(["柔雾磨砂"], "低反光")

        prompt = site.build_prompt(feature, custom_prompt, "16:9", "只返回一张完成图")

        self.assertIn("只允许改变场景背景表面", prompt)
        self.assertIn("人物、脸部、五官", prompt)
        self.assertIn("柔雾磨砂", prompt)
        self.assertIn("低反光", prompt)
        self.assertNotIn("目标画幅比例：16:9", prompt)
        self.assertIn("原始比例不变", prompt)

    def test_identical_uploads_keep_their_own_settings_after_removal_and_replacement(self):
        key = site.BACKGROUND_TEXTURE_UPLOAD_KEY
        picture = original("same.png")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(site, "UPLOAD_CACHE_DIR", Path(folder)),
            patch.object(site, "ensure_history_storage"),
        ):
            first, second = site.save_upload_cache(key, [picture, picture], account_name="test")
            self.assertNotEqual(first["upload_id"], second["upload_id"])
            kept = site.remove_upload_cache_item(key, 0, account_name="test")
            self.assertEqual(kept, [second])
            appended = site.save_upload_cache(key, kept + [picture], account_name="test")
            replaced = site.replace_upload_cache_item(key, 1, picture, account_name="test")
            self.assertEqual(replaced[0], second)
            self.assertNotEqual(replaced[1]["upload_id"], appended[1]["upload_id"])
            self.assertEqual(site.prepare_uploaded_input(replaced[0]), picture)

    def test_workbench_blocks_empty_settings_and_submits_per_image(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string("""
import streamlit as st
from Department.视觉设计部.xiaoha import openrouter_image_site as site
st.session_state.selected_feature_key = site.BACKGROUND_TEXTURE_FEATURE_KEY
st.session_state.setdefault("feature_results", {})
st.session_state.setdefault("background_jobs", {})
site.render_openrouter_feature(site.get_feature_by_key(site.BACKGROUND_TEXTURE_FEATURE_KEY),
                               site.DEFAULT_MODEL, site.DEFAULT_ASPECT_RATIO)
""")
        files = [dict(original("one.png"), upload_id="a"), dict(original("two.png"), upload_id="b")]
        with (
            patch.object(site, "render_frame_uploader", return_value=None),
            patch.object(site, "load_upload_cache", return_value=files),
            patch.object(site, "submit_feature_job") as submit,
        ):
            app.run()
            self.assertFalse(list(app.exception))
            self.assertEqual(len(app.multiselect), 2)
            app.multiselect[0].set_value(["微水泥"])
            app.text_area[0].set_value("暖灰色")
            app.button(key="apply_first_background_texture").click().run()
            self.assertEqual(app.multiselect[1].value, ["微水泥"])
            self.assertEqual(app.text_area[1].value, "暖灰色")
            app.multiselect[1].set_value([])
            app.text_area[1].set_value("   ")
            app.button(key="process_background_texture").click().run()
            submit.assert_not_called()
            self.assertIn("第 2 张", app.warning[0].value)
            app.text_area[1].set_value("灰蓝色细砂墙")
            app.number_input(key="output_count_background_texture").set_value(2)
            app.button(key="process_background_texture").click().run()
            self.assertFalse(list(app.exception))
            submit.assert_called_once()
            job = submit.call_args.args[1]
            self.assertEqual(job["max_output_images"], 2)
            self.assertEqual([len(group) for group in job["batch_groups"]], [1, 1])
            self.assertEqual(job["background_textures"], [
                {"presets": ["微水泥"], "description": "暖灰色"},
                {"presets": [], "description": "灰蓝色细砂墙"},
            ])
            self.assertNotIn("微水泥", job["prompt"])
            self.assertNotIn("灰蓝色细砂墙", job["prompt"])

    def test_parallel_generation_keeps_aspect_ratio_prompt_and_order_for_each_variant(self):
        feature = site.get_feature_by_key(site.BACKGROUND_TEXTURE_FEATURE_KEY)
        files = [original("wide.png"), original("tall.png", (36, 48))]
        job = dict(
            feature=feature, model=site.NANO_BANANA_MODEL, output_mode="image",
            prompt=site.build_prompt(feature, "", "自动", ""), batch_concurrency=2,
            generation_settings={"model": site.NANO_BANANA_MODEL, "resolution": "2K"},
            batch_groups=[[item] for item in files], max_output_images=2,
            background_textures=[
                {"presets": ["微水泥"], "description": "冷灰色"},
                {"presets": ["自然木纹"], "description": "浅橡木"},
            ],
        )
        with (
            patch.object(site, "finalize_feature_job_result", side_effect=lambda c, r, j: r),
            patch.object(site, "call_openrouter", side_effect=lambda **kw: {"images": [kw["uploaded_files"][0]["name"]]}) as call,
        ):
            result = site.run_feature_job(job)
        self.assertEqual(result["images"], ["wide.png", "tall.png"] * 2)
        self.assertEqual(result["captions"], ["第 1 张 · 微水泥 · wide.png", "第 2 张 · 自然木纹 · tall.png"] * 2)
        self.assertEqual(result["source_images"], [site.uploaded_input_to_data_url(f) for f in files] * 2)
        self.assertEqual(call.call_count, 4)
        for request in call.call_args_list:
            args = request.kwargs
            self.assertEqual(len(args["uploaded_files"]), 1)
            index = files.index(args["uploaded_files"][0])
            self.assertEqual(args["aspect_ratio"], ["4:3", "3:4"][index])
            self.assertIn(["冷灰色", "浅橡木"][index], args["prompt"])
            self.assertIn(["微水泥", "自然木纹"][index], args["prompt"])
            self.assertNotIn(["浅橡木", "冷灰色"][index], args["prompt"])
            self.assertNotIn(["自然木纹", "微水泥"][index], args["prompt"])
            self.assertIn("独立候选", args["prompt"])
        job["background_textures"].pop()
        with patch.object(site, "call_openrouter") as call, self.assertRaisesRegex(ValueError, "不匹配"):
            site.process_batch_group(job, [files[0]], 1)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
