import io
import unittest
from unittest.mock import patch

from PIL import Image
from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features import canvas_a_plus, hero_free_fusion


def upload(size, color):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "PNG")
    return {"name": color + ".png", "data": data.getvalue(), "type": "image/png"}


def echo(**kwargs):
    return {"images": [site.image_bytes_to_data_url(kwargs["uploaded_files"][0]["data"], "image/png")]}


class FusionTests(unittest.TestCase):
    def setUp(self):
        finalize = patch.object(site, "finalize_feature_job_result", side_effect=lambda c, r, j: r)
        finalize.start()
        self.addCleanup(finalize.stop)

    def test_directed_canvas(self):
        feature = site.get_feature_by_key("poster_fusion")
        self.assertEqual(feature["name"], "首屏定向参考")
        with patch.object(site, "call_openrouter_images_api", return_value={"images": ["ok"]}) as call:
            canvas_a_plus.run_node(site, feature, [{}, {}], "", "test", primary_reference_percent=100,
                                   poster_selections=[["模特"], ["文案", "文字风格", "模特"]])
            prompt = call.call_args.kwargs["prompt"]
            self.assertEqual(prompt.count("模特（"), 2)
            self.assertIn("第2张图必须参考：文案", prompt)
            self.assertIn("文字风格（", prompt)
            with self.assertRaises(ValueError):
                canvas_a_plus.run_node(site, feature, [{}, {}], "", "test", poster_selections=[["模特"]])
            call.assert_called_once()

    def test_free_form_submission(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features import hero_free_fusion as free
st.session_state.selected_feature_key = free.FEATURE_KEY
api = SimpleNamespace(st=st, NANO_BANANA_MODEL=site.NANO_BANANA_MODEL,
    render_image_workbench_header=lambda *a: None, render_result_preview=lambda *a, **kw: None,
    render_multi_image_uploader=lambda *a, **kw: [1, 2], normalize_uploaded_input=lambda x: x,
    select_closest_aspect_ratio=site.select_closest_aspect_ratio,
    submit_feature_job=lambda f, c: st.session_state.update(submitted=c))
free.render(api, site.get_feature_by_key(free.FEATURE_KEY))
""").run()
        self.assertFalse(list(app.exception))
        app.number_input(key="hero_free_fusion_width").set_value(1300)
        app.number_input(key="hero_free_fusion_height").set_value(725)
        app.number_input(key="hero_free_fusion_count").set_value(3)
        app.button(key="hero_free_fusion_generate").click().run()
        self.assertFalse(list(app.exception))
        submitted = app.session_state["submitted"]
        self.assertEqual(submitted["target_size"], (1300, 725))
        self.assertEqual(submitted["max_output_images"], 3)

    def test_batch(self):
        feature = site.get_feature_by_key(hero_free_fusion.FEATURE_KEY)
        self.assertIn(feature["key"], dict(site.SIDE_MENU_FEATURE_GROUPS)["A+"])
        files = [upload((64, 64), c) for c in ("pink", "blue", "green")]
        with patch.object(site, "call_openrouter_images_api", side_effect=echo) as call:
            result = site.run_feature_job(dict(feature=feature, model=site.NANO_BANANA_MODEL,
                uploaded_files=files, target_size=(347, 209), max_output_images=4,
                prompt=hero_free_fusion.build_prompt(347, 209, "春季")))
        self.assertEqual(len(result["images"]), 4)
        self.assertEqual(len({c.kwargs["prompt"] for c in call.call_args_list}), 4)
        for c in call.call_args_list:
            self.assertEqual(c.kwargs["uploaded_files"], files)
        for url in result["images"]:
            self.assertEqual(Image.open(io.BytesIO(site.load_image_bytes_from_url(url)[0])).size, (347, 209))

    def test_custom_canvas_and_workbench(self):
        feature = site.get_feature_by_key("a_plus_first_screen_selling_points")
        for size in ((1464, 3600), (317, 153)):
            files = [upload(size, "pink"), upload((20, 20), "blue")]
            with patch.object(site, "call_openrouter_images_api", side_effect=echo) as call:
                if size[0] == 1464:
                    result = canvas_a_plus.run_node(site, feature, files, "", "test", method="nano-banana-2")
                else:
                    result = site.run_first_screen_selling_points_job(dict(uploaded_files=files, model=site.NANO_BANANA_MODEL))
                request = call.call_args.kwargs
                self.assertEqual(request["uploaded_files"][1:], files[1:])
                w, h = Image.open(io.BytesIO(request["uploaded_files"][0]["data"])).size
                rw, rh = map(int, request["aspect_ratio"].split(":"))
                self.assertEqual(w * rh, h * rw)
                image = Image.open(io.BytesIO(site.load_image_bytes_from_url(result["images"][0])[0]))
                self.assertEqual(image.size, size)
                self.assertEqual(image.getcolors(), [(size[0] * size[1], (255, 192, 203))])
