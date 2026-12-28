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

from department_permissions import is_local_superadmin, permission_manager, require_permission
from secret_settings import relocate_storage_path
from . import research_deep, research_quick, research_spark
from .research_feishu import FeishuResearchReader, SourceError, sync_catalog
from .research_history import HistoryConflict, ResearchHistory
from .research_access import ResearchAccess, ScopedResearchStore, GROUPS, directory_people
from .research_knowledge import DEFAULT_CATALOG, KINDS, KnowledgeStore, analyze, passages, safe_url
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
    owner = str(user_id or session["feishu_user_id"])
    local_admin = (user_id is None and owner == "dev_admin_user_001" and is_local_superadmin()
                   and not permission_manager._get_debug_user_from_session().get("open_id")
                   and not permission_manager._get_debug_departments_from_session())
    resolver = current_app.extensions.get("research_access_identity")
    if resolver:
        identity = resolver(owner)
        principal = policy.principal(identity)
    else:
        context = permission_manager._permission_context(owner)
        identity = {"user_id": owner, "name": session.get("feishu_user_name", owner) if owner == session.get("feishu_user_id") else owner,
                    "department_names": context["valid_departments"]}
        # The loopback administrator's explicit group overrides inherited rules. Its
        # synthetic department IDs cannot be resolved by the Feishu directory.
        principal = policy.principal(identity, None if local_admin else lambda root:
                                     permission_manager._user_in_department_tree(
                                         context["user_departments"], root, include_excluded=True))
    # The local middleware supplies this synthetic administrator. Never grant the
    # caller's temporary access to a previewed account or an impersonated member.
    if local_admin:
        principal = dict(principal, group="LKK", label="LKK", reason="本地管理员", matched_rules=[])
    return ScopedResearchStore(knowledge, principal, policy)


def can_admin_access(scoped=None):
    return can_manage() and (scoped or scoped_store()).principal["group"] == "LKK"


@research_agent_bp.get("/ai/user-research")
@require_permission("user_research")
def page():
    scoped = scoped_store()
    manifest_path = Path(__file__).resolve().parents[2] / "static/user-research/.vite/manifest.json"
    if not manifest_path.is_file():
        abort(503, description="用研页面资源暂不可用，请联系管理员完成前端构建。")
    frontend = json.loads(manifest_path.read_text(encoding="utf-8"))["src/main.tsx"]
    manage = can_admin_access(scoped)
    response = Response(render_template("流程与AI部/research_agent.html", can_manage=manage,
                        csrf_token=csrf_signer().dumps(str(session["feishu_user_id"])),
                        catalog_url=DEFAULT_CATALOG if manage else "", frontend=frontend,
                        access=scoped.principal, can_admin_access=manage,
                        spark_configured=research_spark.configured()))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@research_agent_bp.get("/api/ai/user-research/library")
