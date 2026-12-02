"""Prepare and generate the A+ first-screen selling points image."""

from __future__ import annotations

from ..generation_settings import seedream_size_for_canvas
from contextvars import ContextVar
import re

from PIL import Image, ImageChops, ImageFilter
from typing import Any


DEFAULT_PROMPT = "保留底稿尺寸和原有元素，把一个主卖点自然融入纸面留白。尽可能利用所有素材元素，保持整体协调、衔接自然。产品等比呈现，图文完整，避免裁断、遮挡或局部缺失，输出整图。"
sending_fusion_prompt = ContextVar("sending_fusion_prompt", default=False)


def detect_first_screen_fill_bounds(
    source,
    *,
    ImageStat,
    _detect_solid_first_screen_fill_start,
) -> tuple[int, int]:
    best = (0, 0)
    try:
        best = (_detect_solid_first_screen_fill_start(source), source.height)
    except RuntimeError:
        pass
    # Colored gradients, side borders and footer decorations are valid templates.
    rgb = source.convert('RGB')
    margin = max(1, rgb.width // 6)
    center = rgb.crop((margin, 0, rgb.width - margin, rgb.height))
    background = ImageStat.Stat(center.crop((0, rgb.height // 2, center.width, rgb.height))).median
    start = None
    for y in range(rgb.height):
        row = ImageStat.Stat(center.crop((0, y, center.width, y + 1)))
        blank = max(row.stddev) < 18 and max(abs(a-b) for a,b in zip(row.mean, background)) < 60
        if blank and start is None:
            start = y
        if start is not None and (not blank or y == rgb.height - 1):
            end = y if not blank else y + 1
            if start >= rgb.height * .08 and end - start > best[1] - best[0]:
                best = (start, end)
            start = None
    if best[1] - best[0] < max(16, round(rgb.height * .1)):
        raise RuntimeError("未检测到足够的安全填充区域，请使用留白更充足的底稿；不会自动覆盖已有元素。")
    return best


def build_first_screen_fill_mask(
    source,
    manual_start,
    *,
    Image,
    ImageChops,
    ImageDraw,
    ImageFilter,
    ImageStat,
    detect_first_screen_fill_bounds,
) -> Image.Image:
    """Only connected, low-detail background is editable, including below the hero."""
    if manual_start and not 0 < manual_start < source.height:
        raise RuntimeError("填充起始高度必须小于底稿总高度。")
    start, end = detect_first_screen_fill_bounds(source)
    rgb = source.convert('RGB')
    margin = max(1, source.width // 10)
    background = ImageStat.Stat(rgb.crop((margin, start, source.width-margin, end))).median
    channels = rgb.split()
    distances = [ImageChops.difference(channel, Image.new('L', rgb.size, round(color)))
                 for channel, color in zip(channels, background)]
    distance = ImageChops.lighter(ImageChops.lighter(distances[0], distances[1]), distances[2])
    eligible = distance.point(lambda value: 255 if value <= 24 else 0)
    # Low-contrast type and thin decorations also count as original content.
    ranges = [ImageChops.subtract(channel.filter(ImageFilter.MaxFilter(5)),
                                 channel.filter(ImageFilter.MinFilter(5))) for channel in channels]
    detail = ImageChops.lighter(ImageChops.lighter(ranges[0], ranges[1]), ranges[2])
    eligible = ImageChops.multiply(eligible, detail.point(lambda value: 255 if value <= 1 else 0))
    draw = ImageDraw.Draw(eligible)
    draw.rectangle((0, 0, source.width-1, start-1), fill=0)
    if end < source.height:
        draw.rectangle((0, end, source.width-1, source.height-1), fill=0)
    if eligible.getbbox() is None:
        raise RuntimeError("未检测到可以安全添加卖点的空白区域，请使用留白更充足的底稿。")
    # The detection band can include paper texture and fading edges. Keep the
    # strict pixel eligibility above, but allow the usable background to sit
    # inside that band rather than requiring it to reach every boundary.
    # Decorative side rails may occupy more than 10% on either side.
    # Require a broad central run matching the sampled background; retain
    # the strict detail mask and component-height check below.
    min_width = max(1, (source.width * 2 + 2) // 3)
    broad_run = re.compile(b'\xff{%d,}' % min_width)
    rows = eligible.tobytes()
    seeds = []
    for y in range(start, end):
        run = broad_run.search(rows[y*source.width:(y+1)*source.width])
        if run:
            x = (run.start() + run.end()) // 2
            if max(abs(value - ref) for value, ref in zip(rgb.getpixel((x, y)), background)) <= 2 or (
                run.start() <= margin and run.end() >= source.width-margin
            ):
                seeds.append((run.end()-run.start(), run.start(), y))
    pixels = eligible.load()
    mask = None
    for _, x, y in sorted(seeds, reverse=True):
        seed = (x, y)
        if pixels[seed] != 255:
            continue
        ImageDraw.floodfill(eligible, seed, 128, thresh=0)
        component = eligible.point(lambda value: 255 if value == 128 else 0)
        bounds = component.getbbox()
        if bounds and bounds[3]-bounds[1] >= max(16, round(source.height*.1)):
            mask = component
            break
        # Visited components cannot be considered a second time.
        eligible = eligible.point(lambda value: 0 if value == 128 else value)
        pixels = eligible.load()
    if mask is None:
        raise RuntimeError("无法确认连续安全的空白区域，请使用留白更充足的底稿；已有元素不会被覆盖。")
    # Add breathing room around every original element, including side/footer art.
    padding = max(2, min(16, round(source.width*.005)))
    mask = mask.filter(ImageFilter.MinFilter(padding*2+1))
    draw = ImageDraw.Draw(mask)
    draw.rectangle((0, 0, source.width-1, padding-1), fill=0)
    draw.rectangle((0, source.height-padding, source.width-1, source.height-1), fill=0)
    draw.rectangle((0, 0, padding-1, source.height-1), fill=0)
    draw.rectangle((source.width-padding, 0, source.width-1, source.height-1), fill=0)
    # A manual height can only restrict the detected safe area, never unlock art.
    if manual_start:
        draw.rectangle((0, 0, source.width-1, manual_start-1), fill=0)
    return mask


def find_first_screen_safe_region(mask) -> tuple[int, int, int, int]:
    """Largest usable all-white rectangle; never clip generated elements with a mask."""
    width, height = mask.size
    min_width = max(16, round(width*.15))
    min_height = max(16, round(height*.08))
    rows = memoryview(mask.convert('L').tobytes())
    heights = [0] * (width+1)
    best_area, best = 0, None
    for y in range(height):
        stack = []
        for x in range(width+1):
            heights[x] = heights[x]+1 if x < width and rows[y*width+x] == 255 else 0
            while stack and heights[stack[-1]] > heights[x]:
                rectangle_height = heights[stack.pop()]
                left = stack[-1]+1 if stack else 0
                rectangle_width = x-left
                # Avoid tiny slivers even when their total area looks large.
                usable_width = min(rectangle_width, rectangle_height*6)
                usable_height = min(rectangle_height, rectangle_width*6)
                area = usable_width*usable_height
                if usable_width >= min_width and usable_height >= min_height and area > best_area:
                    best_area = area
                    inset = (rectangle_width-usable_width)//2
                    best = (left+inset, y+1-usable_height, left+inset+usable_width, y+1)
            stack.append(x)
    if best is None:
        raise RuntimeError("底稿没有足够完整的空白区域容纳卖点素材；请使用留白更充足的底稿，原有元素不会被覆盖。")
    return best


def run_first_screen_selling_points_job(
    job_context,
    *,
    AMAZON_A_PLUS_NATIVE_IMAGE_SIZE,
    Image,
    ImageOps,
    build_a_plus_first_screen_user_override,
    call_openrouter_images_api,
    get_uploaded_file_bytes,
    io,
    select_closest_aspect_ratio,
    is_ark_seedream_model,
    call_seedream_official_image_api,
    load_image_bytes_from_url,
    image_bytes_to_data_url,
) -> dict[str, Any]:
    """Let the image model identify empty space and fuse the supplied selling points."""
    files = list(job_context.get('uploaded_files') or [])
    if len(files) < 2:
        raise RuntimeError("请上传首屏底稿和至少一张卖点素材图。")
    with Image.open(io.BytesIO(get_uploaded_file_bytes(files[0]))) as image:
        size = ImageOps.exif_transpose(image).size
    ratio = select_closest_aspect_ratio(size)
    extra = build_a_plus_first_screen_user_override(str(job_context.get('a_plus_first_screen_requirements') or ''))
    prompt = DEFAULT_PROMPT + ("\n" + extra if extra else "")
    token = sending_fusion_prompt.set(True)
    try:
        model = str(job_context['model'])
        if is_ark_seedream_model(model):
            result = call_seedream_official_image_api(prompt, files, size=seedream_size_for_canvas(*size))
        else:
            rw, rh = map(int, ratio.split(":"))
            if size[0] * rh != size[1] * rw:
                raise ValueError(f"Nano Banana 不支持底稿 {size[0]}×{size[1]} 的精确比例，请选择 Seedream。")
            result = call_openrouter_images_api(
                model=model, prompt=prompt, uploaded_files=files,
                aspect_ratio=ratio, resolution=AMAZON_A_PLUS_NATIVE_IMAGE_SIZE,
            )
    finally:
        sending_fusion_prompt.reset(token)
    if not result.get('images'):
        raise RuntimeError("卖点融合未返回图片。")
    images = []
    for url in result["images"]:
        data, mime = load_image_bytes_from_url(url)
        with Image.open(io.BytesIO(data)) as image:
            output = ImageOps.exif_transpose(image)
            if output.width * size[1] != output.height * size[0]:
                raise RuntimeError(f"模型返回 {output.width}×{output.height}，与底稿 {size[0]}×{size[1]} 比例不符。")
            if output.size != size or image.getexif().get(274, 1) != 1:
                buffer = io.BytesIO()
                output.resize(size, Image.Resampling.LANCZOS).save(buffer, format="PNG")
                data, mime = buffer.getvalue(), "image/png"
        images.append(image_bytes_to_data_url(data, mime))
    return {**result, "images": images}
