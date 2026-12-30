"""User research workspace and authenticated knowledge management endpoints."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from datetime import datetime, timedelta, timezone
import hmac
import json
import logging
from io import BytesIO
from pathlib import Path
import threading
from time import monotonic, time
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from flask import Blueprint, Response, abort, copy_current_request_context, current_app, jsonify, render_template, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer

from department_permissions import permission_manager, require_permission
from secret_settings import relocate_storage_path
from . import research_controls as controls, research_deep, research_departments, research_quick, research_spark
from .research_feishu import FeishuResearchReader, SourceError
from . import research_studies as studies
from .research_workbench import Problem, actor
from .research_history import HistoryConflict, ResearchHistory
from .research_access import ResearchAccess, ScopedResearchStore, directory_people
from .research_knowledge import DEFAULT_CATALOG, KINDS, KnowledgeStore, SourceConflict, analyze, passages, safe_url
from .research_media import BROWSER_MIMES
from .research_workbench_api import register as register_workbench

research_agent_bp = Blueprint("research_agent", __name__)
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="research-sync")
_analysis_slots = threading.BoundedSemaphore(3)
_quick_slots = threading.BoundedSemaphore(4)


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


register_workbench(research_agent_bp, csrf_protected)


def can_manage():
    return bool(permission_manager.check_user_permission(session.get("feishu_user_id"), "user_research_manage")[0])


def scoped_store(knowledge=None, *, user_id=None):
    knowledge = knowledge or store()
    policy = ResearchAccess(knowledge)
    from .research_workbench import research_identity

    rules = policy.controls()
    viewer, identity = research_identity(user_id, rules=rules)
    principal = policy.principal(identity, local=viewer.admin, rules=rules)
    principal["primary_department"] = viewer.primary_department
    principal["can_submit"] = bool(viewer.submit_departments)
    principal["can_import_sources"] = viewer.can_import_sources
    principal["can_manage_studies"] = viewer.can_manage_studies
    if principal["can_submit"] and not viewer.can_view:
        principal["label"] = "仅可提报需求"
    return ScopedResearchStore(knowledge, principal, policy)


def can_admin_access():
    if not can_manage():
        return False
    return actor().can_manage_library


def access_admin_required(fn):
    @wraps(fn)
    def decorated(*args, **kwargs):
        if not can_admin_access():
            return jsonify(message="当前账号无权管理用研资料和权限。"), 403
        return fn(*args, **kwargs)
    return decorated


@research_agent_bp.get("/ai/user-research")
@require_permission("user_research")
def page():
    scoped = scoped_store()
    # Warm the permission-scoped projection while the app loads. Standalone
    # libraries and tests must never open a company database connection.
    if not current_app.config.get("RESEARCH_KNOWLEDGE_PATH") and "research_workbench_db" not in current_app.extensions:
        from .research_insights import warm_profiles
        try:
            research_quick.submit(monotonic() + 1, copy_current_request_context(warm_profiles))
        except TimeoutError:
            pass  # The question will still check the revision and load on demand.
    manifest_path = Path(__file__).resolve().parents[2] / "static/user-research/.vite/manifest.json"
    if not manifest_path.is_file():
        abort(503, description="用研页面资源暂不可用，请联系管理员完成前端构建。")
    frontend = json.loads(manifest_path.read_text(encoding="utf-8"))["src/main.tsx"]
    manage = can_admin_access()
    response = Response(render_template("流程与AI部/research_agent.html", can_manage=manage,
                        csrf_token=csrf_signer().dumps(str(session["feishu_user_id"])),
                        frontend=frontend,
                        access=scoped.principal, can_admin_access=manage,
                        spark_configured=research_spark.configured()))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.get("/api/ai/user-research/library")
@require_permission("user_research")
def library():
    knowledge = store()
    scoped = scoped_store(knowledge)
    admin = can_admin_access()
    # Read progress first so the final poll always includes the last saved source.
    job = knowledge.latest_job() if admin else None
    sources = scoped.sources()
    with knowledge.connect() as db:
        settings = {row["id"]: row for row in db.execute("SELECT id,error,binding FROM research_studies")}
    for source in sources:
        state = settings.get(source["id"])
        if state and state["error"]:
            source["sync_error"] = state["error"] if admin else "同步异常"
            if source["submissions"]:
                source["submissions"]["stale"] = True
        if source["url"].split("?")[0] == DEFAULT_CATALOG:
            source["url"] = (state["binding"] or "") if state else ""
    if request.args.get("compact") == "1":
        for source in sources:
            source.pop("metadata", None)
    return private_json(sources=sources, job=job, can_manage=admin, can_admin_access=admin, access=scoped.principal)


@research_agent_bp.get("/ai/user-research/sources/<source_id>")
@require_permission("user_research")
def saved_source(source_id):
    scoped = scoped_store()
    snapshot = scoped.snapshot(source_id, request.args.get("v") or None)
    if not snapshot:
        abort(404, description="该资料尚未保存正文，或所选存档版本不存在")
    saved_at = datetime.fromisoformat(snapshot["saved_at"]).astimezone(timezone(timedelta(hours=8)))
    latest = scoped.snapshot(source_id) if request.args.get("v") else snapshot
    show_brief = request.args.get("summary") == "1"
    with scoped.knowledge.connect() as db:
        summary = db.execute("""SELECT state,model,completed_at,CASE WHEN ? THEN payload END AS payload
            FROM research_summaries WHERE source_id=? AND digest=? AND state='ready'""",
            (show_brief, source_id, snapshot["digest"])).fetchone()
    if show_brief and not summary:
        abort(404, description="该版本还没有已完成的摘要")
    if show_brief:
        body = json.loads(summary["payload"])
        generated = datetime.fromisoformat(summary["completed_at"]).astimezone(timezone(timedelta(hours=8)))
        response = Response(render_template("流程与AI部/research_summary.html", source=snapshot, brief=body,
                            model=summary["model"], generated=generated.strftime("%Y-%m-%d %H:%M"),
                            saved_at=saved_at.strftime("%Y-%m-%d %H:%M"),
                            latest_url=latest["local_url"] if latest and latest["digest"] != snapshot["digest"] else ""))
        response.headers["Cache-Control"] = "private, no-store"
        return response
    response = Response(render_template("流程与AI部/research_source.html", source=snapshot,
                        has_summary=bool(summary),
                        latest_url=latest["local_url"] if latest and latest["digest"] != snapshot["digest"] else "",
                        saved_at=saved_at.strftime("%Y-%m-%d %H:%M（北京时间）"),
                        paragraphs=list(passages(snapshot["content"]))))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.get("/ai/user-research/sources/<source_id>/images/<digest>/<image_id>")
@require_permission("user_research")
def saved_image(source_id, digest, image_id):
    knowledge = store()
    if not scoped_store(knowledge).can_read(source_id):
        abort(404)
    original = knowledge.image(source_id, digest, image_id)
    if not original:
        abort(404)
    response = Response(original["data"], mimetype=original["mime"])
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    extension = {"image/jpeg": "jpg"}.get(original["mime"], original["mime"].split("/")[-1])
    disposition = "attachment" if request.args.get("download") == "1" or original["mime"] not in BROWSER_MIMES else "inline"
    response.headers["Content-Disposition"] = f'{disposition}; filename="{image_id}.{extension}"'
    return response


@research_agent_bp.get("/api/ai/user-research/export")
@require_permission("user_research_manage")
@access_admin_required
def export_archive():
    response = Response(json.dumps(scoped_store().export_archive(), ensure_ascii=False, indent=2),
                        content_type="application/json; charset=utf-8")
    response.headers["Content-Disposition"] = 'attachment; filename="research-archive.json"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


def private_json(**data):
    response = jsonify(data)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _client_answer(answer, *, staged=False):
    """Project sanitized research answers for legacy clients."""
    if not answer or not answer.get("phase") or staged or request.headers.get("X-Research-Stages") == "1":
        return answer
    visible = dict(answer)
    if answer.get("overview") and not answer.get("findings"):
        visible["findings"] = [{"kind": "inference", "text": answer["overview"],
                                "evidence_ids": [], "statistic_ids": []}]
    return visible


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
        knowledge = store()
        detail = ResearchHistory(knowledge).detail(str(session["feishu_user_id"]), conversation_id, before=before)
        detail = scoped_store(knowledge).sanitize_detail(detail)
        for turn in detail["turns"]:
            turn["answer"] = _client_answer(turn["answer"])
        return private_json(**detail)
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


@research_agent_bp.get("/api/ai/user-research/analysis-preview/<request_id>")
@require_permission("user_research")
def analysis_preview(request_id):
    knowledge = store()
    owner = str(session["feishu_user_id"])
    preview = ResearchHistory(knowledge).preview(owner, request_id)
    seen = request.args.get("seen", default=-1, type=int)
    if preview and len(preview.get("findings", [])) <= seen:
        return private_json(preview=None)
    if preview:
        preview = scoped_store(knowledge).sanitize_answer(preview)
    return private_json(preview=preview)


@research_agent_bp.get("/api/ai/user-research/analysis-stage/<turn_id>")
@require_permission("user_research")
def analysis_stage(turn_id):
    knowledge = store()
    try:
        data = ResearchHistory(knowledge).progress(str(session["feishu_user_id"]), turn_id,
                                                   request.args.get("seen", -1, type=int))
    except KeyError:
        return jsonify(message="分析不存在或已删除。"), 404
    if data["answer"]:
        data["answer"] = scoped_store(knowledge).sanitize_answer(data["answer"])
    return private_json(**data)


@research_agent_bp.get("/api/ai/user-research/analysis-detail/<turn_id>")
@require_permission("user_research")
def analysis_detail(turn_id):
    knowledge = store()
    answer = ResearchHistory(knowledge).completed_answer(str(session["feishu_user_id"]), turn_id)
    if not answer:
        return private_json(pending=False)
    answer = scoped_store(knowledge).sanitize_answer(answer)
    if answer.get("expanding"):
        return private_json(pending=True)
    return private_json(pending=False, answer=answer)


@research_agent_bp.post("/api/ai/user-research/analyze")
@require_permission("user_research")
@csrf_protected
def ask():
    started = monotonic()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(message="问题格式无效"), 400
    question = str(data.get("question") or "").strip()
    model = data.get("model", "default")
    if model not in ("default", "spark"):
        return jsonify(message="请选择默认模型或 DGX Spark。"), 400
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
    quick = data.get("quick", False)
    # New staged clients default to detailed. Explicit quick=False still means deep.
    detailed = data.get("detailed", data.get("staged") is True and "quick" not in data)
    if not isinstance(quick, bool) or not isinstance(detailed, bool) or (quick and detailed):
        return jsonify(message="回答模式无效"), 400
    # Preserve the untimed streaming protocol for clients without a mode.
    timed = "quick" in data or detailed
    slots = _quick_slots if quick else _analysis_slots
    if not slots.acquire(blocking=False):
        return jsonify(message="当前分析任务较多，请稍后重试"), 429
    history, owner, turn = None, str(session["feishu_user_id"]), None
    background = False
    try:
        knowledge = store()
        scoped = scoped_store(knowledge)
        if scoped.principal["group"] == "NONE":
            return jsonify(message="当前账号未匹配可查看调研的飞书部门。"), 403
        if source_ids and not set(source_ids).issubset(source["id"] for source in scoped.sources()):
            return jsonify(message="所选资料不存在或当前账号无权访问，请调整资料范围。"), 403
        history = ResearchHistory(knowledge)
        scope = {"kind": kind, "source_ids": source_ids}
        phased = current_app.extensions.get("research_chat_staged")
        if phased:
            scope["staged"] = True
        # Preserve the request fingerprint for clients that predate model selection.
        if model == "spark":
            scope["model"] = model
        if quick:
            scope["quick"] = True
        if detailed:
            scope["detailed"] = True
        turn, created = history.begin(owner, question, scope, conversation_id, request_id)
        if not created:
            if phased and turn["status"] == "running" and data.get("staged") is True:
                return private_json(**(scoped.sanitize_answer(turn["answer"]) or {"mode": "staged", "phase": "titles",
                                    "sources": [], "statistics": [], "findings": [], "actions": [], "gaps": []}), processing=True,
                                    conversation_id=turn["conversation_id"], turn_id=turn["id"])
            if turn["status"] != "complete":
                return jsonify(message="该请求尚未完成或已中断，请在历史会话中查看。",
                               conversation_id=turn["conversation_id"]), 409
            visible = _client_answer(scoped.sanitize_answer(turn["answer"]), staged=data.get("staged") is True)
            return private_json(**visible, conversation_id=turn["conversation_id"], turn_id=turn["id"])
        complete = research_spark.complete if model == "spark" else current_app.extensions.get("research_chat_complete")
        stream = research_spark.complete if model == "spark" else current_app.extensions.get("research_chat_stream")
        from .research_insights import evidence

        provider = research_spark.complete if model == "spark" else current_app.extensions.get(
            "research_chat_quick" if quick else "research_chat_deep")

        def timed_complete(messages, seconds):
            return provider(messages, budget=seconds) if provider else complete(messages)

        def detailed_stream(messages, progress):
            remaining = max(0.1, started + research_quick.ANSWER_BUDGET - monotonic())
            return stream(messages, progress, budget=remaining)

        def lookup(fingerprint):
            if model == "spark" and not research_spark.configured():
                return None
            prior = history.recent(owner, question, scope, fingerprint)
            return prior if prior and scoped.sanitize_answer(prior)["mode"] == "analysis" else None

        def preview(answer):
            return history.stage(owner, turn["id"], answer)

        if phased:
            from . import research_staged
            engine = research_spark.complete if model == "spark" else phased

            def staged_answer():
                return research_staged.run(scoped, question, scope, engine, preview,
                    lookup=lookup, refresh=lambda: scoped_store(knowledge), started=started)

            if data.get("staged") is True:
                first = research_staged.initial()
                preview(first)

                @copy_current_request_context
                def process():
                    try:
                        history.finish(owner, turn["id"], answer=staged_answer())
                    except InterruptedError:
                        pass  # Deleted by its owner while reading.
                    except Exception as exc:
                        current_app.logger.warning("Research stages stopped (%s)", type(exc).__name__)
                        history.finish(owner, turn["id"], error="本次分析中断，请重新分析。")
                    finally:
                        slots.release()

                research_staged.workers.submit(process)
                background = True
                return private_json(**first, processing=True, conversation_id=turn["conversation_id"], turn_id=turn["id"])
            answer = staged_answer()
            history.finish(owner, turn["id"], answer=answer)
            return private_json(**_client_answer(scoped_store(knowledge).sanitize_answer(answer)),
                                conversation_id=turn["conversation_id"], turn_id=turn["id"])

        deferred = None

        def continue_detail(task, resolve, fingerprint):
            nonlocal deferred

            def attach(future):
                expanded = None
                try:
                    expanded = resolve(future.result())
                except Exception as exc:
                    logging.getLogger(__name__).info("Detail unavailable: %s", type(exc).__name__)
                history.attach_detail(owner, turn["id"], expanded, fingerprint)

            deferred = task, attach

        previews = request_id and data.get("preview") is True
        result = analyze(scoped, question, timed_complete if timed and not detailed else complete,
                         kind=kind, source_ids=source_ids,
                         supplement=copy_current_request_context(evidence) if timed else evidence,
                         stream_complete=detailed_stream if detailed and stream else stream,
                         quick_deadline=started + research_quick.ANSWER_BUDGET if quick else None,
                         deep_deadline=started + research_deep.ANSWER_BUDGET if timed and not quick and not detailed else None,
                         detail_deadline=started + research_deep.DETAIL_FIRST_BUDGET if detailed else None,
                         on_deferred=continue_detail if detailed and previews else None,
                         on_ready=preview if previews else None, lookup=lookup)
        result["elapsed_ms"] = round((monotonic() - started) * 1000)
        if deferred:
            result["expanding"] = time() + 30
        if not history.finish(owner, turn["id"], answer=result):
            return jsonify(message="该会话已在其他页面删除，本次结果未保存。"), 409
        if deferred:
            task, attach = deferred
            task.add_done_callback(attach)
        return private_json(**scoped_store(knowledge).sanitize_answer(result), conversation_id=turn["conversation_id"], turn_id=turn["id"])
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
        if not background:
            slots.release()


@research_agent_bp.post("/api/ai/user-research/sync")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def sync():
    if not actor().can_manage_studies:
        return jsonify(message="当前账号无权更新问卷"), 403
    knowledge = store()
    job_id, created = knowledge.start_job()
    if created:
        _executor.submit(studies.run_sources, knowledge, reader(), job_id=job_id, actor=str(session["feishu_user_id"]))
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
@require_permission("user_research")
@csrf_protected
def import_source():
    who = actor()
    if not who.can_import_sources:
        return jsonify(message="当前账号无权向共享研究库添加资料。"), 403
    admin = who.can_manage_library and can_manage()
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
        origin = "manual"
        if request.files:
            content = file_text(request.files["file"])
            metadata["note"] = "已导入文件文字；图片和音视频未转写"
        elif data.get("mode") == "feishu":
            if admin:
                source_reader = reader()
            else:
                # A board viewer may share a snapshot using only their own Feishu permissions.
                get_token = current_app.extensions.get("research_user_token")
                token = get_token() if get_token else ""
                if not token:
                    raise SourceError("无法验证飞书阅读权限，请重新登录，或改用上传文件、粘贴正文。")
                source_reader = FeishuResearchReader(lambda: token)
                origin = "user_snapshot"
            content, metadata = (source_reader.read_survey(url) if kind == "调研" and studies.direct_url(url)
                                 else source_reader.read(url))
        else:
            content = str(data.get("content") or "").strip()
        empty_survey = metadata.get("survey_table") and metadata["tables"][0]["records"] == 0
        if not content.strip() and not empty_survey:
            raise ValueError("没有可读取的文字，请补充访谈正文或问卷结果；扫描件需要先转成文字")
        knowledge = store()
        stage = data.get("stage", "进行中" if metadata.get("survey_table") else "")
        if stage not in ("", "排队中", "进行中", "已暂停", "已完成"):
            raise ValueError("请选择调研状态")
        source_id = knowledge.save(title=title, url=url, kind=kind, content=content, metadata=metadata, stage=stage,
                                   ownership=(who.primary_department, who.uid), origin=origin, create_only=not admin)
        return jsonify(source_id=source_id), 201
    except SourceConflict as exc:
        return jsonify(message=str(exc)), 409
    except (ValueError, SourceError) as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Research source import failed")
        return jsonify(message="导入失败，请检查文件格式或飞书阅读权限后重试"), 422


@research_agent_bp.delete("/api/ai/user-research/sources/<source_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def delete_source(source_id):
    if source_id.startswith("project:"):
        return jsonify(message="项目快照由调研看板统一管理"), 409
    if not scoped_store().can_read(source_id):
        return jsonify(message="资料不存在或当前账号无权访问"), 404
    store().delete(source_id)
    return jsonify(success=True)


def lookup_people(query):
    """Resolve exact names to stable account IDs, retaining duplicate-name candidates."""
    import pytds
    from secret_settings import sql_server_config
    query = str(query or "").strip()
    if not 1 <= len(query) <= 120:
        raise ValueError("请输入完整姓名或飞书账号 ID")
    with pytds.connect(**sql_server_config()) as db:
        return directory_people(db.cursor(), query)


@research_agent_bp.get("/api/ai/user-research/access/me")
@require_permission("user_research")
def access_me():
    scoped = scoped_store()
    return private_json(access=scoped.principal, can_admin_access=can_admin_access())


@research_agent_bp.get("/api/ai/user-research/access")
@require_permission("user_research_manage")
@access_admin_required
def access_overview():
    scoped = scoped_store()
    sources = []
    for row in scoped.knowledge.sources():
        owner = scoped.groups[row["id"]]
        sources.append({**{k: row[k] for k in ("id", "title", "kind", "status")},
                        **{k: owner[k] for k in ("department", "departments", "basis", "inherited_from")},
                        "shared": all(research_departments.can_read("SHARED", name) for name in owner["departments"])})
    return private_json(access=scoped.principal, audit=scoped.policy.audit(), version=scoped.policy.controls()["version"],
                        sources=sources)


@research_agent_bp.get("/api/ai/user-research/access/departments")
@require_permission("user_research_manage")
@access_admin_required
def access_departments():
    rules = controls.current()
    try:
        choices = {row["id"]: row for row in research_departments.directory_choices()}
    except Exception:
        choices = {}
    rows = []
    for key, name in research_departments.ROOTS.items():
        row = choices.get(key, {"id": key, "path": name, "aliases": []})
        rows.append(dict(row, name=name, **controls.department(name, rules)))
    return private_json(departments=sorted(rows, key=lambda r: r["path"]), version=rules["version"],
                        directory_unavailable=not choices)


def control_fields():
    from .research_people import dictionary
    from .research_workbench import transaction
    if current_app.config.get("RESEARCH_KNOWLEDGE_PATH") and "research_workbench_db" not in current_app.extensions:
        raise ValueError("未连接用户工作台，无法设置保密字段")
    with transaction() as db:
        return dictionary(db)


@research_agent_bp.get("/api/ai/user-research/access/privacy")
@require_permission("user_research_manage")
@access_admin_required
def access_privacy():
    rules = controls.current()
    try:
        fields = [{k: t[k] for k in ("code", "label", "section_name", "is_private")} for t in control_fields().values()]
    except Exception:
        return jsonify(message="用户字段读取失败，请检查工作台连接后重试。"), 503
    return private_json(fields=fields, version=rules["version"])


@research_agent_bp.get("/api/ai/user-research/access/readers")
@require_permission("user_research_manage")
@access_admin_required
def access_readers():
    rules = controls.current()
    rows, warnings = controls.readers(rules)
    return private_json(readers=rows, warnings=warnings, version=rules["version"])


@research_agent_bp.patch("/api/ai/user-research/access/controls")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_controls_save():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(message="请检查权限设置"), 400
    action = data.get("action")
    try:
        policy = ResearchAccess(store())
        existing = policy.controls()
        if data.get("version") != existing["version"]:
            raise controls.Conflict("权限设置已更新，请刷新后重新核对")
        fields = control_fields() if action == "fields" or (action == "reader" and data.get("mode") == "selected") else {}
        accounts = []
        if action == "reader" and data.get("mode") != "default":
            uid = data.get("user_id")
            accounts = lookup_people(uid)
            # A departing colleague can still be blocked even after leaving the login directory.
            if not accounts and isinstance(uid, str) and data.get("mode") == "none":
                known = existing["readers"].get(uid) or controls.default_readers()[0].get(uid)
                if known:
                    accounts = [{"user_id": uid, "name": known.get("name") or uid}]
        change = controls.validate(action, data, fields, accounts)
        if action == "fields" and not all(change[2].values()) and data.get("confirm_public") is not True:
            raise ValueError("取消保密会扩大可见范围，请确认后保存")
        saved = controls.save(policy, str(session["feishu_user_id"]), data.get("version"), change)
        return private_json(ok=True, version=saved["version"])
    except controls.Conflict as exc:
        return jsonify(message=str(exc)), 409
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Unable to update research access controls")
        return jsonify(message="权限未保存，请核对通讯录及工作台连接后重试。"), 503


@research_agent_bp.get("/api/ai/user-research/access/people")
@require_permission("user_research_manage")
@access_admin_required
def access_people():
    try:
        return private_json(people=lookup_people(request.args.get("q")))
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Research permission directory lookup failed")
        return jsonify(message="人员目录暂不可用，请稍后重试。"), 503


@research_agent_bp.get("/api/ai/user-research/access/preview")
@require_permission("user_research_manage")
@access_admin_required
def access_preview():
    try:
        people = lookup_people(request.args.get("user_id"))
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Research permission preview lookup failed")
        return jsonify(message="人员目录暂不可用，请稍后重试。"), 503
    if len(people) != 1:
        return jsonify(message="请先查找并选择一个明确的人员账号。"), 400
    scoped = scoped_store(user_id=people[0]["user_id"])
    from .research_workbench import research_identity, PRIVATE_COLUMNS_PERMISSION
    subject, _ = research_identity(people[0]["user_id"])
    private = "无保密字段权限"
    if subject.can_view:
        if subject.reader.get("mode") == "selected":
            private = "指定保密字段 " + str(len(subject.reader["codes"])) + " 项"
        elif subject.can_read_private_columns:
            private = "全部保密字段"
        elif not subject.reader and subject.uid.startswith(("ou_", "ou-")):
            if (permission_manager.is_permission_enabled(PRIVATE_COLUMNS_PERMISSION) and permission_manager
                    .get_user_permission_overrides(subject.uid).get(PRIVATE_COLUMNS_PERMISSION, {}).get("is_allowed")):
                private = "全部保密字段"
    return private_json(access=dict(scoped.principal, name=people[0]["name"], private_label=private),
                        sources=[{"id": row["id"], "title": row["title"], "departments": row["departments"], "status": row["status"], "kind": row["kind"]} for row in scoped.sources()])


@research_agent_bp.delete("/api/ai/user-research/access/rules/<rule_id>")
@research_agent_bp.post("/api/ai/user-research/access/rules")
@research_agent_bp.patch("/api/ai/user-research/access/rules/<rule_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_rule_save(rule_id=None):
    return jsonify(message="已统一按飞书部门判断可见范围，个人和项目组规则已停用。"), 410


@research_agent_bp.patch("/api/ai/user-research/access/sources/<source_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_source_save(source_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "department" not in data:
        return jsonify(message="请选择提报部门或标记为待确认"), 400
    try:
        ResearchAccess(store()).assign(source_id, data["department"], str(session["feishu_user_id"]))
        return private_json(ok=True)
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except KeyError:
        return jsonify(message="资料不存在"), 404


@research_agent_bp.post("/api/ai/user-research/access/sync")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_sync():
    return jsonify(message="已改为系统管理，请直接维护提报部门"), 410


@research_agent_bp.get("/api/ai/user-research/studies/<source_id>")
@require_permission("user_research")
def study_detail(source_id):
    if not actor().can_manage_studies:
        return jsonify(message="当前账号无权管理调研"), 403
    scoped = scoped_store()
    if not scoped.can_read(source_id):
        return jsonify(message="调研不存在或无权查看"), 404
    try:
        return private_json(**studies.describe(scoped.knowledge, source_id))
    except Problem as exc:
        return jsonify(message=str(exc)), exc.status


@research_agent_bp.post("/api/ai/user-research/studies/<source_id>")
@require_permission("user_research")
@csrf_protected
def study_update(source_id):
    who = actor()
    if not who.can_manage_studies:
        return jsonify(message="当前账号无权管理调研"), 403
    scoped = scoped_store()
    if not scoped.can_read(source_id):
        return jsonify(message="调研不存在或无权查看"), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("event"), str):
        return jsonify(message="请选择调研操作"), 400
    try:
        studies.change_source(scoped.knowledge, reader(), source_id, data, who.uid)
        return private_json(**studies.describe(scoped.knowledge, source_id))
    except Problem as exc:
        return jsonify(message=str(exc)), exc.status
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
