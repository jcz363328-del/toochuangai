"""Feishu returns open department IDs, sometimes alongside a structured status."""
from io import BytesIO
from unittest.mock import patch

import pytest

from test_research_agent import web_client  # noqa: F401
from Department.流程与AI部 import research_agent as routes, research_departments as org
from Department.流程与AI部.research_workbench import Actor


def department(name):
    return next(key for key, value in org.ROOTS.items() if value == name)


def member(key, name, parent="0"):
    return {"open_department_id": key, "name": name, "parent_department_id": parent,
            "status": {"is_deleted": False}}


@pytest.mark.parametrize("label,official,full", [
    ("彩妆事业部", "彩妆品类事业部", True), ("睫毛事业部", "睫毛品类事业部", False),
    ("新品类拓展部", "新业务拓展部", True), ("新业务拓展部", "新业务拓展部", True),
    ("TK运营部", "TK运营部", False), ("亚马逊运营部", "亚马逊运营部", False),
    ("沃尔玛运营部", "沃尔玛运营部", False), ("独立站运营部", "独立站运营部", False),
    ("内容工厂", "内容生产工厂", False), ("供应链", "供应链中心", False),
    ("品牌中心", "品牌中心", True), ("董事会", "董事会", True),
    ("财经", "财经管理部", True), ("人力", "人力资源与行政部", True), ("流程与AI", "流程与AI部", True),
])
def test_bound_roots(label, official, full):
    assert org.canonical(label) == official
    key = department(official)
    with patch.object(org.permission_manager, "get_department_info", side_effect=AssertionError):
        profile = org.resolve([member(key, "旧名称")])
    assert profile.workbench == {official: key}
    assert {key, official} <= profile.library_keys
    actor = Actor("member", profile.workbench)
    assert actor.full is full
    assert actor.sees("彩妆品类事业部") is full
    assert actor.sees("新业务拓展部") is full
    assert actor.sees("睫毛品类事业部")


def test_same_child_names_and_cached_rows_are_resolved_by_id(monkeypatch):
    lash = member("od-lash", "产品开发部", department("睫毛品类事业部"))
    new = member("od-new", "产品开发部", department("新业务拓展部"))
    monkeypatch.setattr(org.permission_manager, "get_department_info", {"od-lash": lash}.get)
    viewer = org.resolve([member("od-design", "设计组", "od-lash")])
    assert viewer.workbench == {"睫毛品类事业部": "od-design"}
    assert "od-lash" in viewer.library_keys and "od-new" not in viewer.library_keys
    other = org.resolve([new])
    assert other.workbench == {"新业务拓展部": "od-new"}
    assert "od-lash" not in other.library_keys
    both = org.resolve([{"department_id": "od-lash", "name": "产品开发部", "status": "active"}, new])
    assert both.workbench == {"睫毛品类事业部": "od-lash", "新业务拓展部": "od-new"}


def test_brand_membership_does_not_imply_team_access():
    brand = department("品牌中心")
    team = org.resolve([member(department(org.TEAM), org.TEAM, brand)])
    assert set(team.workbench) == {org.TEAM}
    assert team.primary_department == org.TEAM
    assert {brand, "品牌中心", org.TEAM} <= team.library_keys
    studio = org.resolve([member("od-studio", "摄影部", brand)])
    assert org.TEAM not in studio.library_keys
    assert not Actor("studio", studio.workbench).operator


def test_deleted_unknown_and_session_rows_cannot_claim_a_named_root():
    ai = department(org.AI)
    rows = [dict(member(ai, org.AI), status={"is_deleted": True}),
            dict(member(ai, org.AI), source="session_fallback"),
            dict(member(ai, org.AI), status="unmapped"),
            member("od-unlisted", org.AI), member("od-offline", "线下运营部")]
    result = org.resolve(rows)
    assert not result.workbench
    assert result.primary_department == ""
    assert ai not in result.library_keys and org.AI not in result.library_keys
    assert "线下运营部" not in org.LIMITED


