"""Authenticated workbench endpoints. Never accept a client-supplied identity or data scope."""

import json
from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit

from flask import current_app, jsonify, request, send_file

from department_permissions import require_permission

from . import research_images
from . import research_people as people
from .research_workbench import (
    Problem,
    actor,
    advance,
    integer,
    iso,
    ledger,
    project,
    submit,
    text,
    transaction,
)


def overview(db, who):
    tags = people.dictionary(db) if who.can_view else {}
    return {
        "directory_scope": people.directory_scope(db, who, tags) if who.can_view else "",
        "operator": who.operator,
        "can_manage_studies": who.can_manage_studies,
        "workbench_admin": who.workbench_admin,
        "local_full_access": who.local_full_access,
        "can_read_private": who.can_read_private,
        "can_read_private_columns": who.can_read_private_columns,
        "can_view_portraits": who.can_view_portraits,
        "can_edit_avatar": who.operator and who.can_view_portraits,
        "can_import_users": who.can_import_users,
        "can_add_tags": who.can_add_tags,
        "departments": sorted(who.departments),
        "full": who.full,
        "submit_departments": who.submit_departments,
        "can_view": who.can_view,
        "projects": ledger(db, who),
        "tags": [v for k, v in tags.items() if who.sees_field(k, v)],
    }


def user_template(db, who):
    who.require_user_import()
    return send_file(
        people.user_template(db),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="用户信息上传模板.xlsx",
    )


def study(db, who, pid):
    row = project(db, who, pid)
    if who.can_manage_studies:
        from .research_agent import store
        from .research_studies import describe, project_key
        row["management"] = describe(store(), project_key(pid), iso(row))
    row.pop("owner_id", None)
    if not who.can_read_private:
        row.pop("source_url")
        row.pop("file_name")
    history = db.all(
        """SELECT TOP (40) received_count,valid_count,event_type,recorded_at,note
                        FROM dbo.research_progress WHERE project_id=%s ORDER BY id DESC""",
        pid,
    )
    metrics = db.one(
        """SELECT COUNT(*) imported,COUNT(DISTINCT user_id) users,
             COUNT(CASE WHEN match_status='anonymous' THEN 1 END) anonymous,
             COUNT(CASE WHEN match_status='conflict' OR pending_count>0 THEN 1 END) pending
             FROM dbo.research_responses WHERE project_id=%s""",
        pid,
    )
    if not who.can_read_private:
        metrics.pop("pending")
    return {
        "project": iso(row),
        "history": [iso(x) for x in history],
        "metrics": metrics,
        "stats": people.distributions(db, pid, people.dictionary(db)),
    }


def attachment(db, who, pid):
    who.require_private_read()
    row = project(db, who, pid)
    if not row["file_name"]:
        raise Problem("没有附件", 404)
    data = db.one("SELECT file_cipher FROM dbo.research_projects WHERE id=%s", pid)
    result = send_file(
        BytesIO(db.open(data["file_cipher"], raw=True)),
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=row["file_name"],
        conditional=False,
    )
    result.headers["X-Content-Type-Options"] = "nosniff"
    result.headers["Content-Security-Policy"] = "sandbox"
    return result


def parse_notes(db, who, data):
    who.require_operator()
    import re

    tags = people.dictionary(db)
    labels = people.mapping(tags)
    fields, missing = {}, []
    for line in re.split(r"[\n；;]", text(data.get("notes"), 8000, True)):
        if not line.strip():
            continue
        parts = re.split(r"[:：=]", line, maxsplit=1)
        key = labels.get(people.norm(parts[0]))
        if len(parts) != 2 or not key or key == "A" or key in fields:
            missing.append(line)
        else:
            fields[key] = parts[1].strip()
    return {"fields": fields, "unmapped": missing}


def finish_with_results(who, data):
    from .research_agent import reader
    from .research_reports import linked_rows

    who.require_operator()
    with transaction() as db:
        p = project(db, who, data.get("id"))
        url = p["source_url"]
        if p["status"] != "active" or not url or data.get("source_url", url) != url:
            raise Problem("请先保存项目的结果表链接，刷新后再归档。", 409)
    # Don't wait for the network while holding the profile/project write locks.
    headers, rows = linked_rows(reader(), url)
    if not rows:
        raise Problem("结果表没有可导入的答卷，尚未归档。", 409)
    with transaction() as db:
        people.ingest_rows(db, who, p["id"], "feishu", headers, rows, True)
        current = project(db, who, p["id"], True)
        if current["source_url"] != url:
            raise Problem("结果表已变化，请重新核对后归档。", 409)
        if current["received_count"] < p["received_count"]:
            raise Problem("回收数量已变化，请刷新核对。", 409)
        return advance(db, who, {**data, "received_count": max(
            current["received_count"], integer(data.get("received_count", 0)))})


