"""User research workspace and authenticated knowledge management endpoints."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from datetime import datetime, timedelta, timezone
import hmac
import json
from io import BytesIO
from pathlib import Path
import threading
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer

from department_permissions import permission_manager, require_permission
from secret_settings import relocate_storage_path
from .research_feishu import FeishuResearchReader, SourceError, sync_catalog
from .research_history import HistoryConflict, ResearchHistory
from .research_knowledge import DEFAULT_CATALOG, KINDS, KnowledgeStore, analyze, passages, safe_url

research_agent_bp = Blueprint("research_agent", __name__)
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="research-sync")
_analysis_slots = threading.BoundedSemaphore(3)


def store():
    return KnowledgeStore(current_app.config.get("RESEARCH_KNOWLEDGE_PATH") or
                          relocate_storage_path("D:/tuchuangai/user-research/knowledge.sqlite3"))


def reader():
    return FeishuResearchReader(permission_manager.get_access_token)


def csrf_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="research-csrf-v1")


def csrf_protected(fn):
    @wraps(fn)
    def decorated(*args, **kwargs):
        try:
            subject = csrf_signer().loads(request.headers.get("X-Research-CSRF", ""), max_age=8 * 3600)
        except (BadSignature, ValueError):
            subject = ""
        user_id = str(session.get("feishu_user_id") or "")
        if not isinstance(subject, str) or not user_id or not hmac.compare_digest(subject.encode(), user_id.encode()):
            return jsonify(message="页面已过期，请刷新后重试"), 403
        return fn(*args, **kwargs)
    return decorated


def can_manage():
    return bool(permission_manager.check_user_permission(session.get("feishu_user_id"), "user_research_manage")[0])


@research_agent_bp.get("/ai/user-research")
@require_permission("user_research")
def page():
    manifest_path = Path(__file__).resolve().parents[2] / "static/user-research/.vite/manifest.json"
    if not manifest_path.is_file():
        abort(503, description="用研页面资源暂不可用，请联系管理员完成前端构建。")
    frontend = json.loads(manifest_path.read_text(encoding="utf-8"))["src/main.tsx"]
    response = Response(render_template("流程与AI部/research_agent.html", can_manage=can_manage(),
                        csrf_token=csrf_signer().dumps(str(session["feishu_user_id"])),
                        catalog_url=DEFAULT_CATALOG, frontend=frontend))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.get("/api/ai/user-research/library")
@require_permission("user_research")
def library():
    knowledge = store()
    return jsonify(sources=knowledge.sources(), job=knowledge.latest_job(), can_manage=can_manage())


@research_agent_bp.get("/ai/user-research/sources/<source_id>")
@require_permission("user_research")
def saved_source(source_id):
    snapshot = store().snapshot(source_id, request.args.get("v") or None)
    if not snapshot:
        abort(404, description="该资料尚未保存正文，或所选存档版本不存在")
    saved_at = datetime.fromisoformat(snapshot["saved_at"]).astimezone(timezone(timedelta(hours=8)))
    response = Response(render_template("流程与AI部/research_source.html", source=snapshot,
                        saved_at=saved_at.strftime("%Y-%m-%d %H:%M（北京时间）"),
                        paragraphs=list(passages(snapshot["content"]))))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.get("/api/ai/user-research/export")
@require_permission("user_research_manage")
def export_archive():
    response = Response(json.dumps(store().export_archive(), ensure_ascii=False, indent=2),
                        content_type="application/json; charset=utf-8")
    response.headers["Content-Disposition"] = 'attachment; filename="research-archive.json"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


def private_json(**data):
    response = jsonify(data)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.route("/api/ai/user-research/conversations", methods=["GET"])
@require_permission("user_research")
def conversations():
    try:
        offset = int(request.args.get("offset", "0"))
        if offset < 0 or offset > 1000000:
            raise ValueError
    except ValueError:
        return jsonify(message="分页参数无效"), 400
    return private_json(**ResearchHistory(store()).list(str(session["feishu_user_id"]), offset=offset,
                                                       query=request.args.get("q", "")[:100]))


@research_agent_bp.get("/api/ai/user-research/conversations/<conversation_id>")
@require_permission("user_research")
def conversation_detail(conversation_id):
    try:
        before = int(request.args.get("before", "0"))
        if before < 0 or before > 9223372036854775807:
            raise ValueError
        return private_json(**ResearchHistory(store()).detail(str(session["feishu_user_id"]), conversation_id,
                                                             before=before))
    except ValueError:
        return jsonify(message="分页参数无效"), 400
    except KeyError:
        return jsonify(message="会话不存在或已删除"), 404


@research_agent_bp.route("/api/ai/user-research/conversations/<conversation_id>", methods=["PATCH", "DELETE"])
@require_permission("user_research")
@csrf_protected
def change_conversation(conversation_id):
    history, owner = ResearchHistory(store()), str(session["feishu_user_id"])
    try:
        if request.method == "DELETE":
            history.delete(owner, conversation_id)
        else:
            data = request.get_json(silent=True)
            title = data.get("title") if isinstance(data, dict) else None
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
                return jsonify(message="会话名称需为 1–80 个字"), 400
            history.rename(owner, conversation_id, title.strip())
        return private_json(ok=True)
    except KeyError:
        return jsonify(message="会话不存在或已删除"), 404


@research_agent_bp.post("/api/ai/user-research/analyze")
@require_permission("user_research")
@csrf_protected
def ask():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(message="问题格式无效"), 400
    question = str(data.get("question") or "").strip()
    kind, source_ids = data.get("kind", ""), data.get("source_ids", [])
    if not 2 <= len(question) <= 3000:
        return jsonify(message="请输入 2–3000 字的需求或问题"), 400
    if not isinstance(kind, str) or (kind and kind not in KINDS):
        return jsonify(message="资料类型无效"), 400
    if not isinstance(source_ids, list) or len(source_ids) > 100 or any(not isinstance(s, str) or len(s) > 64 for s in source_ids):
        return jsonify(message="资料范围无效"), 400
    conversation_id, request_id = data.get("conversation_id"), data.get("request_id")
    for value in (conversation_id, request_id):
        if value is not None and (not isinstance(value, str) or not 1 <= len(value) <= 80):
            return jsonify(message="会话或请求编号无效"), 400
    if not _analysis_slots.acquire(blocking=False):
        return jsonify(message="当前分析任务较多，请稍后重试"), 429
    history, owner, turn = None, str(session["feishu_user_id"]), None
    try:
        knowledge = store()
        history = ResearchHistory(knowledge)
        turn, created = history.begin(owner, question, {"kind": kind, "source_ids": source_ids}, conversation_id, request_id)
        if not created:
            if turn["status"] != "complete":
                return jsonify(message="该请求尚未完成或已中断，请在历史会话中查看。",
                               conversation_id=turn["conversation_id"]), 409
            return private_json(**turn["answer"], conversation_id=turn["conversation_id"], turn_id=turn["id"])
        complete = current_app.extensions.get("research_chat_complete")
        result = analyze(knowledge, question, complete, kind=kind, source_ids=source_ids)
        if not history.finish(owner, turn["id"], answer=result):
            return jsonify(message="该会话已在其他页面删除，本次结果未保存。"), 409
        return private_json(**result, conversation_id=turn["conversation_id"], turn_id=turn["id"])
    except KeyError:
        return jsonify(message="会话不存在或已删除"), 404
    except HistoryConflict as exc:
        return jsonify(message=str(exc)), 409
    except Exception:
        current_app.logger.exception("Research analysis could not be saved")
        if history and turn:
            history.finish(owner, turn["id"], error="分析未完成，请重新提交问题。")
        return jsonify(message="分析未完成，请稍后在历史会话中查看并重试。"), 500
    finally:
        _analysis_slots.release()


@research_agent_bp.post("/api/ai/user-research/sync")
@require_permission("user_research_manage")
@csrf_protected
def sync():
    knowledge = store()
    job_id, created = knowledge.start_job()
    if created:
        _executor.submit(sync_catalog, knowledge, reader(), job_id)
    return jsonify(job_id=job_id, started=created), 202


def file_text(file):
    blob = file.read(12 * 1024 * 1024 + 1)
    if len(blob) > 12 * 1024 * 1024:
        raise ValueError("文件不能超过 12 MB")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix in {".txt", ".md", ".csv"}:
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                return blob.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise ValueError("无法识别文字编码，请保存为 UTF-8 后导入")
    if suffix in {".docx", ".xlsx"}:
        with ZipFile(BytesIO(blob)) as archive:
            if len(archive.infolist()) > 5000 or sum(f.file_size for f in archive.infolist()) > 60 * 1024 * 1024:
                raise ValueError("文件解压后过大，请拆分后导入")
            if suffix == ".docx":
                root = ET.fromstring(archive.read("word/document.xml"))
                namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                return "\n".join("".join(p.itertext()) for p in root.findall(".//w:p", namespace))
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(blob), read_only=True, data_only=True)
        lines = []
        try:
            for sheet in workbook:
                lines.append("工作表：" + sheet.title)
                for index, row in enumerate(sheet.values):
                    if index >= 20000 or len(row) > 300:
                        raise ValueError("表格超过单表 20000 行或 300 列，请拆分后导入")
                    lines.append(" | ".join(str(v) if v is not None else "" for v in row))
            return "\n".join(lines)
        finally:
            workbook.close()
    if suffix == ".pdf":
        import fitz
        with fitz.open(stream=blob, filetype="pdf") as pdf:
            if pdf.page_count > 300:
                raise ValueError("PDF 超过 300 页，请拆分后导入")
            return "\n".join(page.get_text() for page in pdf)
    raise ValueError("支持 TXT、Markdown、CSV、DOCX、XLSX 和文字版 PDF")


@research_agent_bp.post("/api/ai/user-research/import")
@require_permission("user_research_manage")
@csrf_protected
def import_source():
    if request.content_length and request.content_length > 13 * 1024 * 1024:
        return jsonify(message="上传内容过大，文件不能超过 12 MB"), 413
    data = request.form if request.files else request.get_json(silent=True) or {}
    try:
        if not isinstance(data, dict) and not request.files:
            raise ValueError("资料格式无效")
        url = safe_url(data.get("url"))
        title = str(data.get("title") or "").strip()
        kind = data.get("kind", "搜集")
        if not title or len(title) > 250 or not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("请填写资料标题并选择资料类型")
        metadata = {}
        if request.files:
            content = file_text(request.files["file"])
            metadata["note"] = "已导入文件文字；图片和音视频未转写"
        elif data.get("mode") == "feishu":
            content, metadata = reader().read(url)
        else:
            content = str(data.get("content") or "").strip()
        if not content.strip():
            raise ValueError("没有可读取的文字，请补充访谈正文或问卷结果；扫描件需要先转成文字")
        source_id = store().save(title=title, url=url, kind=kind, content=content, metadata=metadata)
        return jsonify(source_id=source_id), 201
    except (ValueError, SourceError) as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Research source import failed")
        return jsonify(message="导入失败，请检查文件格式或飞书阅读权限后重试"), 422


@research_agent_bp.delete("/api/ai/user-research/sources/<source_id>")
@require_permission("user_research_manage")
@csrf_protected
def delete_source(source_id):
    store().delete(source_id)
    return jsonify(success=True)
