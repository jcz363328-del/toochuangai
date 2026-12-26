import hashlib
import json
import sqlite3
from unittest.mock import Mock, patch

from test_research_agent import knowledge, web_client, add
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_knowledge import KnowledgeStore, DEFAULT_CATALOG
from Department.流程与AI部.research_feishu import sync_catalog, SourceError


def test_previous_schema_is_upgraded_without_remote_reads(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE sources (id TEXT PRIMARY KEY,title TEXT,url TEXT,kind TEXT,topic TEXT,
                      stage TEXT,origin TEXT,status TEXT,detail TEXT,content TEXT,digest TEXT,updated_at TEXT,metadata TEXT)""")
        content = "已经保存的访谈正文"
        digest = hashlib.sha256(content.encode()).hexdigest()
        db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("old", "原有资料", "https://a.feishu.cn/docx/old", "深访", "", "", "manual", "ready", "", content, digest, "2026-12-09T03:00:00+00:00", "{}"))
    for _ in range(2):
        store = KnowledgeStore(path)
        assert store.snapshot("old")["content"] == content
        assert store.sources()[0]["subtopic"] == ""
        assert store.export_archive()["snapshot_count"] == 1


def test_immutable_versions_keep_previous_citations_valid(knowledge):
    key = add(knowledge)
    before = knowledge.retrieve("棕毛")[0]
    first = knowledge.snapshot(key)
    knowledge.save(title="新的标题", url=first["url"], content="新的研究内容：棕毛试用反馈", kind="调研")
    latest = knowledge.snapshot(key)
    assert latest["digest"] != first["digest"]
    assert knowledge.snapshot(key, first["digest"]) == first
    assert first["digest"] in before["local_url"]
    assert "#passage-1" in before["local_url"]
    assert knowledge.sources()[0]["digest"] == latest["digest"]
    assert len(knowledge.export_archive()["sources"][0]["versions"]) == 2


def test_same_text_is_not_duplicated_in_archive(knowledge):
    add(knowledge)
    add(knowledge)
    assert knowledge.export_archive()["snapshot_count"] == 1


def test_failed_sync_keeps_valid_snapshot_and_reports_available_count(knowledge):
    key = add(knowledge, origin="catalog:" + DEFAULT_CATALOG)
    first = knowledge.snapshot(key)
    reader = Mock()
    reader.catalog.return_value = [{"source_id": key, "title": "新目录标题", "url": "https://a.feishu.cn/docx/new",
                                    "linked": True, "kind": "深访"}]
    reader.read.side_effect = SourceError("无权读取")
    job, _ = knowledge.start_job()
    sync_catalog(knowledge, reader, job)
    assert knowledge.snapshot(key) == first
    assert knowledge.retrieve("棕毛")[0]["url"] == first["url"]
    assert "本次读取成功 0 份；本地 1 份可用于分析" in knowledge.latest_job()["message"]


def test_export_contains_unicode_full_text_and_pending_entries(knowledge):
    key = add(knowledge)
    knowledge.save(title="待补充深访", url="https://a.feishu.cn/docx/pending", status="unavailable", detail="待补齐")
    bundle = json.loads(json.dumps(knowledge.export_archive(), ensure_ascii=False))
    assert bundle["schema_version"] == 1
    assert bundle["source_count"] == 2 and bundle["saved_source_count"] == 1
    for source in bundle["sources"]:
        assert "content" not in source
        if source["id"] == key:
            version = source["versions"][0]
            assert "棕毛更自然" in version["content"]
            assert hashlib.sha256(version["content"].encode()).hexdigest() == version["digest"]
        else:
            assert source["versions"] == []


def test_local_read_never_calls_feishu_and_escapes_source_html(web_client):
    with web_client.application.app_context():
        store = routes.store()
        key = store.save(title="本地访谈", url="https://a.feishu.cn/docx/safe", content='<script>alert("x")</script>\n用户反馈')
        link = store.sources()[0]["local_url"]
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")), \
         patch.object(routes, "reader", side_effect=AssertionError("local reads must not access Feishu")):
        response = web_client.get(link)
        assert response.status_code == 200
        text = response.get_data(as_text=True)
        assert 'id="passage-1"' in text
        assert "用户反馈" in text
        assert "&lt;script&gt;" in text
        assert '<script>alert' not in text
        assert response.headers["Cache-Control"] == "private, no-store"
        assert web_client.get(f"/ai/user-research/sources/{key}?v=wrong").status_code == 404
        assert web_client.get("/ai/user-research/sources/nonexistent").status_code == 404


def test_read_and_bulk_export_use_independent_permissions(web_client):
    with web_client.application.app_context():
        key = add(routes.store())
    with patch.object(routes.permission_manager, "check_user_permission", side_effect=lambda uid, permission: (permission == "user_research", "test")):
        assert web_client.get(f"/ai/user-research/sources/{key}").status_code == 200
        assert web_client.get("/api/ai/user-research/export").status_code == 403
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(False, "denied")):
        response = web_client.get(f"/ai/user-research/sources/{key}", headers={"Content-Type": "application/json"})
        assert response.status_code == 403
        assert "用户原话" not in response.get_data(as_text=True)
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        response = web_client.get("/api/ai/user-research/export")
        assert response.status_code == 200
        assert "attachment" in response.headers["Content-Disposition"]
        assert response.json["saved_source_count"] == 1


def test_pending_source_has_no_fake_local_link(knowledge):
    key = knowledge.save(title="待授权", url="https://a.feishu.cn/docx/pending", status="unavailable")
    assert knowledge.sources()[0]["local_url"] == ""
    assert knowledge.snapshot(key) is None
    assert not knowledge.retrieve("待授权")
