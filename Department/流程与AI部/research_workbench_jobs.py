"""Periodic progress capture and durable Feishu reminders. No network calls during imports or tests."""

import threading
import time

import requests

from department_permissions import permission_manager
from secret_settings import env

from .research_feishu import API, FeishuResearchReader
from .research_workbench import pack, set_progress, table_id, transaction


def notify(pid, chat_id):
    with transaction() as db:
        if (
            db.run(
                """UPDATE dbo.research_projects SET notice_status='sending',notice_at=SYSUTCDATETIME()
                WHERE id=%s AND (notice_status='pending' OR (notice_status IN ('failed','sending')
                AND notice_at<DATEADD(minute,-5,SYSUTCDATETIME())))""",
                pid,
            )
            != 1
        ):
            return
    status = "failed"
    try:
        url = env("RESEARCH_WORKBENCH_URL", "/ai/user-research")
        body = {
            "receive_id": chat_id,
            "msg_type": "text",
            "uuid": pid,
            "content": pack(
                {"text": f"新调研待接单 · {pid[:8]}\n请登录用户洞察工作台查看 {url}?study={pid}"}
            ),
        }
        response = requests.post(
            API + "/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            json=body,
            headers={"Authorization": "Bearer " + permission_manager.get_access_token()},
            timeout=(5, 12),
        )
        if response.ok and response.json().get("code") == 0:
            status = "sent"
    finally:
        with transaction() as db:
            db.run(
                """UPDATE dbo.research_projects SET notice_status=%s,notice_at=SYSUTCDATETIME()
                       WHERE id=%s AND notice_status='sending'""",
                status,
                pid,
            )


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
    chat = env("RESEARCH_NOTICE_CHAT_ID")
    with transaction() as db:
        notices = (
            db.all("""SELECT TOP (20) id FROM dbo.research_projects
               WHERE notice_status='pending' OR (notice_status IN ('failed','sending')
               AND notice_at<DATEADD(minute,-5,SYSUTCDATETIME())) ORDER BY created_at""")
            if chat
            else []
        )
        targets = db.all("""SELECT id,source_url FROM dbo.research_projects p WHERE status='active'
               AND source_url<>N'' AND NOT EXISTS(SELECT 1 FROM dbo.research_progress r
               WHERE r.project_id=p.id AND r.event_type IN ('sync','sync_error')
               AND r.recorded_at>DATEADD(minute,-30,SYSUTCDATETIME()))""")
    reader = FeishuResearchReader(permission_manager.get_access_token)
    for records, fn in (
        (notices, lambda row: notify(row["id"], chat)),
        (targets, lambda row: sync(row, reader)),
    ):
        for item in records:
            try:
                fn(item)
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
