"""System-owned study lifecycle and per-questionnaire synchronization.

Historical rows keep their source ids, evidence and ownership. SQL projects own
their status and department. Their redacted library snapshots are not projects.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import time
from urllib.parse import parse_qs, urlsplit
import uuid

from .research_feishu import SourceError, feishu_location
from .research_knowledge import DEFAULT_CATALOG, finished, now
from .research_workbench import Problem, advance, project, set_progress, table_id, transaction

BEIJING = timezone(timedelta(hours=8))
LOG = logging.getLogger(__name__)
STAGES = {"start": "进行中", "pause": "已暂停", "resume": "进行中", "reopen": "进行中", "finish": "已完成"}
ALLOWED = {"active": {"pause", "finish", "sync", "settings"}, "done": {"reopen"},
           "queued": {"start", "settings"}, "paused": {"resume", "settings"},
           "unknown": {"start", "finish", "settings"}}


def due_day(clock):
    local = clock.astimezone(BEIJING)
    return local.date().isoformat() if local.hour >= 2 else None


def stage_key(stage):
    label = (stage or "").strip()
    if finished(label):
        return "done"
    label = label.split("（")[0].split("(")[0].strip().lower().split(" ")[0]
    if label in ("进行中", "收集中", "active"):
        return "active"
    if label in ("已暂停", "暂停", "paused"):
        return "paused"
    if label in ("排队中", "待开始", "queued"):
        return "queued"
    return "unknown"


def direct_url(url):
    try:
        kind, token = feishu_location(url)
        if kind not in ("base", "wiki"):
            return ""
        if token == feishu_location(DEFAULT_CATALOG)[1]:
            return ""
        params = parse_qs(urlsplit(url).query, keep_blank_values=True)
        if "record" in params or len(params.get("table", [])) > 1:
            return ""
        if "table" in params:
            table_id(url)
        return url
    except (ValueError, Problem):
        return ""


def historical(db, key):
    row = db.execute("""SELECT id, title, url, kind, stage, status, origin, topic, subtopic, digest,
        json_extract(metadata,'$.format') fmt, json_extract(metadata,'$.related_source_id') related
        FROM sources WHERE id=? AND kind IN ('调研','深访') AND origin NOT LIKE 'project:%'""", (key,)).fetchone()
    if not row:
        raise Problem("调研不存在或已移除", 404)
    return dict(row)


def binding(row, state):
    if row["kind"] != "调研":
        return ""
    if state.get("binding") is not None:
        return state["binding"]
    # A personal Feishu import cannot authorize future reads with the application credential.
    if row["origin"] == "user_snapshot":
        return ""
    # Never replace an uploaded file, pasted text or a historical placeholder.
    if row["origin"].startswith("catalog:") or row.get("fmt") == "bitable":
        return direct_url(row["url"])
    return ""


def describe(store, key, row=None):
    with store.connect() as db:
        state = dict(db.execute("SELECT * FROM research_studies WHERE id=?", (key,)).fetchone() or {})
        result = {k: state.get(k) for k in ("last_success", "error", "completed_at", "completed_by", "owner")}
        result.update(auto_sync=bool(state.get("auto_sync", 1)), revision=state.get("revision", 0),
                      syncing=(state.get("expires") or 0) > time.time())
        if row is None:
            row = historical(db, key)
            result.update(source_url=binding(row, state), status=stage_key(row["stage"]))
        else:
            result.update(status=row["status"], owner=row.get("owner_id"), completed_at=row.get("completed_at"))
        result["events"] = [dict(r) for r in db.execute("""SELECT event, actor, recorded_at, note
            FROM research_study_events WHERE study_id=? ORDER BY seq DESC LIMIT 12""", (key,))]
        return result


def log(db, key, event, actor, note=""):
    db.execute("INSERT INTO research_study_events(study_id,event,actor,recorded_at,note) VALUES(?,?,?,?,?)",
               (key, event, actor, now(), note))


def check(db, key, token):
    if not db.execute("SELECT 1 FROM research_studies WHERE id=? AND lease=?", (key, token)).fetchone():
        raise Problem("调研已更新，请刷新后重试", 409)


@contextmanager
def claim(store, key, actor, day=None, version=None):
    """Short SQLite transactions only. A crashed process loses its lease."""
    token = uuid.uuid4().hex
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR IGNORE INTO research_studies(id) VALUES(?)", (key,))
        state = dict(db.execute("SELECT * FROM research_studies WHERE id=?", (key,)).fetchone())
        if version is not None and state["revision"] != version:
            raise Problem("调研状态已更新，请刷新后重试", 409)
        busy = (state["expires"] or 0) > time.time()
        if day and (busy or not state["auto_sync"] or state["last_day"] == day):
            token = None
        elif busy:
            raise Problem("此调研正在更新，请稍后再试", 409)
        else:
            db.execute("UPDATE research_studies SET lease=?, expires=? WHERE id=?", (token, time.time()+3600, key))
    if token is None:
        yield None
        return
    try:
        yield token, state
    except Exception as exc:
        if isinstance(exc, SourceError) or day:
            message = str(exc) if isinstance(exc, SourceError) else "同步失败，已保留上次数据，请稍后重试"
            with store.connect() as db:
                if db.execute("""UPDATE research_studies SET error=?,last_day=COALESCE(?,last_day)
                              WHERE id=? AND lease=?""", (message, day, key, token)).rowcount:
                    log(db, key, "sync_error", actor, message)
            raise Problem(message, 409) from exc
        raise
    finally:
        with store.connect() as db:
            db.execute("UPDATE research_studies SET lease=NULL,expires=NULL WHERE id=? AND lease=?", (key, token))


def update(db, key, token, actor, event, *, day=None, count=None, settings=None):
    check(db, key, token)
    stamp = now()
    if count is not None:
        db.execute("""UPDATE research_studies SET last_success=?,last_day=COALESCE(?,last_day),error=NULL
                      WHERE id=?""", (stamp, day, key))
        log(db, key, "sync", actor, f"回收 {count} 条")
    if event == "settings":
        if type(settings.get("auto_sync")) is not bool:
            raise Problem("请选择是否自动同步")
        db.execute("UPDATE research_studies SET auto_sync=? WHERE id=?", (settings["auto_sync"], key))
    if event == "finish":
        db.execute("UPDATE research_studies SET completed_at=?,completed_by=? WHERE id=?", (stamp, actor, key))
    if event == "reopen":
        db.execute("UPDATE research_studies SET completed_at=NULL,completed_by=NULL WHERE id=?", (key,))
    if actor != "scheduler":
        db.execute("UPDATE research_studies SET owner=COALESCE(owner,?) WHERE id=?", (actor, key))
    if event != "sync":
        log(db, key, event, actor)
    db.execute("UPDATE research_studies SET revision=revision+1 WHERE id=?", (key,))


def download(reader, url, previous):
    try:
        content, metadata = reader.read_survey(url)
        count = metadata["tables"][0]["records"]
        if type(count) is not int or count < 0:
            raise SourceError("无法核对回收量，保留上次数据")
        if not content.strip() and (previous or count):
            raise SourceError("结果表暂无可读答卷，保留上次数据，请核对结果表及权限")
        return content, metadata, count
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError("同步失败，请核对结果表和飞书应用读取权限") from exc


def change_source(store, reader, key, data, actor, day=None):
    event = data.get("event")
    with claim(store, key, actor, day, data.get("revision")) as work:
        if not work:
            return False
        token, state = work
        with store.connect() as db:
            row = historical(db, key)
        stage = stage_key(row["stage"])
        url = binding(row, state)
        if day and (stage != "active" or not url):
            return False
        if event not in ALLOWED[stage]:
            raise Problem("当前状态不支持此操作，请刷新", 409)
        if event == "settings":
            raw = data.get("source_url", url)
            if not isinstance(raw, str) or len(raw) > 1000 or (raw and not direct_url(raw)):
                raise Problem("请使用飞书问卷结果表链接，不能使用填写页或目录记录")
            if row["kind"] != "调研":
                raise Problem("仅问卷可绑定结果表")
        if event == "sync" and not url:
            raise Problem("请先绑定飞书问卷结果表")
        count = None

        def guard(db):
            check(db, key, token)
            if historical(db, key) != row:
                raise Problem("资料已变化，请刷新后重试", 409)

        if url and event in ("sync", "finish"):
            content, metadata, count = download(reader, url, row["status"] == "ready")
            if row["related"]:
                metadata["related_source_id"] = row["related"]
            store.save(source_id=key, title=row["title"], kind="调研", topic=row["topic"], subtopic=row["subtopic"],
                       stage=row["stage"], origin=row["origin"], url=url, content=content, metadata=metadata, guard=guard)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if count is None:
                guard(db)
            else:
                historical(db, key)
            if event == "settings":
                db.execute("UPDATE research_studies SET binding=? WHERE id=?", (raw, key))
                if raw != url:
                    db.execute("UPDATE research_studies SET error=NULL,last_success=NULL WHERE id=?", (key,))
            if event in STAGES:
                db.execute("UPDATE sources SET stage=? WHERE id=?", (STAGES[event], key))
            update(db, key, token, actor, event, day=day, count=count, settings=data)
        return True


def project_key(pid):
    return "project:" + pid


def change_project(store, reader, pid, data, who=None, day=None):
    """Refresh public evidence without silently importing contacts into user profiles."""
    from .research_workbench_api import finish_with_results
    event = data.get("event")
    if who is not None and not who.can_manage_studies:
        raise Problem("当前账号无权管理调研", 403)
    if who is None and (not day or event != "sync"):
        raise Problem("无效的定时任务", 403)
    actor = who.uid if who else "scheduler"
    key = project_key(pid)
    with claim(store, key, actor, day, data.get("revision")) as work:
        if not work:
            return False
        token, _ = work
        with transaction() as db:
            if who:
                p = project(db, who, pid)
            else:
                p = db.one("""SELECT id,title,department,status,kind,source_url,received_count,valid_count,updated_at
                            FROM dbo.research_projects WHERE id=%s AND status='active' AND kind=N'问卷'""", pid)
                if not p or not p["source_url"]:
                    return False
        if event not in ALLOWED[p["status"]]:
            raise Problem("项目状态已变化，请刷新", 409)
        url = p["source_url"] or ""
        if data.get("source_url", url) != url:
            raise Problem("请先保存结果表链接后再操作", 409)
        if event in ("sync", "settings") and (p["kind"] != "问卷" or not url):
            raise Problem("请先为问卷绑定飞书结果表")
        count = None
        if event in ("sync", "finish") and p["kind"] == "问卷" and url:
            try:
                if not direct_url(url):
                    raise SourceError("请核对飞书问卷结果表链接")
                content, metadata, count = download(reader, url, p["received_count"] > 0)
                if count < p["valid_count"]:
                    raise SourceError("回收量少于已核定有效数，已保留上次数据")
            except SourceError:
                with transaction() as db:
                    current = db.one("""SELECT id,received_count,valid_count,source_url FROM dbo.research_projects
                        WITH (UPDLOCK) WHERE id=%s AND status='active' AND source_url=%s""", pid, url)
                    if current:
                        set_progress(db, current, actor, "sync_error", current["received_count"],
                                     current["valid_count"], "飞书同步失败，保留上次数据")
                raise
            with transaction() as db:
                current = db.one("""SELECT id,received_count,valid_count,source_url FROM dbo.research_projects
                    WITH (UPDLOCK) WHERE id=%s AND status='active' AND source_url=%s AND department=%s
                    AND updated_at=%s""", pid, url, p["department"], p["updated_at"])
                if not current or count < current["valid_count"]:
                    raise Problem("项目已变化，请刷新后重试", 409)
                store.save(source_id=key, title=p["title"], url=url, kind="调研", origin=key, stage="进行中",
                           content=content, metadata=metadata, ownership=(p["department"], actor),
                           guard=lambda db: check(db, key, token))
                set_progress(db, current, actor, "sync", count, current["valid_count"], "已更新飞书问卷及回收量")
            data = {**data, "received_count": count, "source_url": url}
        result = {"id": pid}
        if event == "finish" and data.get("sync_results") in (True, "1"):
            result = finish_with_results(who, data)
        elif event in STAGES:
            with transaction() as db:
                current = project(db, who, pid, True)
                if current["source_url"] != p["source_url"] or current["status"] != p["status"]:
                    raise Problem("项目已变化，请刷新后重试", 409)
                result = advance(db, who, data)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            update(db, key, token, actor, event, day=day, count=count, settings=data)
            if event == "reopen" and p.get("conclusion"):
                log(db, key, "previous_report", actor, p["conclusion"])
            if event in STAGES:
                db.execute("UPDATE sources SET stage=? WHERE id=?", (STAGES[event], key))
        return result


def source_targets(store, day=None):
    with store.connect() as db:
        rows = db.execute("""SELECT s.id,s.url,s.stage,s.origin,json_extract(s.metadata,'$.format') fmt,
            s.kind,r.binding FROM sources s LEFT JOIN research_studies r ON r.id=s.id
            WHERE s.kind='调研' AND s.origin NOT LIKE 'project:%'
            AND (? IS NULL OR (COALESCE(r.auto_sync,1)=1 AND COALESCE(r.last_day,'')<>?))""", (day, day))
        return [r["id"] for r in map(dict, rows) if stage_key(r["stage"]) == "active" and binding(r, r)]


def run_sources(store, reader, *, day=None, job_id=None, actor="scheduler"):
    try:
        keys = source_targets(store, day)
        succeeded = 0
        for n, key in enumerate(keys, 1):
            try:
                if change_source(store, reader, key, {"event": "sync"}, actor, day):
                    succeeded += 1
            except Exception as exc:
                LOG.warning("Research source sync %s: %s", key[:8], type(exc).__name__)
            if job_id:
                store.update_job(job_id, progress=n, total=len(keys), message=f"已处理 {n}/{len(keys)} 份问卷")
        if job_id:
            store.update_job(job_id, state="done", progress=len(keys), total=len(keys),
                             message=f"已更新 {succeeded} 份问卷，{len(keys)-succeeded} 份未更新")
    except Exception:
        if not job_id:
            raise
        store.update_job(job_id, state="failed", message="同步中断，已保留上次成功的数据")
