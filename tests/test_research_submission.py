"""Research submissions and delivery, isolated from real Feishu messaging."""
import os
from unittest.mock import Mock, patch

import pytest
import requests
from flask import Flask

from test_research_agent import web_client  # noqa: F401
from test_research_workbench import isolated, wb
from Department.流程与AI部 import research_agent as routes, research_departments as org, research_workbench_jobs as jobs

SQL = pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
PREFIX = "/api/ai/user-research/workbench/"


def test_submission_roots_are_independent_of_read_and_management(monkeypatch):
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "0")
    allowed = {"彩妆品类事业部", "睫毛品类事业部", "新业务拓展部", "内容生产工厂", "TK运营部", "亚马逊运营部",
               "沃尔玛运营部", "独立站运营部", "品牌中心", "供应链中心", "总经办", "董事会", "财经管理部", "人力资源与行政部", "流程与AI部"}
    assert allowed == org.SUBMITTERS
    for name, key in org.IDS.items():
        who = wb.Actor("member", {name: key})
        assert who.submit_departments == ([name] if name in allowed else [])
        assert who.can_view == (name != "总经办")
    brand = {"品牌中心": org.IDS["品牌中心"]}
    assert not wb.Actor("user", brand, preview=True).submit_departments
    assert not wb.Actor("dev_admin_user_001", brand, admin=True).submit_departments
    assert not wb.Actor("user", {"品牌中心": "legacy"}).submit_departments
    child = org.resolve([{"open_department_id": "od-child", "parent_department_id": org.IDS["TK运营部"]}])
    assert wb.Actor("user", child.workbench).submit_departments == ["TK运营部"]


@SQL
def test_local_admin_submit_preserves_department_and_creator(web_client, monkeypatch):
    client = web_client
    app = client.application
    uid = "dev_admin_user_001"
    app.config["LOCAL_SUPERADMIN_LOOPBACK_BOUND"] = True
    monkeypatch.setenv("TC_CONTAINER_MODE", "0")
    monkeypatch.setenv("TC_LOCAL_SUPERADMIN", "1")
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "1")
    monkeypatch.setattr(wb.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    app.extensions["research_access_identity"] = lambda user: {"user_id": user, "department_names": ["总经办"]}
    wake = app.extensions["research_notice_wake"] = Mock()
    with client.session_transaction() as sess:
        sess["feishu_user_id"] = uid
    with app.app_context():
        headers = {"X-Research-CSRF": routes.csrf_signer().dumps(uid)}
    form = dict(title="本地提报验证", details="测试使用场景", kind="深访", target_count=2,
                budget="0", request_id="local-only", department="彩妆品类事业部", new_research=True)

    with isolated() as factory:
        app.extensions["research_workbench_db"] = factory
        profile = client.get("/api/ai/user-research/access/me").json
        assert profile["can_admin_access"] and profile["access"]["can_submit"]
        overview = client.get(PREFIX + "overview").json
        assert set(overview["submit_departments"]) == org.SUBMITTERS
        assert overview["departments"] == ["总经办"]
        assert all(overview[k] for k in ("local_full_access", "full", "workbench_admin", "operator",
                                        "can_read_private", "can_view_portraits", "can_import_users", "can_add_tags"))
        assert client.post(PREFIX + "submit", headers=headers, json=dict(form, department=org.TEAM)).status_code == 403
        wake.set.assert_not_called()
        result = client.post(PREFIX + "submit", headers=headers, json=form)
        assert result.status_code == 200 and not result.json["duplicate"]
        wake.set.assert_called_once()
        with factory() as db:
            row = db.one("SELECT department,department_id,created_by,notice_status FROM dbo.research_projects")
            assert row == dict(department=form["department"], department_id=org.IDS[form["department"]],
                               created_by=uid, notice_status="pending")
        assert client.post(PREFIX + "submit", headers=headers, json=form).json["duplicate"]
        monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "0")
        assert client.post(PREFIX + "submit", headers=headers, json=form).status_code == 403
        monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "1")
        for key in ("permission_debug_user_open_id", "local_dev_identity_override"):
            with client.session_transaction() as sess:
                sess[key] = "other"
            assert client.post(PREFIX + "submit", headers=headers, json=form).status_code == 403
            with client.session_transaction() as sess:
                sess.pop(key)
        wake.set.assert_called_once()


