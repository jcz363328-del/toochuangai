"""Isolated reading jobs, revision and provenance checks. No model or live catalog calls."""
from copy import deepcopy
import json
from threading import Event
from unittest.mock import Mock, patch

import pytest

from test_research_agent import add, knowledge, web_client  # noqa: F401
from test_research_statistics import survey
from Department.流程与AI部 import research_agent as routes, research_digest as digest
from Department.流程与AI部 import research_summaries as jobs, research_reading as reading, research_staged as staged


def model(messages, progress, *, budget):
    assert budget > 0
    return json.dumps(dict(overview="反馈偏好自然妆感。", purpose="识别购买时的考虑因素。", sample="本题作答者。",
        findings=["自然感是重要考量。"], needs=["希望更轻。"], differences=[], actions=["验证轻薄款。"],
        limits=["仅能说明偏好。"], answers=["偏好什么效果？"], metrics=["Q1", "Q999"]))


def test_enqueue_lease_update_replay_and_delete(knowledge):
    sid = add(knowledge)
    assert jobs.counts(knowledge) == {"pending": 1}
    job = jobs.claim(knowledge)
    assert not jobs.claim(knowledge)
    assert jobs.run_one(knowledge, job, model)[0] == "ready"
    add(knowledge)
    add(knowledge, status="unavailable")
    assert jobs.counts(knowledge) == {"ready": 1} and jobs.claim(knowledge) is None
    def revise(text):
        knowledge.save(source_id=sid, title="同一份研究", url="https://a.feishu.cn/docx/a", content=text)
    revise("新内容")
    prior = jobs.claim(knowledge)
    revise("第三版")
    assert jobs.run_one(knowledge, prior, model)[0] == "superseded"
    assert knowledge.sources()[0]["summary_state"] == "pending"
    current = jobs.claim(knowledge)
    knowledge.delete(sid)
    jobs.run_one(knowledge, current, model)
    with knowledge.connect() as db:
        assert not db.execute("SELECT 1 FROM research_summaries").fetchone()
        assert not db.execute("SELECT 1 FROM research_summary_parts").fetchone()


def test_failed_job_backoff_and_expired_worker_cannot_overwrite(knowledge):
    add(knowledge)
    j = jobs.claim(knowledge)
    jobs.run_one(knowledge, j, Mock(side_effect=TimeoutError()))
    assert jobs.counts(knowledge) == {"failed": 1}
    assert not jobs.claim(knowledge)
    with knowledge.connect() as db:
        db.execute("UPDATE research_summaries SET retry_at=0")
    old = jobs.claim(knowledge)
    with knowledge.connect() as db:
        db.execute("UPDATE research_summaries SET retry_at=0")
    new = jobs.claim(knowledge)
    assert jobs.run_one(knowledge, new, model)[0] == "ready"
    assert jobs.run_one(knowledge, old, model)[0] == "superseded"
    assert jobs.counts(knowledge) == {"ready": 1}


def test_all_segments_are_read_and_contacts_excluded():
    content = "账号：do-not-send\n第一段\n" + "原始回答。" * 210 + "\n末尾反例：扎眼。"
    snap = dict(content=content, metadata={}, kind="深访")
    calls = []
    def provider(messages, *args, **kwargs):
        assert "do-not-send" not in str(messages)
        if messages[0]["content"] == digest.NOTES:
            calls.append(messages[1]["content"])
            return '{"notes":["反馈记录"]}'
        return model(messages, *args, **kwargs)
    summary = digest.generate(snap, provider, lambda text, f: f(), limit=160)
    assert summary["coverage"]["parts"] == len(calls) > 5
    assert "第一段" in calls[0] and "末尾反例" in calls[-1]
    assert not summary["metrics"] and "Q999" not in str(summary)


