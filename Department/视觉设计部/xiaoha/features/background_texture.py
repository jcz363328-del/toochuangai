from __future__ import annotations

BACKGROUND_TEXTURE_FEATURE_KEY = "background_texture"
BACKGROUND_TEXTURE_UPLOAD_KEY = f"uploader_{BACKGROUND_TEXTURE_FEATURE_KEY}"

BACKGROUND_TEXTURE_STYLES = """
<style>
.st-key-apply_first_background_texture button {
    background:#231f49!important;
    border:1px solid #51498a!important;
    color:#edeaff!important;
    min-height:34px;
    padding:4px 10px;
}
.st-key-apply_first_background_texture button p {font-size:0.78rem!important;}
.st-key-apply_first_background_texture button:hover:not(:disabled) {background:#393170!important;}
.st-key-apply_first_background_texture button:disabled {opacity:0.55;}
body div[class*="st-key-uploader_background_texture__replace__"] [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] {
    height:clamp(164px, 25vh, 260px)!important;
    min-height:0!important;
}
[data-testid="stVerticalBlock"]:has(> [class*="st-key-uploader_background_texture__replace__"]) {
    gap:0!important;
}
[class*="st-key-background_texture_presets_"] :is([data-baseweb="tag"], span[aria-label]:has(> button)) {
    background:#403780!important;
    color:#edeaff!important;
}
[class*="st-key-background_texture_prompt_"] :is([data-testid="stTextAreaRootElement"],[data-baseweb="textarea"]) {
    background:#091325!important;
    border:1px solid #303958!important;
    border-radius:10px!important;
}
[class*="st-key-background_texture_prompt_"] [data-testid="stTextAreaRootElement"]:focus-within {
    border-color:#9184ff!important;
}
body:has(.workbench-page-marker) [class*="st-key-background_texture_prompt_"] textarea {
    min-height:72px!important;
    border:0!important;
}
@media (max-width:560px) {
    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [class*="st-key-background_texture_presets_"]) {
        flex-direction:column!important;
    }
    [data-testid="stColumn"]:has(> [data-testid="stVerticalBlock"] > [class*="st-key-background_texture_presets_"]) {
        flex:auto!important;
        width:100%!important;
    }
}
</style>
"""

BACKGROUND_TEXTURE_PRESETS: dict[str, str] = {
    "高级哑光": "细腻、均匀的高级哑光表面，低反射、无塑料感，保留自然明暗层次",
    "柔雾磨砂": "柔和雾面磨砂质感，细颗粒漫反射，干净通透但不产生明显镜面高光",
    "微水泥": "现代微水泥质感，细微矿物颗粒与克制的不规则纹理，真实而不过度粗糙",
    "天然洞石": "天然洞石或浅色石材质感，带细微孔隙和自然层理，纹理尺度真实",
    "丝绒绒面": "细密丝绒绒面质感，柔和吸光并带轻微方向性光泽，触感高级",
    "亚麻织物": "自然亚麻织物质感，保留细密经纬纤维，纹理均匀且不过度抢眼",
    "拉丝金属": "精细拉丝金属表面，方向一致的细丝纹和受控金属反射，无廉价镀铬感",
    "磨砂玻璃": "真实磨砂玻璃质感，柔和透光、轻微散射，边缘与空间深度自然",
    "清漆镜面": "平整清漆镜面质感，反射清晰但受控，高光与环境透视符合原场景光线",
    "自然木纹": "真实细腻的自然木纹，纹理走向符合表面结构，颜色与原场景协调",
}


def apply_first_texture(state, upload_ids: tuple[str, ...]) -> None:
    """Copy the first image's values once, leaving every editor independent."""
    first, *others = upload_ids
    presets = state[f"background_texture_presets_{first}"]
    description = state[f"background_texture_prompt_{first}"]
    for upload_id in others:
        state[f"background_texture_presets_{upload_id}"] = list(presets)
        state[f"background_texture_prompt_{upload_id}"] = description


def build_background_texture_instruction(
    selected_presets: list[str] | tuple[str, ...] | None,
    custom_description: str = "",
) -> str:
    normalized_presets = [
        str(name).strip()
        for name in list(selected_presets or [])
        if str(name).strip() in BACKGROUND_TEXTURE_PRESETS
    ]
    parts: list[str] = []
    if normalized_presets:
        preset_details = "；".join(
            f"{name}：{BACKGROUND_TEXTURE_PRESETS[name]}" for name in normalized_presets
        )
        parts.append(f"选择的背景质感为：{preset_details}。")
    normalized_description = str(custom_description or "").strip()
    if normalized_description:
        parts.append(f"用户对背景质感的直接描述：{normalized_description}。")
    parts.append(
        "如果同时选择了预设并填写描述，请把二者自然融合；用户描述优先用于决定颜色、纹理强弱、反光程度和局部表现。"
    )
    parts.append(
        "质感只能作用于原图的场景背景表面，人物、商品、包装、文字、Logo、前景主体、轮廓边缘和主体投影不得被材质化或改写。"
    )
    return "".join(parts)
