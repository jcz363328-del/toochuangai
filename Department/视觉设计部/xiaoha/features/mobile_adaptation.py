"""One mobile reflow operation for workbench results, history images and canvas nodes."""
from __future__ import annotations

import hashlib
import io

from PIL import Image, ImageOps

FEATURE = {
    "key": "mobile_adaptation", "name": "生成手机版", "hidden": True,
    "mode": "openrouter", "output_mode": "image", "min_images": 1,
    "max_input_images": 1, "max_output_images": 1, "default_prompt": "",
}
COUNTS = range(1, 8)


def validate_count(count):
    if type(count) is not int or count not in COUNTS:
        raise ValueError("手机版尺寸请选择 1–7 屏。")
    return count


def build_context(api, feature, source, count, account):
    validate_count(count)
    if not source:
        raise ValueError("请选择要适配的原图。")
    return {
        "feature": dict(feature), "model": api.NANO_BANANA_MODEL,
        "prompt": f"保留原图元素，重排为 {count} 屏手机版（600×{450 * count}）。",
        "main_image_a_plus_adapt_mobile": True, "main_image_a_plus_desktop_source": source,
        "mobile_screen_count": count, "target_size": (600, 450 * count),
        "output_mode": "image", "max_output_images": 1, "uploaded_files": [],
        "account_name": account,
    }


def place_transparent_subject(data, size, elements):
    """Reposition an isolated cutout without redrawing it or flattening its alpha."""
    foreground = [item for item in elements if item.get("retention_priority") != "flexible_background"]
    if len(foreground) != 1 or foreground[0].get("count", 1) != 1:
        return None
    with Image.open(io.BytesIO(data)) as original:
        if "A" not in original.getbands() and "transparency" not in original.info:
            return None
        rgba = ImageOps.exif_transpose(original).convert("RGBA")
    alpha = rgba.getchannel("A")
    bounds = alpha.getbbox()
    if not bounds or alpha.getextrema()[0] != 0:
        return None
    width, height = size
    subject = ImageOps.contain(rgba.crop(bounds), (width - 48, height - 48), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", size)
    canvas.paste(subject, ((width - subject.width) // 2, (height - subject.height) // 2))
    output = io.BytesIO()
    canvas.save(output, "PNG")
    return output.getvalue()


def composition_rules(count, ratio):
    """Reserve only background in the native canvas area outside the final crop."""
    width, height = map(int, ratio.split(":"))
    scale = (width / height) / (600 / (450 * count))
    edge = "左右" if scale > 1 else "上下"
    inset = 50 * (1 - min(scale, 1 / scale))
    bleed = (
        f"本次生成画布为 {ratio}，{edge}两边各约 {inset:.1f}% 仅延展原有背景，"
        "这些区域将被等比裁去。全部有效元素必须完整落在中央成品区域并留出内边距。"
        if inset > 0.01 else ""
    )
    rhythm = (
        "单屏为横向 4:3 构图，用原图的主次关系安排并列或上下组合，兼顾字号和主体尺度。"
        if count == 1 else
        f"按语义从上至下连贯重排为 {count} 屏，按成品有效高度等分，每 450 像素为一屏。分屏处只过渡背景，"
        "不能切断标题、标志、人脸、商品或一组图文，画面不出现分割线、屏号或边框。"
    )
    return (
        f"成品是同一张图的手机版，尺寸 600×{450 * count}px。{rhythm}{bleed}"
        "原图是唯一内容来源。逐个保留主体、配件、人物身份、角度、数量、品牌、色彩、文字原文、"
        "数字单位、装饰和图文对应关系。只允许整组移动、等比调整大小、换行和调整间距，"
        "保持重点与阅读顺序。无文字的原图不添加文字，简单照片不改成广告，不复制主体来填充空间。"
        "保持原有背景风格，禁止新增卖点、贴纸或光效。不要拉伸、压扁、拼贴或直接裁切原图。"
        "尺寸和布局说明不得印入画面。"
    )


def render(api, images, key_prefix, feature_key=""):
    """Give a result group its own job slot and always adapt the full resolution source."""
    if not images:
        return
    st = api.st
    state = st.session_state
    account = state.get("auth_username") or "admin"
    origin = feature_key or state.get("selected_feature_key")
    feature = api.get_feature_by_key(origin) or FEATURE
    scope = hashlib.sha256(f"{account}:{origin}:{key_prefix}".encode())
    for source in images:
        if not callable(source):
            scope.update(b"\0")
            scope.update(str(source).encode())
    slot = "mobile_" + scope.hexdigest()[:20]
    jobs = state.get("background_jobs", {})
    job = jobs.get(slot) or {}
    busy = job.get("status") in {"running", "queued"}
    with st.popover("生成手机版", icon=":material/smartphone:", use_container_width=True):
        index = st.selectbox("选择原图", range(len(images)), format_func=lambda i: f"第 {i+1} 张",
                             key=slot+"_image") if len(images) > 1 else 0
        count = st.selectbox("手机版尺寸", COUNTS, format_func=lambda n: f"{n} 屏 · 600 × {450*n} px",
                             key=slot+"_count")
        st.caption("保留原图元素，按所选尺寸重新排版。多屏可下载整图或分屏 ZIP。")
        if st.button("生成手机版", key=slot+"_submit", type="primary", disabled=busy, use_container_width=True):
            try:
                source = images[index]
                if callable(source):
                    source = api.image_bytes_to_data_url(source(), "image/png")
                context = build_context(api, feature, str(source), count, account)
                job = api.submit_feature_job(dict(FEATURE, key=slot), context)
                job.update(mobile_history_key=feature["key"], mobile_index=index)
                busy = True
                st.caption("已提交手机版任务，可收起面板查看进度。")
            except Exception as exc:
                st.error(api.format_user_facing_error_message(exc))
    if not job:
        return

    def show_result():
        current = state.background_jobs.get(slot) or {}
        if current.get("status") == "error":
            st.error(api.format_user_facing_error_message(current.get("error")))
            return
        result = state.feature_results.get(slot) or {}
        if not result.get("images"):
            return
        screens = result["mobile_screen_count"]
        name = f"mobile-600x{450*screens}"
        label = f"第 {current.get('mobile_index', 0)+1} 张 · " if len(images) > 1 else ""
        with st.expander(f"{label}手机版 · 600 × {450*screens}", expanded=True):
            image = result["images"][0]
            data, _ = api.load_image_bytes_from_url(image)
            with st.container(horizontal=True):
                st.download_button("下载手机版", data, name+".png", "image/png", key=slot+"_png", on_click="ignore")
                if screens > 1:
                    st.download_button(f"下载 {screens} 张分屏图", lambda: api.build_main_image_a_plus_crop_archive(
                        data, "mobile", name)["data"], name+".zip", "application/zip", key=slot+"_zip", on_click="ignore")
            st.image(data, width=min(600, round(800 / screens)))
            if result.get("storage_error"):
                st.warning("手机版未能保存到历史记录，请先下载。")

    if busy:
        @st.fragment(run_every=2)
        def progress():
            api.sync_background_jobs()
            current = state.background_jobs.get(slot) or {}
            if current.get("status") in {"queued", "running"}:
                st.progress(int(current.get("progress") or 0), text=current.get("stage") or "正在适配手机版")
            elif key_prefix.startswith("history_"):
                # Keep the history dialog open so the result can be downloaded in place.
                show_result()
            else:
                st.rerun()
        progress()
    else:
        show_result()