def test_typed_table_keeps_free_response_and_checked_denominators(knowledge):
    key = survey(knowledge)
    snap = knowledge.snapshot(key)
    header, *rows = snap["metadata"]["presentation"]["nodes"][0]["children"]
    for row, value in zip([header, *rows], ["What's your IG account?", "secret", "", "", "secret2"]):
        row["children"].append({"text": value})
    for row, value in zip([header, *rows], ["还有什么补充？", "偏好A", "", "", "偏好B"]):
        row["children"].append({"text": value})
    text, fields, stats, coverage = digest.prepare(snap)
    assert "secret" not in text and "偏好A" in text and "偏好B" in text
    assert coverage["records"] == 4 and coverage["excluded_columns"] == 1
    assert stats["Q1"]["answered"] == 2 and stats["Q1"]["total"] == 4
    assert stats["Q1"]["options"][0]["percent"] == 100.0
    assert digest.PRIVATE.search("Who invited you to take this survey?")
    assert not digest.PRIVATE.search("If we invited you to test a new design, what would you change?")
    brief = json.loads(model([], None, budget=2))
    brief["overview"] = "用户愿付15-20元。"
    digest.check_prose(brief, "I would pay $15-20.", Mock(side_effect=AssertionError()))
    assert "15-20美元" in brief["overview"]


def test_summary_page_and_direct_answer_do_not_reread_entire_snapshot(web_client):
    with web_client.application.test_request_context():
        store = routes.store()
        key = survey(store)
        scoped = routes.scoped_store(store, user_id="research-user")
        scope = {"source_ids": [key]}
        before = reading.catalog(scoped, scope)[0][1]
        job = jobs.claim(store)
        assert jobs.run_one(store, job, model, "qa")[0] == "ready"
        row = reading.catalog(scoped, scope)[0][1]
        assert row["summary_at"] and row != before
        with patch.object(scoped, "can_read", return_value=False), pytest.raises(PermissionError):
            reading.saved_briefs(scoped, [row])
        progress = []
        def summarize(messages, *args, **kwargs):
            study = json.loads(messages[1]["content"])["studies"][0]
            assert study["overview"] == "反馈偏好自然妆感。"
            return '{"findings":[{"overview":"偏好自然妆感。"},{"id":1,"fit":"direct","note":"直接反馈"}],"read":[]}'
        provider = Mock(side_effect=summarize)
        with patch.object(scoped, "snapshot", side_effect=AssertionError("unexpected full read")):
            result = staged.run(scoped, "棕毛有哪些反馈？", scope, provider, lambda a: progress.append(deepcopy(a)))
        assert provider.call_count == 1 and result["phase"] == "done"
        assert any(p.get("first_summary_ms") is not None and not p.get("overview") for p in progress)
        assert result["reviews"][0]["summary"] == "反馈偏好自然妆感。"
        link = result["sources"][0]["summary_url"]
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "qa")):
        res = web_client.get(link)
        assert res.status_code == 200 and "no-store" in res.headers["Cache-Control"]
        assert "反馈偏好自然妆感。" in res.text and "有效 2 条 / 全表 4 条" in res.text
        assert "Q999" not in res.text
        with patch.object(routes.ScopedResearchStore, "can_read", return_value=False):
            assert web_client.get(link).status_code == 404
        store.save(source_id=key, title="新版", url="https://a.feishu.cn/base/app", content="更新")
        assert web_client.get(link).status_code == 200
        assert web_client.get(store.snapshot(key)["local_url"]+"&summary=1").status_code == 404


def test_reject_invalid_counts_and_fabricated_fields():
    obj = json.loads(model([], None, budget=2))
    obj["findings"] = ["Q5：没有额外反馈，Q3。"]
    result = digest.validate(obj, {})
    assert "Q3" not in str(result) and "Q5" not in str(result)
    result["sample"] = "99名用户"
    with pytest.raises(ValueError):
        digest.check_prose(result, "", Mock(return_value='{"lines":["用户占99%"]}'))


def test_automatic_worker_summarizes_new_revision_during_prior_model_call(web_client):
    app = web_client.application
    with app.app_context():
        store = routes.store()
        sid = add(store)
    updated = Event()
    versions = []

    def auto(messages, *args, **kwargs):
        versions.append(messages[1]["content"])
        if len(versions) == 1:
            store.save(source_id=sid, title="新版本", url="https://example.com/new", content="最新评论提及轻薄")
        else:
            updated.set()
        return model(messages, *args, **kwargs)

    app.extensions["research_summary_engine"] = (auto, "qa")
    jobs.start(app)
    worker = app.extensions["research_summary_worker"]
    try:
        jobs.start(app)
        assert app.extensions["research_summary_worker"] is worker
        assert updated.wait(5)
    finally:
        app.extensions["research_summary_shutdown"].set()
        worker.join(5)
    assert "最新评论提及轻薄" in versions[1]
    assert jobs.counts(store) == {"ready": 1}
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM research_summaries WHERE state='ready'").fetchone()[0] == 1