def member(uid, team=org.TEAM, **flags):
    return dict(open_id=uid, department_ids=[org.IDS[team]], status={"is_activated": True, **flags})


def test_contacts_are_active_distinct_and_direct(monkeypatch):
    contacts = Mock(return_value=[
        member("ou_a"), member("ou_a"), member("ou_b", "品牌中心"), member("ou_c", is_resigned=True),
        member("ou_d", is_activated=False), member("ou_e", is_frozen=True), member("ou_f", is_exited=True),
        member("ou_g", is_unjoin=True), member("ou_h")])
    monkeypatch.setattr(jobs, "_contacts", contacts)
    assert jobs.recipients("token") == ["ou_a", "ou_h"]
    contacts.assert_called_once_with("token", "users", department_id=org.IDS[org.TEAM])
    contacts.return_value = []
    with pytest.raises(ValueError):
        jobs.recipients("token")


def test_notification_only_has_workbench_coordinates(monkeypatch):
    row = dict(id="a" * 32, department="品牌中心", kind="问卷", title="私密标题", details="私密需求")
    monkeypatch.setattr(jobs, "env", lambda key: "http://localhost:8000/")
    text = jobs.notice_text(row)
    assert "localhost" not in text and "私密" not in text and "AAAAAAAA" in text
    monkeypatch.setattr(jobs, "env", lambda key: "https://ai.example.test/ai/user-research")
    assert jobs.notice_text(row).endswith("?study=" + row["id"])


