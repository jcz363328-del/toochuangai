"""Assemble prompts for common Xiaoha features."""

from __future__ import annotations


_HD_GEOMETRY = (
    "GLOBAL GEOMETRY LOCK: Preserve the entire original frame, aspect ratio and proportions. "
    "Uniform scaling only. No cropping, padding, stretching, reframing or outpainting."
)

# Bind only the resolution when the worker starts. The chosen instructions travel with the queued job.
BATCH_HD_NATURAL = (
    "Restore this exact photograph as a finely resolved, full-frame {output_size} editorial photograph. "
    "Apply two visible corrections throughout the original image.\n"
    "1. Correct the lighting cast. When there is a strong orange or red wash, remove most of that cast with "
    "a neutral camera white balance. Make near-white surfaces creamy ivory and neutral shadows clean. "
    "Retain gentle warmth in the lighting, open up blocked dark detail and keep a smooth highlight "
    "roll-off. Keep the subject's individual complexion, original makeup and true product colors. No "
    "whitening, heavy contrast or teal-orange grade.\n"
    "2. Recover fine, tactile photographic detail across the entire scene including the background. Resolve "
    "the actual pattern of woven materials into tiny crossing threads with irregular individual fibers "
    "under the print, following every fold. Keep the shapes and colors of the existing motifs. Preserve "
    "seams, jewelry contours and small metal reflections, along with fine surface imperfections and "
    "textures on furniture and walls. Never flatten or blur these areas. Match the source depth of field.\n"
    "If people are present, keep their exact facial structure, gaze, expression and pose. Preserve soft, "
    "even skin with subtle natural pore variation, fine facial hair, satin highlights and realistic lip "
    "texture. Eyelashes are soft, tapered and naturally grouped, never thick ink spikes. Resolve individual "
    "hairs and wispy flyaways in the shadows. Remove JPEG blocking and color noise while keeping natural, "
    "material-specific microtexture. No artificial sharpening, uniform grain, invented blemishes, makeup "
    "changes or face reshaping. Preserve every existing object, logo, word, shape and placement.\n"
    + _HD_GEOMETRY
)

BATCH_HD_DETAILS = (
    "先消除 JPEG 方块、色阶断层和边缘锯齿，沿原本的纹理方向恢复光学清晰度。让焦内的细发丝根根分明，在暗部也能分辨层次。"
    "眉毛、睫毛应有自然的疏密和细尖，保持眼形、视线、妆容与眼神光。保留皮肤真实的细微起伏、毛孔和原有斑痣，禁止磨皮、美颜、加颗粒或画出新斑点。\n"
    "衣料和商品要能看清材质纹理、接缝和边缘，严格保留原有图案、标识和文字。保留原片景深，不要把焦外背景锐化成杂乱噪点。"
    "避免油画感、塑料皮肤、锐化光晕、双边和重复纹理。\n"
    "以原图为唯一依据。人物身份、五官比例、表情、姿势、肤色、色温、白平衡、明暗与全部物体的位置保持不变。\n"
    + _HD_GEOMETRY
)


def build_batch_hd_prompt(prompt: str, output_size: str) -> str:
    """One source per request. Add the selected resolution only after the job is bound."""
    instructions = str(prompt or "").strip()
    if instructions.startswith(BATCH_HD_NATURAL):
        # Keep any braces in user-supplied instructions literal.
        return instructions.replace("{output_size}", output_size, 1)
    if BATCH_HD_DETAILS not in instructions:
        instructions = "\n".join(filter(None, (instructions, BATCH_HD_DETAILS)))
    return (
        f"请将这张照片做专业级超分辨率修复，交付一张 {output_size} 清晰原片。"
        f"目标是放大到 100% 时，焦点内各处都能看到真实自然、细密连续的细节。\n{instructions}"
    )


