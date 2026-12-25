"""Editable layer documents backed by the original, account-scoped task assets."""
from __future__ import annotations

import base64
from functools import lru_cache
import hashlib
import html
import io
import json
import math
from pathlib import Path
from uuid import uuid4
import zipfile

from PIL import Image
from ..waiting_animation import WAITING_ANIMATION_CSS, build_waiting_animation_html


def initial_document(layers):
    ordered = sorted(layers, key=lambda item: int(item["z_index"]))
    with Image.open(ordered[0]["source"]) as image:
        width, height = image.size
    if width * height > 36000000:
        raise ValueError("画布总像素不能超过 3600 万。")
    items = []
    for layer in ordered:
        index = int(layer["z_index"])
        box = [0, 0, width, height] if index == 0 else (layer.get("bounding_box") or {}).get("absolute")
        if box is None:
            normalized = (layer.get("bounding_box") or {}).get("normalized")
            if isinstance(normalized, list) and len(normalized) == 4:
                box = [normalized[i] * (width if i % 2 == 0 else height) / 1000 for i in range(4)]
        if not isinstance(box, list) or len(box) != 4:
            raise ValueError(f"图层 {index} 缺少边界框，无法还原位置。")
        x, y, right, bottom = map(float, box)
        items.append({"id": f"layer-{index}", "x": x, "y": y, "width": right-x, "height": bottom-y,
                      "visible": True, "locked": index == 0})
    return validate_document({"version": 1, "width": width, "height": height, "layers": items}, items, (width, height))


def validate_document(value, expected, size):
    if not isinstance(value, dict) or value.get("version") != 1 or (value.get("width"), value.get("height")) != tuple(size):
        raise ValueError("画布尺寸或版本无效。")
    items = value.get("layers")
    ids = [item["id"] for item in expected]
    if not isinstance(items, list) or len(items) != len(ids) or not all(isinstance(item, dict) for item in items):
        raise ValueError("图层数量不匹配。")
    received = [item.get("id") for item in items]
    if not all(isinstance(item, str) for item in received) or len(set(received)) != len(ids) or set(received) != set(ids):
        raise ValueError("图层标识重复或不属于当前任务。")
    clean = []
    for item in items:
        geometry = {}
        for field in ("x", "y", "width", "height"):
            number = item.get(field)
            if type(number) not in (int, float) or not math.isfinite(number):
                raise ValueError("图层位置和尺寸必须为有限数字。")
            if field in {"width", "height"} and not 1 <= number <= 16000:
                raise ValueError("图层宽高应在 1–16000 像素内。")
            if field in {"x", "y"} and abs(number) > 32000:
                raise ValueError("图层位置超出允许范围。")
            geometry[field] = round(number, 3)
        if geometry["width"] * geometry["height"] > 36000000:
            raise ValueError("单个图层总像素不能超过 3600 万。")
        if type(item.get("visible")) is not bool or type(item.get("locked")) is not bool:
            raise ValueError("图层显示或锁定状态无效。")
        clean.append({"id": item["id"], **geometry, "visible": item["visible"], "locked": item["locked"]})
    return {"version": 1, "width": size[0], "height": size[1], "layers": clean}


def load_document(folder, initial):
    path = Path(folder) / "canvas-layout.json"
    if not path.exists():
        return initial
    return validate_document(json.loads(path.read_text(encoding="utf-8")), initial["layers"], (initial["width"], initial["height"]))


def save_document(folder, document):
    path = Path(folder) / "canvas-layout.json"
    temporary = path.with_name(f".canvas-layout-{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def compose_document(layers, document, *, max_edge=None):
    initial = initial_document(layers)
    document = validate_document(document, initial["layers"], (initial["width"], initial["height"]))
    sources = {f"layer-{layer['z_index']}": layer["source"] for layer in layers}
    scale = min(1, max_edge / max(document["width"], document["height"])) if max_edge else 1
    canvas = Image.new("RGBA", (max(1, round(document["width"] * scale)), max(1, round(document["height"] * scale))))
    for item in document["layers"]:
        if not item["visible"]:
            continue
        x, y = round(item["x"] * scale), round(item["y"] * scale)
        width, height = max(1, round(item["width"] * scale)), max(1, round(item["height"] * scale))
        if x >= canvas.width or y >= canvas.height or x + width <= 0 or y + height <= 0:
            continue
        with Image.open(sources[item["id"]]) as image:
            positioned = image.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
        canvas.alpha_composite(positioned, (x, y))
    return canvas


def png_bytes(layers, document):
    output = io.BytesIO()
    compose_document(layers, document).save(output, "PNG")
    return output.getvalue()


def element_png(layers, document, element_id):
    item = next((entry for entry in document["layers"] if entry["id"] == element_id), None)
    if item is None:
        raise ValueError("请选择当前画布的图层。")
    asset = next(layer for layer in layers if f"layer-{layer['z_index']}" == element_id)
    size = tuple(max(1, round(item[key])) for key in ("width", "height"))
    output = io.BytesIO()
    with Image.open(asset["source"]) as source:
        source.convert("RGBA").resize(size, Image.Resampling.LANCZOS).save(output, "PNG")
    return {"name": asset.get("name") or element_id,
            "url": "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")}


