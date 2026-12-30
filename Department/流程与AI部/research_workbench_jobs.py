"""Periodic progress capture and durable Feishu reminders. No network calls during imports or tests."""

import threading
from datetime import datetime, timezone
import uuid
from urllib.parse import urlsplit

import requests

from core.permissions.shop_departments import _contacts
from department_permissions import permission_manager
from secret_settings import env

from .research_departments import IDS, TEAM
from .research_feishu import API
from .research_studies import change_project, due_day, run_sources
from .research_workbench import pack, transaction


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


def tick(app, clock=None):
    from .research_agent import reader, store

    day = due_day(clock or datetime.now(timezone.utc))
    if not day:
        return None
    knowledge, feishu = store(), reader()
    run_sources(knowledge, feishu, day=day)
    with transaction() as db:
        targets = db.all("""SELECT id FROM dbo.research_projects WHERE status='active'
                            AND kind=N'问卷' AND source_url<>N''""")
    for target in targets:
        try:
            change_project(knowledge, feishu, target["id"], {"event": "sync"}, day=day)
        except Exception as exc:
            app.logger.warning("Research project sync %s: %s", target["id"][:8], type(exc).__name__)
    return day


def start(app):
    """Dedicated switch. Do not turn on unrelated notifications for daily research sync."""
    if app.testing or env("RESEARCH_DAILY_SYNC", "1") != "1" or app.extensions.get("research_daily_worker"):
        return
    shutdown = threading.Event()

    def worker():
        completed = None
        while not shutdown.is_set():
            clock = datetime.now(timezone.utc)
            day = due_day(clock)
            if day and day != completed:
                try:
                    with app.app_context():
                        completed = tick(app, clock)
                except Exception as exc:
                    app.logger.warning("Research daily refresh failed: %s", type(exc).__name__)
                    shutdown.wait(300)
                    continue
            shutdown.wait(60 - datetime.now(timezone.utc).second)

    thread = threading.Thread(target=worker, name="research-daily", daemon=True)
    app.extensions["research_daily_worker"] = thread
    app.extensions["research_daily_stop"] = shutdown
    thread.start()
