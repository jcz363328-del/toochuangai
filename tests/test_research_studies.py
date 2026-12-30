"""Use disposable stores and fixture HTTP data only."""
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest

from test_research_agent import knowledge, web_client  # noqa: F401
from Department.流程与AI部 import research_agent as routes, research_studies as studies
from Department.流程与AI部.research_feishu import FeishuResearchReader, SourceError
from Department.流程与AI部.research_knowledge import DEFAULT_CATALOG
from Department.流程与AI部.research_workbench import Actor, Problem, TEAM, AI

URL = "https://example.feishu.cn/base/Demo"
DAY = "2026-12-30"


def archive(store, key="old", stage="进行中", url=URL, kind="调研", **kwargs):
    return store.save(source_id=key, title="旧问卷", stage=stage, kind=kind, origin="catalog:test", url=url,
                      content="原有回答", ownership=("亚马逊运营部", "qa"), **kwargs)


def fake_reader():
    reader = FeishuResearchReader(lambda: "")
    tables = [{"table_id": "tbl1", "name": "Survey Responses"}, {"table_id": "tbl2", "name": "中奖名单"}]

    def pages(path, **kwargs):
        if path.endswith("/tables"):
            return tables
        assert "tbl1" in path
        if path.endswith("/fields"):
            return [{"field_name": "喜好", "type": 1}, {"field_name": "手机号", "type": 1}]
        return [{"fields": {"喜好": "自然", "手机号": "private"}}]

    reader.pages = Mock(side_effect=pages)
    reader.catalog = Mock(side_effect=AssertionError("must not read catalog"))
    return reader, tables


def test_clock_and_active_surveys_only(knowledge):
    assert studies.due_day(datetime(2026, 12, 29, 17, 59, tzinfo=timezone.utc)) is None
    assert studies.due_day(datetime(2026, 12, 29, 18, tzinfo=timezone.utc)) == DAY
    assert studies.due_day(datetime(2026, 12, 30, 13, tzinfo=timezone.utc)) == DAY
    archive(knowledge)
    for stage in ["已完成", "已暂停", "排队中", ""]:
        archive(knowledge, "stage" + stage, stage=stage)
    archive(knowledge, "interview", kind="深访")
    archive(knowledge, "placeholder", url=DEFAULT_CATALOG + "?table=tblA&record=rec1")
    archive(knowledge, "text", url="https://host.example.com/doc")
    assert studies.source_targets(knowledge, DAY) == ["old"]
    reader, _ = fake_reader()
    old = knowledge.snapshot("old")
    studies.run_sources(knowledge, reader, day=DAY)
    calls = reader.pages.call_count
    assert calls == 3
    studies.run_sources(knowledge, reader, day=DAY)
    assert reader.pages.call_count == calls
    reader.catalog.assert_not_called()
    assert studies.source_targets(knowledge, DAY) == []
    current = knowledge.snapshot("old")
    assert "自然" in current["content"] and "private" not in str(current)
    assert knowledge.snapshot("old", old["digest"]) == old
    source = next(s for s in knowledge.sources() if s["id"] == "old")
    assert source["submissions"]["count"] == 1 and source["summary_state"] == "pending"
    assert routes.ResearchAccess(knowledge).source_groups()["old"]["department"] == "亚马逊运营部"


def test_multiple_tables_require_explicit_choice_and_fail_closed(knowledge):
    archive(knowledge)
    reader, tables = fake_reader()
    assert reader.bind_survey(URL) == URL + "?table=tbl1"
    tables.append({"table_id": "tbl3", "name": "第二张问卷"})
    before = knowledge.snapshot("old")
    studies.run_sources(knowledge, reader, day=DAY)
    assert knowledge.snapshot("old") == before
    assert "唯一" in studies.describe(knowledge, "old")["error"]
    with pytest.raises(Problem):
        studies.change_source(knowledge, reader, "old", {"event": "finish"}, "owner")
    assert studies.describe(knowledge, "old")["status"] == "active"
    with pytest.raises(SourceError):
        reader.read_survey(URL + "?table=tbl2")
    studies.change_source(knowledge, reader, "old", {
        "event": "settings", "source_url": URL + "?table=tbl1", "auto_sync": False}, "owner")
    assert not studies.source_targets(knowledge, "2026-12-31")
    assert studies.source_targets(knowledge) == ["old"]  # Explicit sync stays available.
    studies.change_source(knowledge, reader, "old", {"event": "sync"}, "owner")
    assert not studies.describe(knowledge, "old")["error"]
    assert knowledge.sources()[0]["submissions"]["count"] == 1


def test_racing_sync_cannot_resurrect_deleted_material(knowledge):
    archive(knowledge)
    reader, _ = fake_reader()
    read = reader.read_survey

    def download(url):
        with pytest.raises(Problem, match="正在更新"):
            studies.change_source(knowledge, reader, "old", {"event": "pause"}, "user")
        knowledge.delete("old")
        return read(url)

    reader.read_survey = download
    studies.run_sources(knowledge, reader, day=DAY)
    assert knowledge.sources() == []