def export_archive(layers, document):
    output = io.BytesIO()
    assets = []
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for layer in layers:
            path = Path(layer["source"])
            name = f"layers/{int(layer['z_index']):02d}{path.suffix.lower()}"
            archive.write(path, name)
            assets.append({"id": f"layer-{layer['z_index']}", "file": name,
                           "name": layer.get("name") or ("底图" if layer["z_index"] == 0 else f"图层 {layer['z_index']}"),
                           "bounding_box": layer.get("bounding_box"), "text_recognition": layer.get("text_recognition")})
        archive.writestr("canvas-layout.json", json.dumps(document | {"assets": assets}, ensure_ascii=False, indent=2))
        archive.writestr("edited.png", png_bytes(layers, document))
    return output.getvalue()


@lru_cache(maxsize=128)
def preview_url(source, modified_ns, byte_size, max_edge):
    # Cache only display-sized copies. Exports always use the original files.
    with Image.open(source) as image:
        preview = image.convert("RGBA")
        preview.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        preview.save(output, "PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def render_layer_canvas(api, result, key, *, header_container=None):
    import streamlit.components.v1 as components

    st = api.st
    folder = Path(result["seedream_artifact_dir"])
    layers = result["layers"]
    initial = initial_document(layers)
    try:
        document = load_document(folder, initial)
    except (ValueError, OSError) as exc:
        st.warning(f"保存的画布暂时无法读取，当前显示原始排列：{exc}")
        document = initial
    signature = hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:24]
    saved_key = "layer_canvas_saved_" + signature
    export_host = header_container if header_container is not None else st
    with export_host.container(key=key+"_export_bar", horizontal=True, vertical_alignment="center", gap="small"):
        with st.container(width="stretch", gap="small"):
            label = html.escape(f"{len(layers)} 个图层 · " + str(result.get("project_name") or "编辑自动保存"))
            st.markdown('<div class="layer-project-heading"><strong>图层画布</strong><span>' + label + '</span></div>', unsafe_allow_html=True)
        st.download_button("导出 PNG", data=lambda: png_bytes(layers, load_document(folder, initial)),
                           file_name="layer-canvas.png", mime="image/png", key=key+"_canvas_png_"+signature,
                           on_click="ignore", type="primary")
        st.download_button("导出图层 ZIP", data=lambda: export_archive(layers, load_document(folder, initial)),
                           file_name="layer-canvas.zip", mime="application/zip", key=key+"_canvas_zip_"+signature,
                           on_click="ignore")
    api.render_mobile_adaptation([lambda: png_bytes(layers, load_document(folder, initial))],
                                 "composite_"+signature, feature_key=key)
    editor = components.declare_component("seedream_layer_canvas", path=str(Path(__file__).with_name("seedream_layer_editor")))
    assets = []
    preview_edge = min(1200, int(math.sqrt(16000000 / len(layers))))
    for layer in layers:
        path = Path(layer["source"])
        stat = path.stat()
        assets.append({"id": f"layer-{layer['z_index']}",
                       "name": layer.get("name") or ("底图" if layer["z_index"] == 0 else f"图层 {layer['z_index']}"),
                       "image": preview_url(str(path), stat.st_mtime_ns, stat.st_size, preview_edge)})
    value = editor(signature=signature, document=document, original=initial, assets=assets,
                   download=st.session_state.pop(saved_key+"_download", None),
                   waiting_css=WAITING_ANIMATION_CSS, waiting_html=build_waiting_animation_html(),
                   saved_token=st.session_state.get(saved_key), key=key+"_canvas_"+signature, default=None)
    if isinstance(value, dict) and value.get("signature") == signature and value.get("token") != st.session_state.get(saved_key):
        try:
            token = value.get("token")
            if not isinstance(token, str) or not 1 <= len(token) <= 80:
                raise ValueError("保存标识无效。")
            document = validate_document(value.get("document"), initial["layers"], (initial["width"], initial["height"]))
            if "exportId" in value:
                st.session_state[saved_key+"_download"] = element_png(layers, document, value["exportId"])
            save_document(folder, document)
            st.session_state[saved_key] = token
            st.rerun()
        except (ValueError, OSError) as exc:
            st.error(f"画布未保存：{exc}")
