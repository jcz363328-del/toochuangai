"""Periodic progress capture and durable Feishu reminders. No network calls during imports or tests."""

import threading
import time
import uuid
from urllib.parse import urlsplit

import requests

from core.permissions.shop_departments import _contacts
from department_permissions import permission_manager
from secret_settings import env

from .research_departments import IDS, TEAM
from .research_feishu import API, FeishuResearchReader
from .research_workbench import pack, set_progress, table_id, transaction


_DUE = """(notice_status='pending' OR (notice_status IN ('failed','sending')
           AND notice_at<DATEADD(minute,-5,SYSUTCDATETIME())))"""


def recipients(token):
    team = IDS[TEAM]
    users = set()
    for row in _contacts(token, "users", department_id=team):
        status = row.get("status") or {}
        if team not in (row.get("department_ids") or []) or not status.get("is_activated"):
            continue
        if any(status.get(key) for key in ("is_resigned", "is_exited", "is_frozen", "is_unjoin", "is_deleted")):
            continue
        uid = row.get("open_id")
        if not uid or not uid.startswith("ou_"):
            raise ValueError("无法确认部门收件人")
        users.add(uid)
    if not users:
        raise ValueError("未找到有效的部门成员")
    return sorted(users)


def notice_text(row):
    pid = row["id"]
    url = env("RESEARCH_WORKBENCH_URL").strip()
    parsed = urlsplit(url)
    if (parsed.scheme == "https" and parsed.hostname and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            and not (parsed.query or parsed.fragment or parsed.username or parsed.password)):
        instruction = f"打开项目接单 {url}?study={pid}"
    else:
        instruction = "请打开图创 AI → 用研智能体 → 调研看板，搜索上方编号接单。"
    return f"新调研待接单 · {pid[:8].upper()}\n{row['department']} · {row['kind']}\n{instruction}"


def notify(pid):
    # Persist the claim before network I/O. The timestamp fences off expired workers.
    with transaction() as db:
        row = db.one(f"""UPDATE dbo.research_projects SET notice_status='sending',notice_at=SYSUTCDATETIME()
                      OUTPUT inserted.id,inserted.department,inserted.kind,inserted.notice_at
                      WHERE id=%s AND {_DUE}""", pid)
        if not row:
            return
        sent = {r["delivery_key"] for r in db.all(
            "SELECT delivery_key FROM dbo.research_notice_receipts WHERE project_id=%s", pid)}
    status = "failed"
    try:
        token = permission_manager.get_access_token()
        users = recipients(token)
        content = pack({"text": notice_text(row)})
        failed = 0
        for uid in users:
            key = uuid.uuid5(uuid.NAMESPACE_URL, f"research-notice/{pid}/{uid}").hex
            if key in sent:
                continue
            try:
                response = requests.post(
                    API + "/im/v1/messages", params={"receive_id_type": "open_id"},
                    json={"receive_id": uid, "msg_type": "text", "uuid": key, "content": content},
                    headers={"Authorization": "Bearer " + token}, timeout=(5, 12),
                )
                if not response.ok or response.json().get("code") != 0:
                    failed += 1
                    continue
            except (requests.RequestException, ValueError, AttributeError):
                failed += 1
                continue
            with transaction() as db:
                db.run("INSERT dbo.research_notice_receipts(project_id, delivery_key) VALUES (%s,%s)", pid, key)
        if failed:
            raise RuntimeError("部分飞书通知待重试")
        status = "sent"
    finally:
        with transaction() as db:
            db.run("""UPDATE dbo.research_projects SET notice_status=%s,notice_at=SYSUTCDATETIME()
                      WHERE id=%s AND notice_status='sending' AND notice_at=%s""", status, pid, row["notice_at"])


def deliver_pending(app):
    with transaction() as db:
        items = db.all(f"SELECT TOP (20) id FROM dbo.research_projects WHERE {_DUE} ORDER BY created_at")
    for item in items:
        try:
            notify(item["id"])
        except Exception as exc:
            app.logger.warning("Research notification pending retry (%s)", type(exc).__name__)
    return len(items)


def install_notices(app):
    """Start after WSGI fork. A committed submission also wakes the worker immediately."""
    wake = app.extensions["research_notice_wake"] = threading.Event()
    lock = threading.Lock()
    thread = None

    def worker():
        while True:
            wake.clear()
            try:
                with app.app_context():
                    count = deliver_pending(app)
            except Exception as exc:
                count = 0
                app.logger.warning("Research notice poll failed (%s)", type(exc).__name__)
            wake.wait(5 if count == 20 else 60)

    @app.before_request
    def ensure_research_notifier():
        nonlocal thread
        if (app.testing or app.config.get("RESEARCH_KNOWLEDGE_PATH")
                or "research_workbench_db" in app.extensions):
            return
        if thread is None or not thread.is_alive():
            with lock:
                if thread is None or not thread.is_alive():
                    thread = threading.Thread(target=worker, name="research-notices", daemon=True)
                    try:
                        thread.start()
                    except RuntimeError:
                        thread = None
                        app.logger.error("Research notice worker could not start, will retry on next request")
                    else:
                        app.logger.info("Research notice worker started")


def sync(row, reader):
    url = row["source_url"]
    try:
        table = table_id(url)
        kind, token, _ = reader.resolve(url)
        if kind not in ("base", "bitable"):
            raise ValueError
        count = reader.get(f"/bitable/v1/apps/{token}/tables/{table}/records", {"page_size": 1})["total"]
        if not isinstance(count, int) or count < 0:
            raise ValueError
    except Exception:
        count = None
    with transaction() as db:
        p = db.one(
            """SELECT id,source_url,received_count,valid_count FROM dbo.research_projects WITH (UPDLOCK)
                   WHERE id=%s AND status='active' AND source_url=%s AND NOT EXISTS
                   (SELECT 1 FROM dbo.research_progress WHERE project_id=%s AND event_type IN ('sync','sync_error')
                    AND recorded_at>DATEADD(minute,-30,SYSUTCDATETIME()))""",
            row["id"],
            url,
            row["id"],
        )
        if p:
            if count is None or count < p["valid_count"]:
                set_progress(
                    db,
                    p,
                    "scheduler",
                    "sync_error",
                    p["received_count"],
                    p["valid_count"],
                    "未取得有效回收量，请核对权限与有效数",
                )
            else:
                set_progress(
                    db, p, "scheduler", "sync", count, p["valid_count"], "飞书回收总数，有效数沿用人工核定"
                )


def tick(app):
    with transaction() as db:
        targets = db.all("""SELECT id,source_url FROM dbo.research_projects p WHERE status='active'
               AND source_url<>N'' AND NOT EXISTS(SELECT 1 FROM dbo.research_progress r
               WHERE r.project_id=p.id AND r.event_type IN ('sync','sync_error')
               AND r.recorded_at>DATEADD(minute,-30,SYSUTCDATETIME()))""")
    reader = FeishuResearchReader(permission_manager.get_access_token)
    for item in targets:
        try:
            sync(item, reader)
        except Exception as exc:
            app.logger.warning("Research scheduled operation failed: %s", type(exc).__name__)


def start(app):
    def worker():
        while True:
            try:
                with app.app_context():
                    tick(app)
            except Exception as exc:
                app.logger.warning("Research workbench poll failed: %s", type(exc).__name__)
            time.sleep(60)

    threading.Thread(target=worker, name="research-workbench-jobs", daemon=True).start()