def execute(action, writing):
    from .research_insights import intake
    try:
        who = actor()
        if action == "submit" and not who.submit_departments:
            raise Problem("当前账号没有调研提报权限", 403)
        if not who.can_view and (not who.submit_departments or action not in ("overview", "submit")):
            raise Problem("当前账号无权查看调研资料，请联系流程与AI部核对", 403)
        if writing and (request.content_length or 0) > 14 * 1024 * 1024:
            raise Problem("请求过大", 413)
        data = (
            (request.get_json(silent=True) if request.is_json else request.form) if writing else request.args
        )
        if not hasattr(data, "get"):
            raise Problem("请求格式无效")
        avatar = None
        if writing and action == "save" and not request.is_json:
            who.require_operator()
            if not who.can_view_portraits:
                raise Problem("当前账号无权编辑头像", 403)
            files = request.files.getlist("avatar")
            if len(files) != 1 or data.get("avatar_action") != "upload":
                raise Problem("请选择一张头像图片")
            try:
                data = {**data, "fields": json.loads(data.get("fields", "{}"))}
            except ValueError:
                raise Problem("档案字段格式无效") from None
            avatar = research_images.prepare_avatar(files[0])
        pid = data.get("id")
        reads = {
            "overview": lambda db: overview(db, who),
            "project": lambda db: study(db, who, pid),
            "notice": lambda db: {"notice_status": project(db, who, pid)["notice_status"]},
            "file": lambda db: attachment(db, who, pid),
            "person": lambda db: people.detail(db, who, text(pid, 32, True)),
            "user-template": lambda db: user_template(db, who),
            "image": lambda db: research_images.serve(
                db, who, text(pid, 64, True), thumbnail=data.get("size") == "thumb"
            ),
            "pending": lambda db: people.pending(db, who, pid),
            "candidates": lambda db: people.recruitment(db, who, data),
        }
        writes = {
            "assess": lambda db: intake(db, who, data),
            "people": lambda db: people.people(
                db, who, data,
                cache=current_app.extensions.setdefault("research_directory_cache", people.DirectoryCache()),
            ),
            "submit": lambda db: submit(db, who, data, request.files.get("file")),
            "similar": lambda db: ledger(db, who),
            "progress": lambda db: advance(db, who, data),
            "tag": lambda db: people.save_tag(db, who, data),
            "parse": lambda db: parse_notes(db, who, data),
            "save": lambda db: people.save_user(db, who, data, avatar=avatar),
            "merge": lambda db: people.merge(db, who, data),
            "import-users": lambda db: people.ingest(db, who, request.files.get("file"), data, True),
            "import-results": lambda db: people.ingest(db, who, request.files.get("file"), data),
            "confirm": lambda db: people.confirm(db, who, data),
            "invited": lambda db: people.recruitment(db, who, data, record=True),
        }
        handler = (writes if writing else reads).get(action)
        if not handler:
            raise Problem("操作不存在", 404)
        if action == "progress" and data.get("event") in ("start", "manual") and data.get("source_url"):
            from .research_agent import reader
            from .research_studies import direct_url
            who.require_operator()
            url = text(data["source_url"], 1000)
            if not direct_url(url):
                raise Problem("请绑定飞书结果表，不能使用目录记录或填写链接")
            if not parse_qs(urlsplit(url).query).get("table"):
                try:
                    data = {**data, "source_url": reader().bind_survey(url)}
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
        if action == "progress" and data.get("event") in ("finish", "reopen", "sync", "settings", "pause", "resume"):
            from .research_agent import store, reader
            from .research_studies import change_project
            if not who.can_manage_studies:
                raise Problem("当前账号无权管理调研", 403)
            if not re.fullmatch(r"[a-f0-9]{32}", str(pid)):
                raise Problem("项目不存在", 404)
            result = change_project(store(), reader(), pid, data, who)
        else:
            with transaction() as db:
                result = handler(db)
        if action == "submit" and result.get("id") and not result.get("duplicate"):
            # The pending row is durable before waking the delivery worker.
            wake = current_app.extensions.get("research_notice_wake")
            if wake:
                wake.set()
        if action == "similar":
            from .research_insights import recommend

            result = recommend(result, text(data.get("question"), 5000, True))
        response = jsonify(result) if isinstance(result, dict) else result
    except Problem as exc:
        if exc.status == 503 and exc.data.get("code"):
            current_app.logger.error("Workbench %s unavailable (%s)", action, exc.data["code"])
        response = jsonify(message=str(exc), **exc.data)
        response.status_code = exc.status
    except Exception as exc:
        current_app.logger.error("Workbench %s unavailable (%s)", action, type(exc).__name__)
        if action == "people":
            response = jsonify(message="用户列表查询失败，请管理员查看服务器日志中的 Workbench people unavailable。")
        else:
            response = jsonify(message="操作未完成，请检查文件格式、数据库连接和用研密钥后重试")
        response.status_code = 503
    response.headers["Cache-Control"] = "private, no-store"
    return response


def register(bp, protect):
    @bp.get("/api/ai/user-research/workbench/<action>")
    @require_permission("user_research")
    def workbench_read(action):
        return execute(action, False)

    @bp.post("/api/ai/user-research/workbench/<action>")
    @require_permission("user_research")
    @protect
    def workbench_write(action):
        return execute(action, True)