@pytest.mark.parametrize("department", [TEAM, AI, "dev"])
def test_management_http_and_reopen(web_client, monkeypatch, department):
    client = web_client
    monkeypatch.setattr(routes.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    monkeypatch.setenv("RESEARCH_OPERATOR_IDS", "another-user")
    if department == "dev":
        monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "1")
        monkeypatch.setenv("TC_CONTAINER_MODE", "0")
        monkeypatch.setattr(routes, "actor", lambda: Actor("dev_admin_user_001", {}, True))
    else:
        client.application.extensions["research_access_identity"] = lambda uid: {
            "user_id": uid, "department_names": [department]}
    with client.application.app_context():
        store = routes.store()
        archive(store)
    reader, _ = fake_reader()
    monkeypatch.setattr(routes, "reader", lambda: reader)
    path = "/api/ai/user-research/studies/old"
    headers = {"X-Research-CSRF": client.csrf_token}
    assert client.post(path, json={"event": "finish"}).status_code == 403
    assert client.get(path).json["status"] == "active"
    for index, (event, status) in enumerate([("pause","paused"), ("resume","active"), ("finish","done"),
                                               ("reopen","active")]):
        result = client.post(path, json={"event": event, "revision": index}, headers=headers)
        assert result.status_code == 200, result.json
        assert result.json["status"] == status
        if status == "done":
            assert result.json["completed_at"] and result.json["completed_by"]
            assert not studies.source_targets(store)
            assert client.post(path, json={"event": "sync"}, headers=headers).status_code == 409
    assert studies.source_targets(store) == ["old"]
    assert reader.pages.call_count == 3
    assert not result.json["completed_at"]
    assert client.post(path, json={"event": "finish", "revision": 0}, headers=headers).status_code == 409
    assert client.post("/api/ai/user-research/access/sync", json={}, headers=headers).status_code == 410
    reader.catalog.assert_not_called()


def test_denied_roles_and_preview(web_client, monkeypatch):
    monkeypatch.setattr(routes.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    with web_client.application.app_context():
        archive(routes.store())
    path = "/api/ai/user-research/studies/old"
    for who in (Actor("reader", {"品牌中心": "qa"}), Actor("other", {"TK运营部": "qa"}),
                Actor("fake", {TEAM:"qa"}, preview=True), Actor("dev_admin_user_001", {}, True, True)):
        with patch.object(routes, "actor", return_value=who):
            assert web_client.get(path).status_code == 403
            assert web_client.post(path, json={"event": "finish"},
                                   headers={"X-Research-CSRF": web_client.csrf_token}).status_code == 403


def test_empty_first_survey_and_daily_refresh(web_client, monkeypatch):
    client = web_client
    monkeypatch.setattr(routes.permission_manager, "check_user_permission", lambda *args: (True, "test"))
    reader, _ = fake_reader()
    monkeypatch.setattr(routes, "reader", lambda: reader)
    headers = {"X-Research-CSRF": client.csrf_token}
    with patch.object(reader, "read_survey", return_value=("", {
            "format": "bitable", "survey_table": "tbl1", "tables": [{"name": "问卷", "records": 0}]})):
        response = client.post("/api/ai/user-research/import", headers=headers,
                               json={"mode": "feishu", "title": "新问卷", "kind": "调研", "url": URL})
    assert response.status_code == 201
    with client.application.app_context():
        store = routes.store()
        assert studies.source_targets(store, DAY) == [response.json["source_id"]]
        assert store.sources()[0]["submissions"]["count"] == 0
        studies.run_sources(store, reader, day=DAY)
        assert store.sources()[0]["status"] == "ready"
        assert store.sources()[0]["submissions"]["count"] == 1


def test_scheduler_runs_both_stores_after_two(web_client, monkeypatch):
    from Department.流程与AI部 import research_workbench_jobs as jobs
    reader, _ = fake_reader()
    monkeypatch.setattr(routes, "reader", lambda: reader)
    app = web_client.application
    with app.app_context(), patch.object(jobs, "transaction") as tx, patch.object(jobs, "change_project") as sync:
        store = routes.store()
        archive(store)
        tx.return_value.__enter__.return_value.all.return_value = [{"id": "sql-study"}]
        assert jobs.tick(app, datetime(2026, 12, 29, 17, 59, tzinfo=timezone.utc)) is None
        assert not tx.called and not reader.pages.called
        assert jobs.tick(app, datetime(2026, 12, 29, 18, tzinfo=timezone.utc)) == DAY
        sync.assert_called_once()
        assert sync.call_args.kwargs["day"] == DAY and sync.call_args.args[2] == "sql-study"
        assert studies.describe(store, "old")["last_success"]
        reader.catalog.assert_not_called()
