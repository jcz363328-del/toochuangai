"""Prepare and generate the A+ first-screen selling points image."""

from __future__ import annotations

import re
from contextvars import ContextVar
from hashlib import sha256
from math import gcd
from typing import Any

from PIL import Image, ImageChops, ImageFilter

from ..generation_settings import media_image_parameters, seedream_size_for_canvas


DEFAULT_PROMPT = "保留底稿尺寸和原有元素，在留白中自由组合参考图里的商品、细节和图文，延续首屏构图，形成一幅连续无分区的 A+ 长图。每个卖点只出现一次，图文准确对应，产品等比。"
DISPLAY_ORDERS = ("产品参数 → 主要卖点", "主要卖点 → 产品参数", "按素材顺序")
sending_fusion_prompt = ContextVar("sending_fusion_prompt", default=False)


def normalize_display_order(value: str | None) -> str:
    if value is None:
        return DISPLAY_ORDERS[0]
    if not isinstance(value, str) or len(value) > 100 or len(value.splitlines()) > 1:
        raise ValueError("卖点展示顺序请填写一行，最多 100 个字符。")
    stages = {}
    for part in re.split(r"→|➡\ufe0f?|[-=]?>|[、，,＞]", value):
        label = part.strip()
        if label:
            stages.setdefault(label.casefold(), label)
    return " → ".join(stages.values()) or DISPLAY_ORDERS[0]


def build_fusion_prompt(user_override: str, extra_notes: str = "", *, display_order: str | None = None) -> str:
    """Use the same editing instructions for the workbench and the canvas."""
    order = normalize_display_order(display_order)
    placement = (
        "按素材顺序从上到下引导视线，从第2张起依次读到首次出现的独立信息。同图内沿用原有阅读顺序。"
        if order == "按素材顺序" else
        f"从上到下的阅读顺序为「{order}」。同类信息按素材顺序阅读。缺少依据的类别直接跳过，不补写标题或占位。"
    )
    return "\n".join(part for part in (
        DEFAULT_PROMPT,
        "第1张是完整底稿。锁定原有人物、商品、Logo、文字、边框和底部装饰，不得移动、删除、重绘或遮挡。"
        "仅在底稿留白内新增内容。第2张起均为卖点参考图，逐图按元素提取商品轮廓、局部细节、使用效果、参数和原文。"
        "舍弃参考图的矩形画幅、原排版、底色和边框。不同参考图的元素可以自由组合，同一张图里的独立卖点也可分开布局。",
        extra_notes.strip(), user_override,
        "先核对是否同款。每条卖点的产品部位或使用效果、原文、数值、单位及标注须在同一张主图中有明确对应关系。"
        "同图多个卖点也要分别配对，标注紧邻所指部位。禁止跨图拼凑同一卖点、互换文案或混用不同款式。"
        "舍弃看不清、相互矛盾或对应不明的信息。无文字时仅呈现可见细节，不推测参数、功效或认证。"
        "补充要求和排序标签不能作为商品事实的依据。",
        "对照底稿和全部素材按含义去重。底稿已有的卖点不再新增，同义表述、不同角度和参数与卖点中的重复信息只保留最清晰完整的一组。"
        "同一事实不得换成标题、图标或角标再次出现。保留其余不同的有效信息。",
        f"{placement}顺序只控制阅读先后，不按图号、类别或卖点划分版面。排序标签、图号和箭头不印在成品上。",
        "从首屏与留白交界处沿用原有配色、光向和纹理向下自然延展，让所有新增元素共用同一片连续背景。"
        "禁止直接拼贴主图、平铺缩略图或整块截图。不要新增分隔线、独立底板、边框、色块分栏、等高卡片或横向硬切。"
        "仅保留自然接触阴影，不新增无关装饰、道具、光晕、炫光或粒子光效。",
        "承接首屏主体朝向，等比放大最有表现力的商品细节作为焦点。主次元素大小错落，"
        "让下一处细节伸入上一处轮廓旁的空隙，相邻元素可前后轻叠，避免遮挡文字、标注和关键部位。"
        "顺着商品轮廓就近排入对应标题和说明，沿用底稿字体，参数名称、数值和单位紧邻对齐。"
        "文字与所指细节可留约半行到一行的距离，按轮廓灵活收紧，避免逐行居中或机械左右交替。"
        "长图下半部过空时优先放大有效细节，不靠拉大间距填满画面。空间不足先调整图文比例和换行，"
        "仍放不下再按顺序保留完整卖点。无可靠新增内容就保留留白。",
        "输出前通看整幅，若能看出某张参考图的边界、拼接缝或横贯画面的空带，调整新增元素的位置和背景衔接，保持主体与文字清晰。"
        "逐条对照来源复核图文、顺序和重复项。文字沿用素材原文，核对首尾字母、数字和单位。"
        "新增图文距有效底稿左右边缘各留至少 6% 的宽度，长文换行，避免截字、遮挡或元素缺失。",
    ) if part)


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


