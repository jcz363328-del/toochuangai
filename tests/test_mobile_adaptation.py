"""Exercise the mobile reflow path without network or database access."""
import io
import json
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features import mobile_adaptation as mobile


def png(size, color):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return site.image_bytes_to_data_url(out.getvalue(), "image/png")


def request(images, count):
    raw = json.dumps(dict(feature="mobile_adaptation", images=images, mobileScreenCount=count)).encode()
    handler = SimpleNamespace(headers={"Content-Length": str(len(raw))}, rfile=io.BytesIO(raw), send_json=Mock())
    site.JimengStaticRequestHandler.serve_infinite_canvas_image_feature(
        handler, "auth_user=tester&auth_token=" + site.build_auth_token("tester"))
    return handler.send_json.call_args.args[0]


class MobileAdaptationTests(unittest.TestCase):
    def test_all_sizes_reflow_one_source_then_check_final_image_and_export_ordered_segments(self):
        source = png((117, 86), "navy")
        review = {"passed": True, "reviewed": True, "quality_score": 9}
        for count in mobile.COUNTS:
            size = (600, 450 * count)
            with (
                self.subTest(count=count),
                patch.object(site, "analyze_main_image_a_plus_mobile_element_inventory",
                             return_value=[{"name": "标签 8 mm", "count": 1}]) as inventory,
                patch.object(site, "call_openrouter_images_api", return_value={"images": [png((120, 90 * count), "green")]}) as draw,
                patch.object(site, "review_main_image_a_plus_candidate", return_value=review) as check,
                patch.object(site, "finalize_feature_job_result", side_effect=lambda c,r,j: r),
            ):
                response = request([source], count)
                self.assertTrue(response["success"], response)
                data = site.decode_data_url(response["image"])[0]
                self.assertEqual(Image.open(io.BytesIO(data)).size, size)
                self.assertEqual(check.call_args.args[0], response["image"])
                self.assertEqual(check.call_args.args[1]["target_size"], size)
                self.assertEqual(check.call_args.args[1]["section_heights"], (450,) * count)
                self.assertEqual(len(draw.call_args.kwargs["uploaded_files"]), 1)
                self.assertEqual(inventory.call_args.args[0], draw.call_args.kwargs["uploaded_files"][0])
                self.assertIn(f"600×{size[1]}", draw.call_args.kwargs["prompt"])
                self.assertIn("标签 8 mm", draw.call_args.kwargs["prompt"])
                self.assertIn("图文对应关系", draw.call_args.kwargs["prompt"])
                archive = site.build_main_image_a_plus_crop_archive(data, "mobile")
                with zipfile.ZipFile(io.BytesIO(archive["data"])) as z:
                    self.assertEqual(len(z.namelist()), count)
                    for name in z.namelist():
                        self.assertEqual(Image.open(io.BytesIO(z.read(name))).size, (600, 450))

    def test_isolated_cutout_keeps_alpha_and_subject_proportions(self):
        raw = io.BytesIO()
        source = Image.new("RGBA", (320, 200))
        source.paste((240, 30, 60, 128), (10, 20, 210, 120))
        source.save(raw, "PNG")
        with patch.object(site, "analyze_main_image_a_plus_mobile_element_inventory", return_value=[{"name": "单品"}]), \
             patch.object(site, "call_openrouter_images_api") as draw, \
             patch.object(site, "finalize_feature_job_result", side_effect=lambda c,r,j: r):
            response = request([site.image_bytes_to_data_url(raw.getvalue(), "image/png")], 1)
        draw.assert_not_called()
        image = Image.open(io.BytesIO(site.decode_data_url(response["image"])[0]))
        self.assertEqual(image.size, (600, 450))
        self.assertEqual(image.getpixel((0,0))[3], 0)
        self.assertEqual(image.getpixel((300,225))[3], 128)
        left, top, right, bottom = image.getbbox()
        self.assertEqual((right-left)/(bottom-top), 2)

    def test_invalid_or_ambiguous_requests_cannot_generate(self):
        image = png((80, 60), "gold")
        with patch.object(site, "run_feature_job") as run:
            for count in (None, 0, 8, True, 1.5, "4"):
                self.assertFalse(request([image], count)["success"])
            self.assertFalse(request([image, image], 3)["success"])
            self.assertFalse(request([], 3)["success"])
            run.assert_not_called()

    def test_a_split_crossing_a_product_overrides_a_high_score(self):
        payload = {"composition_score": 10, "depth_score": 10, "mobile_layout_score": 10,
                   "passed": True, "layout_issues": ["第二屏起点切断商品"]}
        source = png((60, 90), "orange")
        layout = site.get_main_image_a_plus_mobile_layout_for_source((1000, 500), screen_count=2)
        with patch.object(site, "call_openrouter", return_value={"text": json.dumps(payload)}) as review, \
             patch.object(site, "detect_main_image_a_plus_outer_blank_borders", return_value=[]):
            result = site.review_main_image_a_plus_candidate(
                source, layout, site.MAIN_IMAGE_A_PLUS_MODE_MOBILE_ADAPT, source_inputs=[{}])
        self.assertTrue(result["reviewed"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["critical_issue_count"], 1)
        self.assertIn("各屏交界处", review.call_args.kwargs["prompt"])

    def test_non_native_aspect_ratios_keep_subjects_inside_the_center_crop(self):
        self.assertIn("横向 4:3", mobile.composition_rules(1, "4:3"))
        self.assertIn("上下两边各约 12.5%", mobile.composition_rules(4, "1:4"))
        self.assertIn("左右两边各约 11.9%", mobile.composition_rules(7, "1:4"))
        for count in mobile.COUNTS:
            self.assertTrue(site.is_main_image_a_plus_mobile_size((600, 450 * count)))

    def test_repair_keeps_original_source_and_rejects_a_second_failed_review(self):
        source = png((140, 90), "navy")
        context = mobile.build_context(site, site.get_feature_by_key("seedream_mark_edit"), source, 2, "tester")
        with (
            patch.object(site, "analyze_main_image_a_plus_mobile_element_inventory", return_value=[]),
            patch.object(site, "call_openrouter_images_api", return_value={"images": [png((80,120), "gray")]}) as draw,
            patch.object(site, "review_main_image_a_plus_candidate",
                         return_value={"reviewed": True, "passed": False, "missing_elements": ["商品"]}),
            patch.object(site, "finalize_feature_job_result") as save,
        ):
            with self.assertRaisesRegex(RuntimeError, "未通过"):
                site.run_feature_job(context)
            self.assertEqual(draw.call_count, 2)
            first, repair = [call.kwargs for call in draw.call_args_list]
            self.assertEqual(first["uploaded_files"][0], repair["uploaded_files"][0])
            self.assertEqual(len(repair["uploaded_files"]), 2)
            self.assertIn("600×900", repair["prompt"])
            save.assert_not_called()

    def test_workbench_batch_uses_the_selected_source_and_separate_result_slot(self):
        app = AppTest.from_string("""
import streamlit as st
from unittest.mock import patch
from Department.视觉设计部.xiaoha import openrouter_image_site as site
st.session_state.selected_feature_key = "poster_fusion"
st.session_state.auth_username = "tester"
st.session_state.setdefault("background_jobs", {})
st.session_state.setdefault("feature_results", {"poster_fusion": {"images":["one","two"]}})
def submit(feature, context):
    st.session_state.submission = context
    job = {"status": "running"}
    st.session_state.background_jobs[feature["key"]] = job
    return job
with patch.object(site, "submit_feature_job", side_effect=submit), patch.object(site, "sync_background_jobs"):
    site.render_mobile_adaptation(["one", "two"], "group")
""").run()
        self.assertFalse(list(app.exception))
        self.assertEqual(app.selectbox[1].options, [f"{n} 屏 · 600 × {450*n} px" for n in range(1,8)])
        app.selectbox[0].set_value(1)
        app.selectbox[1].set_value(7)
        app.button[0].click().run()
        self.assertFalse(list(app.exception))
        ctx = app.session_state["submission"]
        self.assertEqual(ctx["target_size"], (600, 3150))
        self.assertEqual(ctx["main_image_a_plus_desktop_source"], "two")
        self.assertEqual(ctx["feature"]["key"], "poster_fusion")
        self.assertNotIn("poster_fusion", app.session_state["background_jobs"])
        self.assertEqual(app.session_state["feature_results"]["poster_fusion"]["images"], ["one","two"])
