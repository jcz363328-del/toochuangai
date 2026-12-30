"""Manual research grants must apply to API reads, not just the settings UI."""
import os
from unittest.mock import Mock

import pytest
from flask import session

from test_research_agent import web_client
from test_research_access import add_groups
from Department.流程与AI部 import research_agent as routes, research_controls as controls
from Department.流程与AI部 import research_departments as org, research_workbench as wb, research_people as people

PREFIX = "/api/ai/user-research/"
ACCESS = PREFIX + "access/"
LASH = "睫毛品类事业部"
COSMETICS = "彩妆品类事业部"
READER = "ou_reader"


@pytest.fixture
def console(web_client, monkeypatch):
    app = web_client.application
    with app.app_context():
        policy = add_groups(routes.store())
    monkeypatch.setattr(routes.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    monkeypatch.setattr(org, "directory_choices", lambda: [])
    monkeypatch.setattr(routes, "lookup_people", lambda uid: [
        {"user_id": READER, "name": "测试成员"}] if uid == READER else [])
    monkeypatch.setattr(controls, "default_readers", lambda: ({READER: {"name": "测试成员", "basis": "主站个人授权"}}, []))
    app.extensions["research_access_identity"] = lambda uid: {
        "user_id": uid, "department_names": [LASH] if uid == READER else [org.AI]}

    def save(version, action, status=200, **kw):
        res = web_client.patch(ACCESS + "controls", json=dict(version=version, action=action, **kw),
                               headers={"X-Research-CSRF": web_client.csrf_token})
        assert res.status_code == status, res.json
        if status == 200:
            assert res.json["version"] == version + 1
        return res.json
    return web_client, policy, save


def test_department_effective_scope_and_submission(console):
    client, policy, save = console
    row = next(r for r in client.get(ACCESS + "departments").json["departments"] if r["name"] == LASH)
    assert row["level"] == "SHARED" and row["can_submit"]
    data = dict(id=row["id"], level="CUSTOM", can_submit=False)
    save(0, "department", 400, **data, owners=[])
    save(0, "department", 400, **data, owners=[""])
    save(0, "department", **data, owners=[COSMETICS])
    save(0, "department", 409, **data, owners=["品牌中心"])
    assert policy.audit()[0]["before_value"]["level"] == "SHARED"
    assert policy.audit()[0]["after_value"]["owners"] == [COSMETICS]
    with client.application.test_request_context("/"):
        session["feishu_user_id"] = READER
        actor = wb.actor()
        assert actor.sees(COSMETICS) and not actor.submit_departments and not actor.sees(LASH)
        scoped = routes.scoped_store()
        assert [r["id"] for r in scoped.sources()] == ["LKK"]
        assert scoped.snapshot("COMMON") is None
        assert scoped.retrieve("胶水", source_ids=["COMMON"]) == []
        assert scoped.sanitize_answer({"access_sources": ["COMMON"]})["mode"] == "access_changed"
        assert not scoped.can_read("wb:shared:profiles")
        assert scoped.can_read("wb:" + controls.tier(*actor.scope) + ":profiles")
    level, owners = controls.scope([LASH, "TK运营部"], policy.controls())
    assert level == "CUSTOM" and COSMETICS in owners and LASH in owners and "新业务拓展部" not in owners
    save(1, "department", id=row["id"], level="NONE", can_submit=True)
    preview = client.get(ACCESS + "preview?user_id=" + READER).json
    assert preview["sources"] == [] and preview["access"]["can_submit"]
    assert preview["access"]["private_label"] == "无保密字段权限"
    save(2, "department", id=row["id"], level="FULL", can_submit=False)
    assert controls.scope([LASH], policy.controls())[0] == "FULL"


def test_reader_and_field_changes_are_checked_and_audited(console, monkeypatch):
    client, policy, save = console
    db = Mock()
    db.all.side_effect = lambda *args: [
        dict(code=k, label=k, is_private=k != "H", section_name="档案", options_json="[]", aliases_json="[]")
        for k in ("N", "F", "H")]
    monkeypatch.setattr(routes, "control_fields", lambda: people.dictionary(db))
    assert client.get(ACCESS + "readers").json["readers"][0]["mode"] == "default"
    save(0, "reader", 400, user_id="ou_unknown", mode="all")
    save(0, "reader", 400, user_id=READER, mode="selected", codes=["H"])
    save(0, "fields", 400, changes={"unknown": True})
    save(0, "fields", 400, changes={"F": False})
    save(0, "reader", user_id=READER, mode="selected", codes=["F"])
    with client.application.test_request_context("/"):
        session["feishu_user_id"] = READER
        actor = wb.actor()
        assert actor.sees_field("F", {"is_private": True}) and not actor.sees_field("N", {"is_private": True})
        assert not actor.can_read_private and not actor.operator
        assert not wb.Actor(READER, {LASH: "x"}, preview=True, rules=actor.rules).can_read_private_columns
    save(1, "fields", changes={"F": False, "H": True}, confirm_public=True)
    assert policy.controls()["readers"][READER]["codes"] == []
    assert {r["code"] for r in client.get(ACCESS + "privacy").json["fields"] if r["is_private"]} == {"N", "H"}
    save(2, "fields", changes={"F": True})
    assert not policy.controls()["readers"][READER]["codes"]
    save(3, "reader", user_id=READER, mode="none")
    assert client.get(ACCESS + "preview?user_id=" + READER).json["access"]["private_label"] == "无保密字段权限"
    save(4, "reader", user_id=READER, mode="all")
    assert client.get(ACCESS + "preview?user_id=" + READER).json["access"]["private_label"] == "全部保密字段"
    save(5, "reader", user_id=READER, mode="default")
    assert policy.controls()["readers"] == {}
    assert policy.audit()[0]["before_value"]["mode"] == "all"
    assert policy.audit()[0]["actor"] == "research-user"
    assert not controls.permits("wb:full:profiles", controls.tier("FULL", [], 2))


def test_management_and_csrf_are_required(console):
    client, policy, save = console
    assert client.patch(ACCESS + "controls", json={}).status_code == 403
    client.application.extensions["research_access_identity"] = lambda uid: {
        "user_id": uid, "department_names": ["董事会"]}
    for key in ("readers", "privacy", "departments"):
        assert client.get(ACCESS + key).status_code == 403
    for key in ("reader", "fields", "department"):
        save(0, key, 403)
    assert policy.controls() == controls.empty()


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
def test_selected_fields_across_directory_search_details_and_cache(console):
    from test_research_workbench import isolated
    client, _, save = console
    app = client.application
    base = PREFIX + "workbench/"
    with isolated() as factory:
        app.extensions["research_workbench_db"] = factory
        res = client.post(base + "save", headers={"X-Research-CSRF": client.csrf_token},
                          json={"fields": {"B": "RestrictedName", "C": "only_ig", "D": "only_tiktok", "H": "TestCountry"}})
        assert res.status_code == 200, res.json
        uid = res.json["id"]
        with app.app_context():
            token = routes.csrf_signer().dumps(READER)

        def search(**kw):
            response = client.post(base + "people", headers={"X-Research-CSRF": token},
                                   json={"columns": ["B", "C", "D", "H"], **kw})
            assert response.status_code == 200, response.json
            return response.json

        def login(name):
            with client.session_transaction() as state:
                state["feishu_user_id"] = name

        save(0, "reader", user_id=READER, mode="selected", codes=["D"])
        login(READER)
        page = search()
        assert page["rows"][0]["fields"] == {"D": "only_tiktok", "H": "TestCountry"}
        assert search(q="only_ig")["total"] == search(q="RestrictedName")["total"] == 0
        assert search(q="only_tiktok")["total"] == 1
        detail = client.get(base + "person?id=" + uid).json
        assert detail["accounts"] == [{"platform": "tiktok", "value": "only_tiktok"}]
        assert "history" not in detail and "B" not in detail["fields"]
        login("research-user")
        save(1, "fields", changes={"C": False, "H": True}, confirm_public=True)
        save(2, "reader", user_id=READER, mode="none")
        login(READER)
        fresh = search()
        assert fresh["directory_scope"] != page["directory_scope"]
        assert fresh["rows"][0]["fields"] == {"C": "only_ig"}
        assert search(q="TestCountry")["total"] == search(q="only_tiktok")["total"] == 0
        assert "H" not in fresh["dashboard"]["dimensions"]
        assert search(q="only_ig")["total"] == 1