@SQL
def test_request_gate_and_private_receipt(web_client, monkeypatch):
    client, app = web_client, web_client.application
    names = []
    monkeypatch.setattr(wb.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": names}
    wake = app.extensions["research_notice_wake"] = Mock()
    headers = {"X-Research-CSRF": client.csrf_token}
    form = dict(department="总经办", kind="深访", title="样例需求", details="日常上妆场景", budget=0,
                target_count=2, request_id="first")

    def submit(**updates):
        return client.post(PREFIX + "submit", json={**form, **updates}, headers=headers)

    with isolated() as factory:
        app.extensions["research_workbench_db"] = factory
        for name in (org.TEAM, "线下运营部", "其他"):
            names[:] = [name]
            assert submit(department=name).status_code == 403
            assert submit().status_code == 403
        names[:] = ["总经办"]
        assert submit(department="品牌中心").status_code == 403
        assert submit(kind="问卷").status_code == 400
        wake.set.assert_not_called()
        result = submit().json
        assert result["id"] and not result["decision"]
        assert submit().json == {"id": result["id"], "duplicate": True}
        wake.set.assert_called_once()
        overview = client.get(PREFIX + "overview").json
        assert not overview["can_view"] and not overview["projects"] and not overview["tags"]
        assert overview["submit_departments"] == ["总经办"]
        for action in ("people", "assess", "similar", "progress", "import-results"):
            assert client.post(PREFIX + action, json=form, headers=headers).status_code == 403
        for action in ("project", "notice", "person", "file", "pending", "candidates"):
            assert client.get(PREFIX + action, query_string={"id": result["id"]}).status_code == 403
        names[:] = [org.TEAM]
        team = client.get(PREFIX + "overview").json
        assert not team["submit_departments"] and team["operator"]
        assert [p["id"] for p in team["projects"]] == [result["id"]]
        assert client.get(PREFIX + "notice", query_string={"id": result["id"]}).json == {"notice_status": "pending"}
        names[:] = [org.TEAM, "品牌中心", "董事会"]
        assert client.get(PREFIX + "overview").json["submit_departments"] == ["品牌中心", "董事会"]
        assert submit(department=org.TEAM).status_code == 403
        sufficient = {"status": "sufficient"}
        monkeypatch.setattr("Department.流程与AI部.research_insights.intake", lambda *args: sufficient)
        assert submit(department="品牌中心", request_id="second").json["resolved"]
        wake.set.assert_called_once()
        assert submit(department="品牌中心", request_id="second", new_research=True).json["id"]
        assert wake.set.call_count == 2
        names[:] = ["董事会"]
        board = client.get(PREFIX + "overview").json
        assert board["full"] and board["submit_departments"] == ["董事会"]
        assert not board["operator"] and not board["workbench_admin"]
        assert submit(department="品牌中心", request_id="board").status_code == 403
        created = submit(department="董事会", request_id="board", new_research=True).json
        assert not created["duplicate"] and wake.set.call_count == 3
        names[:] = [org.TEAM]
        projects = client.get(PREFIX + "overview").json["projects"]
        project = next(p for p in projects if p["id"] == created["id"])
        assert project["department"] == "董事会" and project["notice_status"] == "pending"


@SQL
def test_recover_stale_and_partial_delivery_without_duplicates(web_client, monkeypatch):
    app = web_client.application
    monkeypatch.setattr(jobs.permission_manager, "get_access_token", lambda: "fake")
    contacts = Mock(return_value=[])
    monkeypatch.setattr(jobs, "_contacts", contacts)
    attempts = []

    def send(url, *, params, json, **kwargs):
        assert params == {"receive_id_type": "open_id"}
        attempts.append((json["receive_id"], json["uuid"]))
        if len(attempts) == 1:
            raise requests.Timeout
        code = 100 if len(attempts) == 3 else 0
        return Mock(ok=True, json=lambda: {"code": code})

    monkeypatch.setattr(jobs.requests, "post", send)
    with app.app_context(), isolated() as factory:
        app.extensions["research_workbench_db"] = factory
        with factory() as db:
            actor = wb.Actor("u", {"总经办": org.IDS["总经办"]})
            pid = wb.submit(db, actor, dict(department="总经办", kind="深访", title="待验证", details="样例",
                            budget=0, target_count=5, request_id="report"), None)["id"]

        def state():
            with factory() as db:
                return db.one("SELECT notice_status FROM dbo.research_projects")["notice_status"]

        def expire(status):
            with factory() as db:
                db.run("UPDATE dbo.research_projects SET notice_status=%s,notice_at=DATEADD(minute,-6,SYSUTCDATETIME())", status)

        assert jobs.deliver_pending(app) == 1
        assert state() == "failed" and attempts == []
        contacts.return_value = [member("ou_a"), member("ou_b"), member("ou_c")]
        assert jobs.deliver_pending(app) == 0
        expire("sending")
        assert jobs.deliver_pending(app) == 1
        assert state() == "failed" and [x[0] for x in attempts] == ["ou_a", "ou_b", "ou_c"]
        assert not jobs.deliver_pending(app)
        expire("failed")
        assert jobs.deliver_pending(app) == 1
        assert state() == "sent"
        jobs.notify(pid)
        assert attempts[3:] == [attempts[0], attempts[2]]
        assert len({x[1] for x in attempts}) == 3
        with factory() as db:
            assert db.one("SELECT COUNT(*) n FROM dbo.research_notice_receipts")["n"] == 3

def test_notification_worker_starts_once_on_first_request(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setenv("TC_BACKGROUND_JOBS", "0")
    jobs.install_notices(app)
    client = app.test_client()
    with patch.object(jobs.threading, "Thread") as thread:
        app.testing = True
        client.get("/")
        thread.assert_not_called()
        app.testing = False
        client.get("/")
        client.get("/")
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()
        assert thread.call_args.kwargs["name"] == "research-notices"
