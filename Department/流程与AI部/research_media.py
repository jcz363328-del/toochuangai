"""Original image bytes and a safe, structured view of Feishu research documents.

Images are never OCRed or sent to the analysis model. Only explicit document media
tokens are fetched; source-provided URLs are not used as download destinations.
"""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import re
from urllib.parse import parse_qs, urlsplit

from PIL import Image, UnidentifiedImageError

MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_DOCUMENT_BYTES = 300 * 1024 * 1024
MAX_DOCUMENT_IMAGES = 1000
MIMES = {"PNG": "image/png", "JPEG": "image/jpeg", "MPO": "image/jpeg", "GIF": "image/gif",
         "WEBP": "image/webp", "BMP": "image/bmp", "AVIF": "image/avif", "TIFF": "image/tiff", "ICO": "image/x-icon"}
BROWSER_MIMES = set(MIMES.values()) - {"image/tiff"}


def image_info(blob):
    if not isinstance(blob, bytes) or not blob or len(blob) > MAX_IMAGE_BYTES:
        raise ValueError("图片为空或超过 30 MB，未保存")
    # Keep HEIF originals without decoding or converting them. Browsers that do not
    # display this format get an original-file download at the same document position.
    if len(blob) >= 24 and blob[4:8] == b"ftyp" and blob[8:12] in {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"}:
        return {"id": hashlib.sha256(blob).hexdigest(), "mime": "image/heif", "width": 0,
                "height": 0, "size": len(blob), "displayable": False}
    try:
        with Image.open(BytesIO(blob)) as picture:
            mime = MIMES.get(picture.format)
            width, height = picture.size
            picture.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("下载内容不是可展示的原图，或图片已损坏") from exc
    if not mime:
        raise ValueError("此图片格式暂不支持本地展示，原图未转换")
    return {"id": hashlib.sha256(blob).hexdigest(), "mime": mime, "width": width,
            "height": height, "size": len(blob), "displayable": mime in BROWSER_MIMES}


def safe_link(value):
    try:
        parsed = urlsplit(str(value or ""))
        if (parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username
                and not parsed.password and not re.search(r"password|access_token|api_key", parsed.query, re.I)):
            return str(value)
    except ValueError:
        pass
    return ""


def bounded(value, default=0, maximum=5000):
    try:
        return max(0, min(maximum, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


class Presentation:
    def __init__(self, reader):
        from .research_knowledge import redact
        self.reader, self.redact = reader, redact
        self.images, self.cache, self.failures = {}, {}, []
        self.total_bytes = 0

    def runs(self, elements):
        result = []
        for element in elements or []:
            text = element.get("text_run") or {}
            if not text:
                if "equation" in element:
                    text = {"content": element["equation"].get("content", "")}
                elif "mention_doc" in element:
                    text = {"content": element["mention_doc"].get("title", "文档链接")}
                else:
                    continue
            style = text.get("text_element_style") or {}
            classes = [name for key, name in (("bold", "bold"), ("italic", "italic"),
                       ("underline", "underline"), ("strikethrough", "strike"), ("inline_code", "inline-code")) if style.get(key)]
            for key, prefix in (("text_color", "color"), ("background_color", "background")):
                if type(style.get(key)) is int and 1 <= style[key] <= 7:
                    classes.append(f"{prefix}-{style[key]}")
            result.append({"text": self.redact(text.get("content", "")), "classes": " ".join(classes),
                           "href": safe_link((style.get("link") or {}).get("url"))})
        return result

    def image(self, token, *, name="原图", extra=None, width=0, align=1, caption=None, download=None):
        name = self.redact(name)[:250]
        cache_key = (str(token), json.dumps(extra, sort_keys=True))
        try:
            if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{5,200}", token):
                raise ValueError("图片标识无效")
            if cache_key not in self.cache:
                if len(self.images) >= MAX_DOCUMENT_IMAGES or self.total_bytes >= MAX_DOCUMENT_BYTES:
                    raise ValueError("本次资料图片超过保存上限，请拆分后同步")
                blob = download.result() if download is not None else self.reader.download_image(token, extra=extra)
                info = image_info(blob)
                if self.total_bytes + len(blob) > MAX_DOCUMENT_BYTES:
                    raise ValueError("本次资料图片合计超过 300 MB，请拆分后同步")
                if info["id"] not in self.images:
                    self.images[info["id"]] = {**info, "data": blob}
                    self.total_bytes += len(blob)
                self.cache[cache_key] = info
            info = self.cache[cache_key]
            display_width = bounded(width) or info["width"]
            return {"kind": "image", "image_id": info["id"], "name": name,
                    "width": display_width, "height": max(1, round(display_width * info["height"] / max(1, info["width"]))),
                    "displayable": info["displayable"],
                    "align": {2: "center", 3: "right"}.get(align, "left"),
                    "caption": self.runs(caption)}
        except ValueError as exc:
            message = str(exc)
            self.failures.append(message)
            return {"kind": "missing-image", "name": name, "message": message}

    def finish(self, nodes, kind):
        def number_lists(siblings):
            number = 0
            for node in siblings:
                number = number + 1 if node.get("kind") == "ordered" else 0
                if number:
                    node["number"] = number
                number_lists(node.get("children") or [])
        number_lists(nodes)
        return {"presentation": {"version": 1, "kind": kind, "nodes": nodes,
                                 "image_count": len(self.images), "missing_images": len(self.failures)},
                "_images": list(self.images.values())}

    def docx(self, blocks):
        by_id = {block["block_id"]: block for block in blocks}
        visited = set()
        text_kinds = {2: "p", **{i: f"h{min(i - 2, 6)}" for i in range(3, 12)},
                      12: "bullet", 13: "ordered", 14: "code", 15: "quote", 17: "todo"}
        text_keys = {2: "text", **{i: f"heading{i-2}" for i in range(3, 12)},
                     12: "bullet", 13: "ordered", 14: "code", 15: "quote", 17: "todo"}

        def visit(key, depth=0):
            if key not in by_id or key in visited or depth > 50:
                return []
            visited.add(key)
            block = by_id[key]
            kind = block.get("block_type")
            child_ids = block.get("children", [])
            if kind == 31:
                child_ids = block.get("table", {}).get("cells") or child_ids
            children = [node for child in child_ids for node in visit(child, depth + 1)]
            if kind in text_kinds or kind == 1:
                data = block.get(text_keys.get(kind, "page")) or {}
                node = {"kind": text_kinds.get(kind, "p"), "runs": self.runs(data.get("elements")),
                        "align": {2: "center", 3: "right"}.get((data.get("style") or {}).get("align"), "left"),
                        "children": children, "checked": bool((data.get("style") or {}).get("done"))}
                return children if kind == 1 else [node]
            if kind == 27:
                picture = block.get("image") or {}
                caption = picture.get("caption") or {}
                return [self.image(picture.get("token"), width=picture.get("width"),
                                   align=picture.get("align"), caption=caption.get("elements") or
                                   ([{"text_run": {"content": caption["content"]}}] if caption.get("content") else []))] + children
            if kind == 31:
                props = block.get("table", {}).get("property") or {}
                cols = max(1, bounded(props.get("column_size"), 1, 300))
                spans, rows, covered = props.get("merge_info") or [], [], set()
                for offset in range(0, len(children), cols):
                    cells = []
                    for index in range(offset, min(offset + cols, len(children))):
                        if index in covered:
                            continue
                        cell = children[index]
                        span = spans[index] if index < len(spans) else {}
                        row_span = max(1, bounded(span.get("row_span"), 1, 1000))
                        col_span = min(cols - index % cols, max(1, bounded(span.get("col_span"), 1, cols)))
                        for row in range(row_span):
                            for col in range(col_span):
                                if row or col:
                                    covered.add(index + row * cols + col)
                        cells.append({**cell, "rowspan": row_span, "colspan": col_span,
                                      "header": bool((props.get("header_row") and offset == 0) or (props.get("header_column") and index % cols == 0))})
                    rows.append({"kind": "row", "children": cells})
                return [{"kind": "table", "widths": [bounded(w) for w in props.get("column_width", [])], "children": rows}]
            if kind == 32:
                return [{"kind": "cell", "children": children}]
            if kind in {24, 25}:
                return [{"kind": "grid" if kind == 24 else "column", "children": children,
                         "ratio": bounded(block.get("grid_column", {}).get("width_ratio"), 50, 100) or 50}]
            if kind == 22:
                return [{"kind": "divider"}]
            if kind in {19, 34}:
                return [{"kind": "callout", "children": children}]
            if children:
                return children
            return [{"kind": "unsupported", "message": "此嵌入内容暂不能在本地还原，可打开来源页面查看。"}]

        roots = [b["block_id"] for b in blocks if b.get("block_type") == 1 or b.get("parent_id") not in by_id]
        nodes = [node for root in roots for node in visit(root)]
        return self.finish(nodes, "docx")

    def attachment(self, item, table_id, field_id, record_id, *, pending=None):
        mime = str(item.get("type") or "").lower()
        name = str(item.get("name") or "原图")
        if not mime.startswith("image/") and not re.search(r"\.(png|jpe?g|gif|webp|bmp|avif)$", name, re.I):
            return {"kind": "unsupported", "message": "非图片附件未保存"}
        token = item.get("file_token", "")
        extra = {"bitablePerm": {"tableId": table_id, "attachments": {field_id: {record_id: [token]}}}}
        # Feishu may supply a revision-based permission context for advanced table permissions.
        for key in ("url", "tmp_url"):
            try:
                parsed = urlsplit(item.get(key) or "")
                raw = parse_qs(parsed.query).get("extra", [""])[0]
                if parsed.hostname == "open.feishu.cn" and raw and len(raw) < 16000:
                    supplied = json.loads(raw)
                    if isinstance(supplied, dict) and supplied.get("bitablePerm", {}).get("tableId") == table_id:
                        extra = supplied
                        break
            except (ValueError, TypeError, AttributeError):
                pass
        if pending is None or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{5,200}", token):
            return self.image(token, name=name, extra=extra, width=240)
        node = {}
        pending.append((node, token, name, extra))
        return node

    def _table_images(self, pending):
        if not pending:
            return
        # Only downloads run in parallel. Preserve row order, checks, per-document
        # limits and deduplication on the original thread, with at most four blobs in flight.
        progress = getattr(self.reader, "image_progress", None)
        if progress:
            progress(0, len(pending))
        batch_size = 4
        with ThreadPoolExecutor(max_workers=batch_size, thread_name_prefix="research-image") as pool:
            for start in range(0, len(pending), batch_size):
                batch = pending[start:start + batch_size]
                downloads = {}
                for _, token, _, extra in batch:
                    key = (token, json.dumps(extra, sort_keys=True))
                    if (key not in self.cache and key not in downloads
                            and len(self.images) + len(downloads) < MAX_DOCUMENT_IMAGES
                            and self.total_bytes < MAX_DOCUMENT_BYTES):
                        downloads[key] = pool.submit(self.reader.download_image, token, extra=extra)
                for node, token, name, extra in batch:
                    future = downloads.get((token, json.dumps(extra, sort_keys=True)))
                    node.update(self.image(token, name=name, extra=extra, width=240, download=future))
                if progress:
                    progress(start + len(batch), len(pending))

    def table(self, table, fields, records, field_text):
        header = {"kind": "row", "children": [{"kind": "cell", "header": True, "text": "记录"}] +
                  [{"kind": "cell", "header": True, "text": self.redact(field["field_name"])} for field in fields]}
        rows = [header]
        pending = []
        for index, record in enumerate(records, 1):
            cells = [{"kind": "cell", "text": str(index)}]
            values = record.get("fields") or {}
            for field in fields:
                value = values.get(field["field_name"])
                cell = {"kind": "cell"}
                if field.get("type") == 17:
                    cell["children"] = [self.attachment(item, table["table_id"], field.get("field_id", ""),
                                                       record.get("record_id") or record.get("id", ""), pending=pending)
                                        for item in (value or []) if isinstance(item, dict)]
                elif field.get("type") == 15:
                    link = safe_link(field_text(value))
                    cell["runs"] = [{"text": link, "href": link, "classes": ""}]
                else:
                    cell["text"] = self.redact(field_text(value))
                cells.append(cell)
            rows.append({"kind": "row", "children": cells})
        self._table_images(pending)
        return {"kind": "table", "title": self.redact(table.get("name", "数据表")),
                "widths": [], "children": rows}


def presentation_image_ids(value):
    found = set()
    def visit(nodes):
        for node in nodes or []:
            if node.get("kind") == "image" and re.fullmatch(r"[a-f0-9]{64}", str(node.get("image_id", ""))):
                found.add(node["image_id"])
            visit(node.get("children"))
    visit((value or {}).get("nodes"))
    return found
