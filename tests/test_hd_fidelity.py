"""Local HD regression tests. Provider requests use in-memory responses only."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageOps

from Department.视觉设计部.xiaoha import hd_fidelity as hd
from Department.视觉设计部.xiaoha import openrouter_image_site as site


def encode(image, fmt="PNG", **options):
    stream = io.BytesIO()
    image.save(stream, fmt, **options)
    return stream.getvalue()


def url(image):
    return site.image_bytes_to_data_url(encode(image), "image/png")


def decode(data):
    if isinstance(data, str):
        data = site.decode_data_url(data)[0]
    return Image.open(io.BytesIO(data))


def photo(size=(120, 180)):
    w, h = size
    image = Image.new("RGB", size, (198, 142, 113))
    draw = ImageDraw.Draw(image)
    draw.ellipse((w//4, h//5, 3*w//4, 4*h//5), fill=(65, 87, 103))
    for point, color in zip(((0, 0), (w-10, 0), (0, h-10), (w-10, h-10)),
                            ((235, 60, 50), (40, 175, 60), (40, 64, 201), (192, 133, 69))):
        x, y = point
        draw.rectangle((x, y, x+9, y+9), fill=color)
    return image


def canvas_request(payload):
    data = json.dumps(payload).encode()
    handler = SimpleNamespace(headers={"Content-Length": str(len(data))}, rfile=io.BytesIO(data), send_json=Mock())
    name = "serve_infinite_canvas_image_feature" if "feature" in payload else "serve_infinite_canvas_model_hd"
    with patch.object(site, "record_infinite_canvas_usage"):
        getattr(site.JimengStaticRequestHandler, name)(handler, "auth_user=tester&auth_token=" + site.build_auth_token("tester"))
    return handler.send_json.call_args.args[0]


class HdFidelityTests(unittest.TestCase):
    def assert_preserved(self, source, actual):
        expected = source.resize(actual.size, Image.Resampling.LANCZOS)
        diff = np.asarray(actual, dtype=np.int16) - np.asarray(expected, dtype=np.int16)
        self.assertLessEqual(int(np.abs(diff).max()), 6)
        np.testing.assert_array_equal(diff[:, :, 0], diff[:, :, 1])
        np.testing.assert_array_equal(diff[:, :, 1], diff[:, :, 2])
        self.assertIn("icc_profile", actual.info)
        for x in (2, actual.width - 3):
            for y in (2, actual.height - 3):
                self.assertEqual(actual.getpixel((x, y)), expected.getpixel((x, y)))

    def test_sharper_detail_survives_while_global_color_bias_is_removed(self):
        source = photo((240, 520)).filter(ImageFilter.GaussianBlur(1))
        detail = source.filter(ImageFilter.UnsharpMask(radius=1.3, percent=110, threshold=1))
        cast = Image.fromarray(np.uint8(np.asarray(detail, np.int16).clip(15, 235) + [14, -14, 9]))
        data, size, fallback = hd.protect_result(encode(source), encode(cast))
        self.assertFalse(fallback)
        output = decode(data)
        self.assertEqual(size, source.size)
        self.assert_preserved(source, output)
        self.assertNotEqual(source.tobytes(), output.tobytes())
        self.assertGreater(np.var(np.diff(np.asarray(output.convert("L"), float), axis=1)),
                           np.var(np.diff(np.asarray(source.convert("L"), float), axis=1)))

    def test_shift_and_wrong_aspect_do_not_replace_or_crop_original(self):
        source = photo()
        shifted = Image.new("RGB", source.size, "white")
        shifted.paste(source, (25, 13))
        for candidate in (shifted, photo((500, 200)), ImageOps.mirror(source)):
            with self.subTest(size=candidate.size):
                result = site.finalize_portrait_hd_result(
                    {"images": [url(candidate)]}, {"data": encode(source)}, preserve_native_resolution=True)
                self.assertIn("错位", result["hd_notice"])
                output = decode(result["images"][0])
                self.assertEqual(output.size, (333, 500) if candidate.width == 500 else source.size)
                self.assert_preserved(source, output)

    def test_exif_and_icc_are_applied_to_upload_preview_and_output(self):
        raw = photo()
        exif = Image.Exif()
        exif[274] = 6
        data = encode(raw, exif=exif, icc_profile=hd.SRGB.tobytes())
        corrected = raw.transpose(Image.Transpose.ROTATE_270)
        prepared, _ = hd.prepare_input(data)
        preview = site.uploaded_input_to_data_url({"data": data}, hd_preview=True)
        output, _, fallback = hd.protect_result(data, encode(corrected))
        self.assertFalse(fallback)
        for item in (prepared["data"], preview, output):
            actual = decode(item)
            self.assertEqual(actual.size, corrected.size)
            self.assertEqual(actual.tobytes(), corrected.tobytes())
            self.assertNotIn(274, actual.getexif())

    def test_tagged_non_rgb_profile_and_corrupt_source_profile(self):
        lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB"))
        image = Image.new("LAB", (12, 14), (158, 132, 155))
        expected = ImageCms.profileToProfile(image, lab, hd.SRGB, outputMode="RGB")
        data = encode(image, "TIFF", icc_profile=lab.tobytes())
        self.assertEqual(hd.read_srgb(data).tobytes(), expected.tobytes())
        with self.assertRaisesRegex(RuntimeError, "ICC"):
            hd.prepare_input(encode(photo(), icc_profile=b"not-a-profile"))

    def test_original_alpha_is_retained_even_when_provider_flattens(self):
        source = photo().convert("RGBA")
        source.putalpha(Image.linear_gradient("L").resize(source.size))
        submitted, _ = hd.prepare_input(encode(source))
        candidate = decode(submitted["data"]).resize((240, 360))
        data, size, _ = hd.protect_result(encode(source), encode(candidate), preserve_native_resolution=True)
        actual = decode(data)
        self.assertEqual(size, (240, 360))
        self.assertEqual(actual.mode, "RGBA")
        expected = source.resize(size, Image.Resampling.LANCZOS)
        np.testing.assert_array_equal(np.asarray(actual.getchannel("A")), np.asarray(expected.getchannel("A")))

    def test_jimeng_url_and_base64_submit_identical_pixels_and_restore_extreme_ratio(self):
        source = photo((60, 300))
        with TemporaryDirectory() as folder:
            uploads = []
            for base in ("", "https://upload.example.test"):
                def submit(action, body, **kwargs):
                    if base:
                        data = (Path(folder) / body["image_urls"][0].split("/")[-1]).read_bytes()
                    else:
                        data = base64.b64decode(body["binary_data_base64"][0])
                    uploads.append(data)
                    self.assertEqual(decode(data).size, (100, 300))
                    self.assertEqual(body["scale"], 0)
                    self.assertEqual(body["resolution"], "8k")
                    return {"code": 10000, "data": {"task_id": "hd-test"}}

                with (
                    patch.object(site, "get_jimeng_public_upload_base_url", return_value=base),
                    patch.object(site, "ensure_jimeng_upload_dir", return_value=Path(folder)),
                    patch.object(site, "prepare_jimeng_i2i_uploaded_input", side_effect=AssertionError("double encoding")),
                    patch.object(site, "jimeng_signed_post", side_effect=submit),
                    patch.object(site, "poll_jimeng_task_result",
                                 side_effect=lambda *a, **k: {"images": [url(decode(uploads[-1]).resize((200, 600)))]}),
                ):
                    result = site.call_jimeng_hd_upscale([{"data": encode(source)}])
                self.assertNotIn("hd_notice", result)
                self.assertEqual(result["target_size"], (120, 600))
                self.assert_preserved(source, decode(result["images"][0]))
            self.assertEqual(uploads[0], uploads[1])

    def test_oversized_upload_respects_edge_bytes_and_aspect_bounds(self):
        noise = Image.fromarray(np.random.default_rng(7).integers(0, 256, (91, 740, 3), dtype=np.uint8))
        uploaded, _ = hd.prepare_input(encode(noise), max_edge=510, max_bytes=26000, max_ratio=3)
        image = decode(uploaded["data"])
        self.assertLessEqual(len(uploaded["data"]), 26000)
        self.assertLessEqual(max(image.size), 510)
        self.assertLessEqual(image.width, 3 * image.height)

    def test_jimeng_returns_native_file_for_grid_rounding_and_sends_local_input_inline(self):
        source = photo((735, 919))
        # Same aspect drift as the observed 6582 x 8192 output, at half resolution.
        resized = source.resize((3291, 4096))
        raw = encode(resized, compress_level=1)
        response = {"images": ["https://example.test/asset.png"]}
        with (
            patch.object(site, "get_jimeng_public_upload_base_url", return_value="http://localhost:8000/jimeng_uploads"),
            patch.object(site, "save_uploaded_inputs_for_jimeng", side_effect=AssertionError("unreachable URL")),
            patch.object(site, "jimeng_signed_post", return_value={"code": 10000, "data": {"task_id": "hd"}}) as sent,
            patch.object(site, "poll_jimeng_task_result", return_value=response),
            patch.object(site, "load_image_bytes_from_url", return_value=(raw, "application/octet-stream")),
            patch.object(hd, "protect_result", side_effect=AssertionError("unexpected local enhancement")),
        ):
            result = site.call_jimeng_hd_upscale([{"data": encode(source)}])
        self.assertIn("binary_data_base64", sent.call_args.args[1])
        self.assertNotIn("hd_notice", result)
        self.assertEqual(result["target_size"], resized.size)
        self.assertEqual(site.decode_data_url(result["images"][0]), (raw, "image/png"))

    def test_jimeng_detail_selection_is_preserved_for_single_and_batch(self):
        source = photo()
        item = {"data": encode(source), "name": "test.png", "type": "image/png"}
        with (
            patch.object(site, "get_jimeng_public_upload_base_url", return_value=""),
            patch.object(site, "jimeng_signed_post", return_value={"code": 10000, "data": {"task_id": "hd"}}) as sent,
            patch.object(site, "poll_jimeng_task_result", return_value={"images": [url(source)]}),
        ):
            for scale, resolution in ((0, "8k"), (20, "8k"), (50, "8k"), (50, "4K"), (0, "4k")):
                for batch in (False, True):
                    with self.subTest(scale=scale, resolution=resolution, batch=batch):
                        result = site.run_feature_job({
                            "feature": site.get_feature_by_key(site.JIMENG_HD_FEATURE_KEY),
                            "model": site.JIMENG_HD_MODEL_NAME, "output_mode": "image", "prompt": "",
                            "uploaded_files": [item], "batch_groups": [[item]] if batch else [],
                            "jimeng_detail_scale": scale, "jimeng_resolution": resolution, "_defer_feature_finalize": True,
                        })
                        self.assertEqual(sent.call_args.args[1]["scale"], scale)
                        self.assertEqual(sent.call_args.args[1]["resolution"], resolution.lower())
                        self.assertEqual(result["resolution"], resolution.lower())
                        self.assertIn(resolution.upper(), result["channel"])
                        self.assertEqual(result["images"], [url(source)])
            sent.reset_mock()
            with self.assertRaises(ValueError):
                site.call_jimeng_hd_upscale([item], detail_scale=101)
            with self.assertRaises(ValueError):
                site.call_jimeng_hd_upscale([item], resolution="1k")
            sent.assert_not_called()

    def test_jimeng_still_handles_transparency_and_displaced_content(self):
        source = photo()
        displaced = ImageOps.flip(source).rotate(40)
        self.assertIsNone(hd.native_upscale_info(encode(source), encode(displaced)))
        alpha = Image.new("L", source.size, 255)
        alpha.paste(0, (0, 0, 8, 8))
        source.putalpha(alpha)
        prepared, _ = hd.prepare_input(encode(source))
        result = site.finalize_portrait_hd_result(
            {"images": [url(decode(prepared["data"]))]}, {"data": encode(source)},
            preserve_native_resolution=True, prefer_native_file=True,
        )
        restored = decode(result["images"][0])
        self.assertEqual(restored.getchannel("A").tobytes(), alpha.tobytes())

    def test_batch_hd_workbench_sends_one_detail_prompt_at_default_4k(self):
        feature = site.get_feature_by_key("hd_batch")
        prompt = site.build_prompt(feature, "保留原有编织纹理", site.DEFAULT_ASPECT_RATIO, "")
        source = photo()
        with patch.object(site, "call_openrouter_images_api", return_value={"images": [url(source)]}) as api:
            site.run_feature_job({
                "feature": feature, "model": site.NANO_BANANA_MODEL, "output_mode": "image",
                "prompt": prompt, "batch_groups": [[{"data": encode(source)}]], "_defer_feature_finalize": True,
            })
        self.assertEqual(api.call_args.kwargs["resolution"], "4K")
        text = api.call_args.kwargs["prompt"]
        for detail in ("4K", "毛孔", "JPEG", "保留原有编织纹理", "GLOBAL GEOMETRY LOCK"):
            self.assertEqual(text.count(detail), 1)
        for unwanted in ("第二张", "第2张", "background extension"):
            self.assertNotIn(unwanted, text)

    def test_natural_texture_is_bound_per_job_and_never_adds_a_second_photo(self):
        from Department.视觉设计部.xiaoha.feature_prompts import BATCH_HD_DETAILS, BATCH_HD_NATURAL

        feature = site.get_feature_by_key("hd_batch")
        natural = dict(feature, default_prompt=BATCH_HD_NATURAL)
        note = "保留标签 {A}"
        inputs = [photo(), photo((140, 100))]
        batches = [[{"data": encode(image)}] for image in inputs]
        expected = [url(image) for image in inputs]
        for resolution in ("4K", "2K"):
            with self.subTest(resolution=resolution), patch.object(
                site, "call_openrouter_images_api", side_effect=[{"images": [item]} for item in expected],
            ) as api:
                result = site.run_feature_job({
                    "feature": natural, "model": site.NANO_BANANA_MODEL, "output_mode": "image",
                    "prompt": site.build_prompt(natural, note, site.DEFAULT_ASPECT_RATIO, ""),
                    "resolution": resolution, "batch_concurrency": 1, "batch_groups": batches,
                    "_defer_feature_finalize": True,
                })
                self.assertEqual(result["images"], expected)
                self.assertEqual(api.call_count, 2)
                for call in api.call_args_list:
                    self.assertEqual(len(call.kwargs["uploaded_files"]), 1)
                    text = call.kwargs["prompt"]
                    self.assertIn(BATCH_HD_NATURAL.format(output_size=resolution), text)
                    self.assertIn(note, text)
                    self.assertNotIn(BATCH_HD_DETAILS, text)
                    self.assertEqual(text.count("GLOBAL GEOMETRY LOCK"), 1)
        self.assertEqual(feature["default_prompt"], BATCH_HD_DETAILS)

    def test_batch_hd_never_adds_gray_borders_or_reencodes_model_jpeg(self):
        source = photo((210, 345))
        raw = encode(photo((1152, 2048)), "JPEG", quality=93, icc_profile=hd.SRGB.tobytes())
        model_url = site.image_bytes_to_data_url(raw, "image/jpeg")

        def generate(**kwargs):
            submitted = decode(kwargs["uploaded_files"][0]["data"])
            self.assertEqual(kwargs["aspect_ratio"], "9:16")
            self.assertEqual(kwargs["resolution"], "4K")
            self.assertEqual(submitted.size, source.size)
            self.assertEqual(submitted.tobytes(), source.tobytes())
            self.assertNotIn("灰边", kwargs["prompt"])
            return {"images": [model_url]}

        with patch.object(site, "call_openrouter_images_api", side_effect=generate), patch.object(
            site, "finalize_portrait_hd_result", side_effect=AssertionError("unexpected postprocessing")
        ):
            result = site.call_portrait_hd_upscale([{"data": encode(source)}])
        self.assertNotIn("hd_notice", result)
        self.assertEqual(result["images"], [model_url])
        self.assertEqual(site.decode_data_url(result["images"][0]), (raw, "image/jpeg"))

    def test_workbench_batch_and_single_keep_model_bytes_despite_stale_target_size(self):
        source = photo((143, 258))
        upload = {"data": encode(source), "name": "first.png", "type": "image/png"}
        generated = url(photo((720, 300)))
        for batch in (False, True):
            with self.subTest(batch=batch), patch.object(site, "call_openrouter_images_api",
                    return_value={"images": [generated]}), patch.object(
                    site, "resize_image_to_exact_size", side_effect=AssertionError("stretch")):
                context = {"feature": site.get_feature_by_key("hd_batch"), "model": site.NANO_BANANA_MODEL,
                           "prompt": "", "output_mode": "image", "uploaded_files": [upload],
                           "generation_settings": {"model": site.NANO_BANANA_MODEL, "resolution": "4K"},
                           "target_size": (820, 820), "_defer_feature_finalize": True}
                if batch:
                    context["batch_groups"] = [[upload]]
                result = site.run_feature_job(context)
                self.assertEqual(result["images"], [generated])
                self.assertNotIn("错位", result.get("text", ""))

    def test_batch_hd_comparison_history_and_zip_use_model_original(self):
        raw = encode(photo((384, 640)), "JPEG", quality=89)
        model_url = site.image_bytes_to_data_url(raw, "image/jpeg")
        upload = {"data": encode(photo()), "name": "source.png", "type": "image/png"}
        with (
            TemporaryDirectory() as folder,
            patch.object(site, "DB_IMAGE_DIR", Path(folder)),
            patch.object(site, "get_jimeng_public_upload_base_url", return_value=""),
            patch.object(site, "insert_history_db_record"),
            patch.object(site, "call_openrouter_images_api", return_value={"images": [model_url]}),
            patch.object(site.components, "html") as render,
        ):
            result = site.run_feature_job({
                "feature": site.get_feature_by_key("hd_batch"), "model": site.NANO_BANANA_MODEL,
                "prompt": "", "output_mode": "image", "batch_groups": [[upload]],
            })
            records = result["history_records"]
            original = Path(records[0]["original_images"][0])
            self.assertEqual(original.parent, Path(folder))
            self.assertEqual(original.read_bytes(), raw)
            self.assertNotEqual(str(original), records[0]["thumbnail_images"][0])
            sources = site.build_result_download_sources(result["images"], records)
            self.assertEqual(site.load_image_bytes_from_url(sources[0])[0], raw)
            with patch.object(site, "build_history_download_public_url", return_value="https://local.test/raw.jpg"):
                for feature_key in ("hd_batch", site.JIMENG_HD_FEATURE_KEY):
                    site.render_before_after_compare_gallery(
                        result["source_images"], result["images"], result["captions"], feature_key,
                        download_images=sources,
                    )
                    html = render.call_args.args[0]
                    self.assertIn('"result": "https://local.test/raw.jpg"', html)
                    self.assertIn('"view": "https://local.test/raw.jpg"', html)
            archive = site.build_history_download_archive_bytes(site.flatten_history_items(records))
            with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
                name, = zipped.namelist()
                self.assertEqual(zipped.read(name), raw)

    def test_seedream_large_coprime_size_uses_nearby_valid_ratio(self):
        original = (3799, 4217)
        w, h = map(int, hd.seedream_request_size(*original).split("x"))
        self.assertLessEqual(w * h, 8294400)
        self.assertGreaterEqual(w * h, 921600)
        self.assertLessEqual(abs(w - h * original[0] / original[1]), 1)

    def test_canvas_nano_and_seedream_use_one_input_and_safe_outputs(self):
        source = photo()
        for method, function in (("nano-banana-3", "call_openrouter_images_api"),
                                 ("seedream-5-5", "call_ark_seedream_images_api")):
            with self.subTest(method=method), patch.object(site, "get_model_reference_files") as refs, patch.object(
                    site, function, return_value={"images": [url(photo((500, 180)))]}) as request:
                response = canvas_request({"method": method, "image": url(source)})
                self.assertTrue(response["success"], response.get("message"))
                refs.assert_not_called()
                self.assertEqual(len(request.call_args.kwargs["uploaded_files"]), 1)
                if method == "seedream-5-5":
                    w, h = map(int, request.call_args.kwargs["size"].split("x"))
                    self.assertEqual(w * 3, h * 2)
                    self.assertIn(f"{w}x{h}", request.call_args.kwargs["prompt"])
                self.assertIn("错位", response["hdNotice"])
                self.assertEqual((response["width"], response["height"]), source.size)
                self.assert_preserved(source, decode(response["image"]))

    def test_canvas_jimeng_uses_protected_result_and_notice(self):
        source = photo()
        with (
            patch.object(site, "get_jimeng_public_upload_base_url", return_value=""),
            patch.object(site, "jimeng_signed_post", return_value={"code": 10000, "data": {"task_id": "hd"}}),
            patch.object(site, "poll_jimeng_task_result", return_value={"images": [url(photo((300, 300)))]}),
        ):
            response = canvas_request({"feature": site.JIMENG_HD_FEATURE_KEY, "images": [url(source)]})
        self.assertTrue(response["success"], response.get("message"))
        self.assertEqual((response["width"], response["height"]), (200, 300))
        self.assertIn("错位", response["hdNotice"])
        self.assert_preserved(source, decode(response["image"]))