def build_prompt(
    feature,
    custom_prompt,
    aspect_ratio,
    extra_notes,
    *,
    A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY,
    A_PLUS_IMAGES_API_FEATURE_KEYS,
    BACKGROUND_TEXTURE_FEATURE_KEY,
    GLOBAL_NO_DISTORTION_RULES,
    IMAGE_SMART_ANALYSIS_FEATURE_KEY,
    JIMENG_HD_FEATURE_KEY,
    MAIN_IMAGE_A_PLUS_FEATURE_KEYS,
    build_a_plus_first_screen_user_override,
    get_feature_min_output_edge,
    parse_size_text,
) -> str:
    if feature.get("key") == A_PLUS_FIRST_SCREEN_SELLING_POINTS_FEATURE_KEY:
        from .features.first_screen_selling_points import build_fusion_prompt
        return build_fusion_prompt(
            build_a_plus_first_screen_user_override(custom_prompt), extra_notes,
            display_order=feature.get("selling_point_order"),
        )

    if feature.get("key") == "hd_batch":
        # The general geometry prompt allows extending the background. HD must keep all four edges.
        return "\n".join(filter(None, (feature.get("default_prompt"), custom_prompt.strip(), extra_notes.strip())))

    sections = [
        f"当前执行功能：{feature['name']}",
        feature.get("default_prompt", ""),
    ]
    if feature.get("output_mode") == "text":
        if custom_prompt.strip():
            sections.append(f"补充关注点：{custom_prompt.strip()}")
        if extra_notes.strip():
            sections.append(f"附加说明：{extra_notes.strip()}")
        if feature.get("key") == IMAGE_SMART_ANALYSIS_FEATURE_KEY:
            sections.append("严格按照功能要求只输出一个有效 JSON 对象，不要输出图片、Markdown、代码围栏、系统提示词或额外说明。")
        else:
            sections.append("最终只输出结构化中文分析报告，不要输出图片、JSON、代码块、系统提示词或与分析无关的说明。")
        return "\n\n".join(part for part in sections if part)
    if feature.get("key") in A_PLUS_IMAGES_API_FEATURE_KEYS:
        size_text = str(feature.get("target_size_text", "")).strip()
        if not size_text:
            target_size = feature.get("target_size")
            if isinstance(target_size, (tuple, list)) and len(target_size) == 2:
                size_text = f"{int(target_size[0])}*{int(target_size[1])}"
        if size_text:
            if feature.get("key") in MAIN_IMAGE_A_PLUS_FEATURE_KEYS:
                parsed_size = parse_size_text(size_text)
                if parsed_size:
                    requested_width, requested_height = parsed_size
                    sections.append(
                        f"最终连续长图只锁定成品宽度 {requested_width}px；"
                        f"{requested_height}px 只是构图节奏参考，实际高度按 API 返回图比例等比自适应，超出时完整保留。"
                        "禁止裁切、补边或生成边缘延展，尺寸信息不得出现在画面中。"
                    )
                else:
                    sections.append(
                        f"最终连续长图以 {size_text}px 为构图参考，后端只锁定宽度并等比保留完整高度，尺寸信息不得出现在画面中。"
                    )
            else:
                sections.append(f"最终输出尺寸必须严格等于 {size_text}px。")
    elif feature.get("key") == "outpaint":
        sections.append(
            "最终输出必须采用扩展后的目标画幅，并由模型一次生成完整连续画面；禁止把原图作为矩形图层覆盖或拼接回结果。"
        )
    elif feature.get("key") == JIMENG_HD_FEATURE_KEY:
        sections.append(
            "使用即梦智能超清专用接口，只增强已有细节，不改变原图内容、构图、比例或颜色关系。"
        )
    elif feature.get("output_mode") == "image":
        sections.append(
            f"最终输出必须保持原始比例不变，并且宽度和高度都不小于 {get_feature_min_output_edge(feature)}px。"
        )
    positive_prompt = str(feature.get("positive_prompt", "")).strip()
    negative_prompt = str(feature.get("negative_prompt", "")).strip()
    if positive_prompt:
        sections.append(f"正面提示词：{positive_prompt}")
    if negative_prompt:
        sections.append(f"负面提示词：{negative_prompt}")
    if aspect_ratio != "自动" and feature.get("key") not in {
        JIMENG_HD_FEATURE_KEY,
        BACKGROUND_TEXTURE_FEATURE_KEY,
    }:
        sections.append(f"目标画幅比例：{aspect_ratio}")
    if custom_prompt.strip():
        sections.append(f"补充要求：{custom_prompt.strip()}")
    if extra_notes.strip():
        sections.append(f"附加说明：{extra_notes.strip()}")
    sections.append("请输出适合商业修图/电商展示的高质量结果。")
    sections.append(GLOBAL_NO_DISTORTION_RULES)
    return "\n\n".join(part for part in sections if part)