def test_live_picker_and_department_only_policy(web_client, monkeypatch):
    prefix = "/api/ai/user-research/access"
    monkeypatch.setattr(routes.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    monkeypatch.setattr("core.permissions.shop_departments.choices", lambda: [
        {"id": key, "path": name} for key, name in org.ROOTS.items()
    ] + [{"id": "od-one", "path": "睫毛品类事业部 / 产品开发部"}])
    choices = web_client.get(prefix + "/departments").json["departments"]
    assert {d["path"] for d in choices if "渠道" in d["aliases"]} == org.CHANNELS
    assert {d["name"] for d in choices} == set(org.IDS)
    assert {d["name"] for d in choices if d["can_submit"]} == org.SUBMITTERS
    assert [d["name"] for d in choices if d["level"] == "NONE"] == ["总经办"]
    web_client.application.extensions.pop("research_access_identity")
    current = [member("od-one", "产品开发部", department("睫毛品类事业部"))]
    monkeypatch.setattr(org.permission_manager, "_permission_context", lambda uid: {"user_departments": current})
    assert web_client.get(prefix + "/me").json["access"]["group"] == "SHARED"
    current[:] = [member("od-two", "产品开发部", department("新业务拓展部"))]
    assert web_client.get(prefix + "/me").json["access"]["group"] == "FULL"
    assert web_client.get(prefix + "/departments").status_code == 403
    current[:] = [member("od-d02fe48ba9d23ce63099a7bfb7fae02e", "总经办")]
    profile = web_client.get(prefix + "/me").json["access"]
    assert profile["group"] == "NONE" and profile["can_submit"]
    assert web_client.post("/api/ai/user-research/analyze", json={"question": "调研情况"},
                           headers={"X-Research-CSRF": web_client.csrf_token}).status_code == 403


def test_future_catalog_updates_keep_or_restrict_verified_ownership(web_client):
    from Department.流程与AI部.research_feishu import catalog_owner
    with web_client.application.app_context():
        knowledge = routes.store()
        policy = routes.ResearchAccess(knowledge)
        key = knowledge.save(title="新增问卷", url="https://a.feishu.cn/docx/new", content="调查正文", origin="catalog:test")
        identity = {"user_id": "test", "department_names": ["供应链中心"]}
        def shared():
            return routes.ScopedResearchStore(knowledge, policy.principal(identity), policy).can_read(key)
        def sync(fields):
            policy.sync_groups([{"source_id": key, "project_group": "COMMON", **catalog_owner(fields)}])
        assert not shared()
        sync({"需求方": "同名人员"})
        assert not shared()
        policy.assign(key, "内容生产工厂", "admin")
        sync({"需求方": "同名人员"})
        assert shared()
        sync({"提报部门": "新品类拓展部", "需求方": "TK"})
        assert not shared()
        sync({"提报部门": "睫毛事业部"})
        assert not shared()  # An automatic change cannot declassify old versions.
        policy.assign(key, "睫毛品类事业部", "admin")
        assert shared()
        sync({"归属部门": [member("od-child", "产品开发部", department("新业务拓展部"))]})
        assert not shared()


def test_import_uses_feishu_primary_department_before_sorted_or_submit_departments(web_client, monkeypatch):
    prefix = "/api/ai/user-research/"
    web_client.application.extensions.pop("research_access_identity")
    manager = org.permission_manager
    monkeypatch.setattr(manager, "check_user_permission", lambda *args: (True, "qa"))
    monkeypatch.setattr(manager, "_user_departments_cache", {})
    monkeypatch.setattr(manager, "get_access_token", lambda: "test")
    brand, team = department("品牌中心"), department(org.TEAM)
    user = {"department_ids": [brand, team], "orders": [{"department_id": team, "is_primary_dept": True}]}
    directory = {brand: member(brand, "品牌中心"), team: member(team, org.TEAM, brand)}
    with patch.object(manager, "_feishu_request") as request, \
         patch.object(manager, "get_department_info", side_effect=directory.get):
        request.return_value.json.return_value = {"code": 0, "data": {"user": user}}
        access = web_client.get(prefix + "access/me").json["access"]
        assert access["department_names"] == ["品牌中心", org.TEAM]
        assert access["primary_department"] == org.TEAM
        data = {"url": "https://a.feishu.cn/docx/primary", "title": "直属部门", "content": "问卷结果"}
        response = web_client.post(prefix + "import", json=data, headers={"X-Research-CSRF": web_client.csrf_token})
        assert response.status_code == 201
        assert web_client.get(prefix + "library").json["sources"][0]["departments"] == [org.TEAM]


def test_import_department_follows_nearest_mapped_parent_without_guessing():
    child = member("od-child", "研究小组", department(org.AI))
    other = member(department("品牌中心"), "品牌中心")
    assert org.resolve([child, other]).primary_department == org.AI
    assert org.resolve([other, dict(child, is_primary_dept=True)]).primary_department == org.AI
    assert org.resolve([other, dict(member("od-missing", "未知部门"), is_primary_dept=True)]).primary_department == ""


def test_admin_import_ignores_department_even_on_replacement(web_client, monkeypatch):
    prefix = "/api/ai/user-research/"
    monkeypatch.setattr(org.permission_manager, "check_user_permission", lambda *args: (True, "qa"))
    names = ["流程与AI部"]
    web_client.application.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": names}
    headers = {"X-Research-CSRF": web_client.csrf_token}
    data = {"url": "https://a.feishu.cn/docx/manual", "title": "手动导入", "kind": "调研", "content": "问卷结果"}
    for owner in ["亚马逊运营部", "新业务拓展部", "", None]:
        response = web_client.post(prefix + "import", json={**data, "department": owner}, headers=headers)
        assert response.status_code == 201
        assert web_client.get(prefix + "library").json["sources"][0]["departments"] == ["流程与AI部"]


def test_viewer_can_upload_without_submit_or_management_grants(web_client, monkeypatch):
    prefix = "/api/ai/user-research/"
    monkeypatch.setattr(org.permission_manager, "check_user_permission", lambda uid, key: (key == "user_research", "qa"))
    web_client.application.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": [org.TEAM]}
    profile = web_client.get(prefix + "access/me").json
    assert profile["access"]["can_import_sources"] and not profile["access"]["can_submit"]
    assert not profile["can_admin_access"]
    headers = {"X-Research-CSRF": web_client.csrf_token}
    data = {"url": "https://a.feishu.cn/docx/upload", "title": "文件上传", "kind": "调研", "department": "品牌中心"}
    assert web_client.post(prefix + "import", json=data).status_code == 403
    response = web_client.post(prefix + "import", headers=headers,
                               data={**data, "file": (BytesIO("问卷内容".encode()), "survey.txt")})
    assert response.status_code == 201
    key = response.json["source_id"]
    with web_client.application.app_context():
        store = routes.store()
        assert routes.ResearchAccess(store).source_groups()[key]["department"] == org.TEAM
        assert store.snapshot(key)["content"] == "问卷内容"
    assert web_client.delete(prefix + "sources/" + key, headers=headers).status_code == 403


def test_viewer_cannot_replace_an_inaccessible_source(web_client, monkeypatch):
    prefix = "/api/ai/user-research/"
    monkeypatch.setattr(org.permission_manager, "check_user_permission", lambda uid, key: (key == "user_research", "qa"))
    web_client.application.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": ["TK运营部"]}
    url = "https://a.feishu.cn/docx/hidden"
    with web_client.application.app_context():
        store = routes.store()
        key = store.save(title="原文", url=url, kind="调研", content="原有内容", ownership=("新业务拓展部", "admin"))
    assert not web_client.get(prefix + "library").json["sources"]
    response = web_client.post(prefix + "import", headers={"X-Research-CSRF": web_client.csrf_token},
                               json={"title": "新资料", "url": url, "content": "替换", "department": "TK运营部"})
    assert response.status_code == 409
    assert store.snapshot(key)["content"] == "原有内容"
    assert routes.ResearchAccess(store).source_groups()[key]["department"] == "新业务拓展部"


def test_viewer_feishu_link_uses_personal_read_permissions(web_client, monkeypatch):
    monkeypatch.setattr(org.permission_manager, "check_user_permission", lambda uid, key: (key == "user_research", "qa"))
    web_client.application.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": ["TK运营部"]}
    headers = {"X-Research-CSRF": web_client.csrf_token}
    path = "/api/ai/user-research/import"
    data = {"title": "飞书问卷", "mode": "feishu", "url": "https://example.feishu.cn/base/Demo", "kind": "调研"}
    with patch.object(routes, "reader") as app_reader, patch.object(routes, "FeishuResearchReader") as personal:
        assert web_client.post(path, headers=headers, json=data).status_code == 400
        web_client.application.extensions["research_user_token"] = lambda: "test-user-token"
        personal.return_value.read_survey.return_value = ("问卷结果", {
            "format": "bitable", "survey_table": "tbl1", "tables": [{"name": "问卷", "records": 1}]})
        response = web_client.post(path, headers=headers, json=data)
        assert response.status_code == 201
        assert personal.call_args.args[0]() == "test-user-token"
        app_reader.assert_not_called()
    with web_client.application.app_context():
        assert not routes.studies.source_targets(routes.store())