def _pad_template(base, ratio, max_edge):
    """Fit a custom template in a provider frame, recording the exact content box."""
    rw, rh = map(int, ratio.split(":"))
    divisor = gcd(rw, rh)
    rw, rh = rw // divisor, rh // divisor
    if base.width * rh == base.height * rw:
        return None, None
    scale = max((base.width + rw - 1) // rw, (base.height + rh - 1) // rh)
    # Cap before allocating: even a narrow upload can need a large square frame.
    scale = min(scale, max_edge // max(rw, rh))
    cw, ch = rw * scale, rh * scale
    mode = "RGBA" if "A" in base.getbands() or "transparency" in base.info else "RGB"
    template = base.convert(mode)
    template.thumbnail((cw, ch), Image.Resampling.LANCZOS)
    left, top = (cw - template.width) // 2, (ch - template.height) // 2
    canvas = Image.new(mode, (cw, ch), "#808080")
    canvas.paste(template, (left, top))
    return canvas, (left, top, left + template.width, top + template.height)


def _unique_inputs(files, get_uploaded_file_bytes):
    """Keep the base separate and preserve the original numbering for user notes."""
    if len(files) == 2:
        return files, ""
    unique = [files[0]]
    sources = {}
    mapping = []
    for number, material in enumerate(files[1:], 1):
        key = sha256(get_uploaded_file_bytes(material)).digest()
        if key not in sources:
            unique.append(material)
            sources[key] = len(unique)
        mapping.append(f"素材{number}对应图{sources[key]}")
    if len(unique) == len(files):
        return unique, ""
    return unique, "\n重复素材已合并。补充要求中的素材编号仅按以下对应关系处理，" + "、".join(mapping) + "。"


def run_first_screen_selling_points_job(
    job_context,
    *,
    AMAZON_A_PLUS_NATIVE_IMAGE_SIZE,
    OMNIAKEY_MAX_INPUT_IMAGE_EDGE,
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
        base = ImageOps.exif_transpose(image)
        size = base.size
    settings = job_context.get("generation_settings") or {}
    model = str(settings.get("model") or job_context["model"])
    seedream = is_ark_seedream_model(model)
    prompt = job_context.get("prompt") or ""
    if not prompt.startswith(DEFAULT_PROMPT + "\n"):
        prompt = build_fusion_prompt(
            build_a_plus_first_screen_user_override(str(prompt or job_context.get("a_plus_first_screen_requirements") or "")),
            display_order=(job_context.get("feature") or {}).get("selling_point_order"),
        )
    files, mapping = _unique_inputs(files, get_uploaded_file_bytes)
    prompt += mapping or "\n补充要求中的素材1对应输入图2，依此类推。"
    prompt += f"\n第1张的有效底稿为 {size[0]}×{size[1]}。输出一张完整成品，保留四边。底稿尺寸和画布坐标不印在图中，商品尺寸按素材原文保留。"
    canvas_size, frame = size, None
    token = sending_fusion_prompt.set(True)
    try:
        if seedream:
            result = call_seedream_official_image_api(prompt, files, size=seedream_size_for_canvas(*size))
        else:
            ratio = select_closest_aspect_ratio(size)
            resolution = settings.get("resolution") or job_context.get("resolution") or AMAZON_A_PLUS_NATIVE_IMAGE_SIZE
            # GPT presets use a fixed pixel size instead of the requested aspect ratio.
            params = media_image_parameters(model, resolution, ratio)
            canvas_ratio = params.get("size", ratio).replace("x", ":")
            canvas, frame = _pad_template(base, canvas_ratio, OMNIAKEY_MAX_INPUT_IMAGE_EDGE)
            if canvas is not None:
                canvas_size = canvas.size
                buffer = io.BytesIO()
                canvas.save(buffer, format="PNG")
                files[0] = {"name": "template.png", "type": "image/png", "data": buffer.getvalue()}
                prompt += (
                    f"\n图1完整画布为{canvas.width}×{canvas.height}，中央有效底稿范围为"
                    f"左上角({frame[0]},{frame[1]})至右下角({frame[2]},{frame[3]})。"
                    "外围灰色补边仅用于适配比例，必须原样保留。"
                    "禁止移动或缩放底稿，所有新增图文完整放在有效底稿留白内，禁止在补边绘制任何内容。"
                )
            result = call_openrouter_images_api(
                model=model, prompt=prompt, uploaded_files=files,
                aspect_ratio=ratio, resolution=resolution,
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
            # Some models omit the temporary padding. Prefer an exact original
            # aspect ratio even if it is also within rounding distance of the frame.
            original_error = abs(output.width * size[1] / (output.height * size[0]) - 1)
            frame_error = abs(output.width * canvas_size[1] / (output.height * canvas_size[0]) - 1)
            cropped = frame is not None and frame_error < original_error and frame_error <= 0.02
            if cropped:
                box = tuple(round(v * n / d) for v, n, d in zip(frame, output.size * 2, canvas_size * 2))
                output = output.crop(box)
            elif original_error > (0 if seedream else 0.02):
                raise RuntimeError(f"模型返回 {output.width}×{output.height}，与底稿 {size[0]}×{size[1]} 比例不符。")
            if cropped or output.size != size or image.getexif().get(274, 1) != 1:
                buffer = io.BytesIO()
                output.resize(size, Image.Resampling.LANCZOS).save(buffer, format="PNG")
                data, mime = buffer.getvalue(), "image/png"
        images.append(image_bytes_to_data_url(data, mime))
    return {**result, "images": images}