@require_permission("user_research")
def library():
    knowledge = store()
    scoped = scoped_store(knowledge)
    admin = can_admin_access(scoped)
    # Read progress first so the final poll always includes the last saved source.
    job = knowledge.latest_job() if admin else None
    sources = scoped.sources()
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
    response = Response(render_template("流程与AI部/research_source.html", source=snapshot,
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
        return private_json(**scoped_store(knowledge).sanitize_detail(detail))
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
    detailed = data.get("detailed", False)
    if not isinstance(quick, bool) or not isinstance(detailed, bool) or (quick and detailed):
        return jsonify(message="回答模式无效"), 400
    # Preserve the untimed streaming protocol for clients without a mode.
    timed = "quick" in data or detailed
    slots = _quick_slots if quick else _analysis_slots
    if not slots.acquire(blocking=False):
        return jsonify(message="当前分析任务较多，请稍后重试"), 429
    history, owner, turn = None, str(session["feishu_user_id"]), None
    try:
        knowledge = store()
        scoped = scoped_store(knowledge)
        if source_ids and not set(source_ids).issubset(source["id"] for source in scoped.sources()):
            return jsonify(message="所选资料不存在或当前账号无权访问，请调整资料范围。"), 403
        history = ResearchHistory(knowledge)
        scope = {"kind": kind, "source_ids": source_ids}
        # Preserve the request fingerprint for clients that predate model selection.
        if model == "spark":
            scope["model"] = model
        if quick:
            scope["quick"] = True
        if detailed:
            scope["detailed"] = True
        turn, created = history.begin(owner, question, scope, conversation_id, request_id)
        if not created:
            if turn["status"] != "complete":
                return jsonify(message="该请求尚未完成或已中断，请在历史会话中查看。",
                               conversation_id=turn["conversation_id"]), 409
            return private_json(**scoped.sanitize_answer(turn["answer"]), conversation_id=turn["conversation_id"], turn_id=turn["id"])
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
            history.stage(owner, turn["id"], answer)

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
        slots.release()


@research_agent_bp.post("/api/ai/user-research/sync")
@require_permission("user_research_manage")
@csrf_protected
def sync():
    if not can_admin_access():
        return jsonify(message="仅 LKK 组资料管理员可以同步目录。"), 403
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
    if not can_admin_access():
        return jsonify(message="仅 LKK 组资料管理员可以导入资料。"), 403
    if request.content_length and request.content_length > 13 * 1024 * 1024:
        return jsonify(message="上传内容过大，文件不能超过 12 MB"), 413
    data = request.form if request.files else request.get_json(silent=True) or {}
    try:
        if not isinstance(data, dict) and not request.files:
            raise ValueError("资料格式无效")
        url = safe_url(data.get("url"))
        title = str(data.get("title") or "").strip()
        kind = data.get("kind", "搜集")
        project_group = data.get("project_group", "LKK")
        if not isinstance(project_group, str) or project_group not in GROUPS:
            raise ValueError("请选择资料所属项目组")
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
        knowledge = store()
        source_id = knowledge.save(title=title, url=url, kind=kind, content=content, metadata=metadata)
        ResearchAccess(knowledge).override_source(source_id, project_group, str(session["feishu_user_id"]))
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
    if not scoped_store().can_read(source_id):
        return jsonify(message="资料不存在或当前账号无权访问"), 404
    store().delete(source_id)
    return jsonify(success=True)


def access_admin_required(fn):
    @wraps(fn)
    def decorated(*args, **kwargs):
        if not can_admin_access():
            return jsonify(message="仅 LKK 组资料管理员可使用权限控制台。"), 403
        return fn(*args, **kwargs)
    return decorated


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
    return private_json(access=scoped.principal, can_admin_access=can_admin_access(scoped))


@research_agent_bp.get("/api/ai/user-research/access")
@require_permission("user_research_manage")
@access_admin_required
def access_overview():
    scoped = scoped_store()
    return private_json(access=scoped.principal, rules=scoped.policy.rules(), audit=scoped.policy.audit(),
                        sources=[{"id": source["id"], "title": source["title"], "kind": source["kind"],
                                  "origin": source["origin"], **scoped.groups.get(source["id"], {"group": "UNCLASSIFIED"})}
                                 for source in scoped.knowledge.sources()])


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
    return private_json(access=dict(scoped.principal, name=people[0]["name"]),
                        sources=[{"id": row["id"], "title": row["title"], "project_group": row["project_group"]} for row in scoped.sources()])


@research_agent_bp.post("/api/ai/user-research/access/rules")
@research_agent_bp.patch("/api/ai/user-research/access/rules/<rule_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_rule_save(rule_id=None):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(message="权限规则格式无效"), 400
    try:
        kind, key = data.get("subject_type"), data.get("subject_key")
        name = key
        if kind == "user":
            matches = lookup_people(key)
            if len(matches) != 1 or matches[0]["user_id"] != key:
                raise ValueError("请查找并选择明确的飞书人员账号，同名人员不会自动合并授权")
            name = matches[0]["name"]
        policy = ResearchAccess(store())
        if rule_id and not any(rule["id"] == rule_id for rule in policy.rules()):
            return jsonify(message="规则不存在"), 404
        key = policy.set_rule(kind, key, name, data.get("access_group"), str(session["feishu_user_id"]), rule_id=rule_id)
        return private_json(id=key)
    except ValueError as exc:
        return jsonify(message=str(exc)), 400


@research_agent_bp.delete("/api/ai/user-research/access/rules/<rule_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_rule_delete(rule_id):
    try:
        ResearchAccess(store()).delete_rule(rule_id, str(session["feishu_user_id"]))
        return private_json(ok=True)
    except KeyError:
        return jsonify(message="规则不存在"), 404


@research_agent_bp.patch("/api/ai/user-research/access/sources/<source_id>")
@require_permission("user_research_manage")
@csrf_protected
@access_admin_required
def access_source_save(source_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "group" not in data:
        return jsonify(message="请指定分组或恢复跟随飞书"), 400
    try:
        ResearchAccess(store()).override_source(source_id, data["group"], str(session["feishu_user_id"]))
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
    try:
        entries = reader().catalog()
        ResearchAccess(store()).sync_groups(entries, str(session["feishu_user_id"]))
        return private_json(updated=len(entries))
    except (ValueError, SourceError) as exc:
        return jsonify(message=str(exc)), 400
