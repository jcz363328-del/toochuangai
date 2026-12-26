"""Keep HD output geometry, colour and transparency anchored to the uploaded image."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps


SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def read_srgb(data: bytes, *, luminance_only=False) -> Image.Image:
    """Apply orientation before sizing. Convert tagged pixels instead of dropping their profile."""
    with Image.open(io.BytesIO(data)) as image:
        ImageOps.exif_transpose(image, in_place=True)
        alpha = None
        if not luminance_only and (image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info):
            alpha = image.convert("RGBA").getchannel("A")
        profile = image.info.get("icc_profile")
        if profile:
            try:
                pixels = image if image.mode in ("L", "CMYK", "LAB", "RGB") else image.convert("RGB")
                rgb = ImageCms.profileToProfile(
                    pixels, ImageCms.ImageCmsProfile(io.BytesIO(profile)), SRGB,
                    outputMode="RGB",
                )
            except (OSError, ValueError, ImageCms.PyCMSError) as exc:
                raise RuntimeError("无法正确转换图片色彩配置，请使用带有效 ICC 配置的图片或 sRGB 图片。") from exc
        elif luminance_only:
            return image.convert("L")
        else:
            rgb = image.convert("RGB")
        rgb.info.clear()
        if alpha is not None:
            rgb.putalpha(alpha)
        return rgb.convert("L") if luminance_only else rgb


def proportional_size(size, long_edge):
    scale = long_edge / max(size)
    return tuple(max(1, round(d * scale)) for d in size)


@dataclass(frozen=True)
class InputFrame:
    size: tuple[int, int]
    content: tuple[int, int, int, int]

    def result_box(self, size):
        return tuple(round(p * size[i % 2] / self.size[i % 2]) for i, p in enumerate(self.content))


def _encode(image, fmt, **kwargs):
    output = io.BytesIO()
    image.save(output, format=fmt, **kwargs)
    return output.getvalue()


def _on_white(image):
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image


def prepare_input(data, *, aspect_ratio="", max_edge=None, max_bytes=None, max_ratio=None):
    """Use one sRGB upload for both Jimeng transports. Pad only the provider copy."""
    image = _on_white(read_srgb(data))
    if max_edge and max(image.size) > max_edge:
        image = image.resize(proportional_size(image.size, max_edge), Image.Resampling.LANCZOS)
    w, h = image.size
    if aspect_ratio:
        a, b = map(int, aspect_ratio.split(":"))
        frame_size = (max(w, round(h * a / b)), max(h, round(w * b / a)))
    elif max_ratio:
        frame_size = (max(w, math.ceil(h / max_ratio)), max(h, math.ceil(w / max_ratio)))
    else:
        frame_size = image.size
    frame = None
    if frame_size != image.size:
        left, top = (frame_size[0] - w) // 2, (frame_size[1] - h) // 2
        frame = InputFrame(frame_size, (left, top, left + w, top + h))
        canvas = Image.new("RGB", frame_size, (128, 128, 128))
        canvas.paste(image, (left, top))
        image = canvas

    encoded = _encode(image, "PNG", compress_level=3)
    if not max_bytes or len(encoded) <= max_bytes:
        return {"data": encoded, "name": "hd_input.png", "type": "image/png"}, frame
    # Avoid chroma subsampling and severe JPEG artefacts on high-entropy inputs.
    for _ in range(4):
        for quality in (95, 90, 84):
            encoded = _encode(image, "JPEG", quality=quality, subsampling=0, optimize=True)
            if len(encoded) <= max_bytes:
                return {"data": encoded, "name": "hd_input.jpg", "type": "image/jpeg"}, frame
        edge = int(max(image.size) * math.sqrt(max_bytes / len(encoded)) * 0.95)
        if edge < 1:
            break
        new_size = proportional_size(image.size, edge)
        if max_ratio:
            new_size = tuple(max(d, math.ceil(edge / max_ratio)) for d in new_size)
        image = image.resize(new_size, Image.Resampling.LANCZOS)
    raise RuntimeError("原图压缩后仍超过即梦智能超清 4.7 MB 上限，请减小原图尺寸。")


def seedream_request_size(width, height):
    from .generation_settings import SEEDREAM_MAX_PIXELS, seedream_size_for_canvas

    try:
        return seedream_size_for_canvas(width, height)
    except ValueError:
        # Coprime pixel dimensions may not have an exact integer multiple in range.
        # Reserve room for rounding. The result is still anchored to the source.
        scale = math.sqrt(0.99 * SEEDREAM_MAX_PIXELS / (width * height))
        w, h = round(width * scale), round(height * scale)
        return f"{max(w, math.ceil(h / 16))}x{max(h, math.ceil(w / 16))}"


def _matches_ratio(size, expected):
    w, h = size
    a, b = expected
    # Both input padding and the provider's output grid are rounded in their own
    # coordinates. One pixel of input rounding can represent many output pixels.
    return min(w, h) > 0 and abs(w * b - h * a) <= max(a, b) + max(w, h)


def _aligned(source, candidate):
    """Compare structure independently of overall exposure or colour shifts."""
    size = proportional_size(source.size, min(512, max(source.size)))

    def structure(image):
        preview = image.resize(size, Image.Resampling.BILINEAR)
        small = np.asarray(_on_white(preview).convert("L"), np.float32)
        return small - cv2.GaussianBlur(small, (0, 0), 3)

    x, y = structure(source), structure(candidate)
    energy = float(np.mean(x * x) + np.mean(y * y))
    return energy < 1 or 2 * float(np.mean(x * y)) >= 0.80 * energy


def native_upscale_info(source_data: bytes, result_data: bytes):
    """Accept a complete, aligned Jimeng frame without resampling or re-encoding it."""
    with Image.open(io.BytesIO(source_data)) as original, Image.open(io.BytesIO(result_data)) as result:
        mime = Image.MIME.get(result.format)
        if mime not in {"image/png", "image/jpeg", "image/webp"} or getattr(result, "is_animated", False):
            return None
        if result.getexif().get(274, 1) != 1:
            return None
        source = ImageOps.exif_transpose(original)
        if source.mode in ("RGBA", "LA", "PA") or "transparency" in source.info:
            if source.convert("RGBA").getchannel("A").getextrema()[0] < 255:
                return None  # The provider copy was flattened onto white. Restore alpha locally.
        w, h = result.size
        a, b = source.size
        # The 8K provider grid returned 6582×8192 for a 735×919 input (0.46% drift).
        # Allow up to 1% here only. Keep the stricter geometry checks for other tools.
        if max(w, h) < max(a, b) or abs(w * b - h * a) > 0.01 * max(w * b, h * a):
            return None
        if Image.MAX_IMAGE_PIXELS and w * h > Image.MAX_IMAGE_PIXELS:
            raise RuntimeError("高清结果的像素数量超过安全处理范围，请检查原图和返回图尺寸。")
        return (result.size, mime) if _aligned(source, result) else None


def _enhance(base, candidate):
    """Add only small, matching luminance details. Keep channel differences and alpha intact."""
    # Process overlapping strips so an 8K job doesn't need multiple full float RGB buffers.
    width, height = base.size
    source_luma = base.convert("L")
    for start in range(0, height, 256):
        end = min(start + 256, height)
        top, bottom = max(0, start - 6), min(height, end + 6)
        box = (0, top, width, bottom)
        rows = slice(start - top, end - top)
        src = np.asarray(source_luma.crop(box), np.float32)
        src_detail = src - cv2.GaussianBlur(src, (7, 7), 1.2)
        if candidate is None:
            # Never import displaced edges, even if the provider returned the requested size.
            delta = src_detail * 0.35
        else:
            gen = np.asarray(candidate.crop(box), np.float32)
            detail = gen - cv2.GaussianBlur(gen, (7, 7), 1.2)
            support = cv2.GaussianBlur(np.abs(src_detail), (7, 7), 1.2)
            # Do not transfer new edges into flat skin, or weaken/reverse an existing edge.
            gain = np.maximum(np.abs(detail) - np.abs(src_detail), 0)
            delta = np.sign(detail) * np.minimum(gain, support * 1.5)
            delta[detail * src_detail < 0] = 0
            disagreement = cv2.GaussianBlur(np.abs(detail - src_detail), (7, 7), 1.2)
            delta *= np.clip((12 - disagreement) / 8, 0, 1)
        box = (0, start, width, end)
        pixels = np.array(base.crop(box))
        rgb = pixels[:, :, :3]
        shift = np.rint(np.clip(delta[rows], -6, 6)).astype(np.int16)
        if base.mode == "RGBA":
            shift[pixels[:, :, 3] != 255] = 0
        shift = np.clip(shift, -rgb.min(axis=2).astype(np.int16), 255 - rgb.max(axis=2))
        rgb[:] = rgb + shift[:, :, None]
        base.paste(Image.fromarray(pixels), box)


def protect_result(source_data, result_data, *, preserve_native_resolution=False, frame=None):
    """Return the complete source field of view, output pixel dimensions and fallback status."""
    source = read_srgb(source_data)
    candidate = read_srgb(result_data, luminance_only=True)
    target = source.size
    if preserve_native_resolution:
        target = proportional_size(source.size, max(max(source.size), max(candidate.size)))
        if Image.MAX_IMAGE_PIXELS and target[0] * target[1] > Image.MAX_IMAGE_PIXELS:
            raise RuntimeError("高清结果的像素数量超过安全处理范围，请检查原图和返回图尺寸。")
    if frame and _matches_ratio(candidate.size, frame.size):
        candidate = candidate.crop(frame.result_box(candidate.size))
    if not _matches_ratio(candidate.size, source.size) or not _aligned(source, candidate):
        candidate = None
    elif candidate.size != target:
        candidate = candidate.resize(target, Image.Resampling.LANCZOS)
    if source.size != target:
        source = source.resize(target, Image.Resampling.LANCZOS)
    _enhance(source, candidate)
    return _encode(source, "PNG", icc_profile=SRGB.tobytes()), target, candidate is None
