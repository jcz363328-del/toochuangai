import json
from unittest.mock import patch

import pytest

from test_research_agent import knowledge, web_client, add
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_history import ResearchHistory, HistoryConflict
from Department.流程与AI部.research_knowledge import KnowledgeStore, analyze


def start(history, owner="alice", question="棕毛的需求", **kwargs):
    return history.begin(owner, question, {"kind": "深访", "source_ids": []}, **kwargs)[0]


def test_answers_survive_reopen_and_source_updates(knowledge):
    key = add(knowledge)
    history = ResearchHistory(knowledge)
    turn = start(history)
    result = analyze(knowledge, "棕毛", lambda _: '{"findings":[{"text":"喜欢自然感","kind":"fact","evidence_ids":["E1"]}]}')
    assert history.finish("alice", turn["id"], result)
    original = knowledge.snapshot(key)
    knowledge.save(source_id=key, title="更新后的资料", url=original["url"], content="棕毛的新反馈")
    reopened = ResearchHistory(KnowledgeStore(knowledge.path)).detail("alice", turn["conversation_id"])
    saved = reopened["turns"][0]
    assert saved["question"] == "棕毛的需求" and saved["answer"] == result
    assert original["digest"] in saved["answer"]["sources"][0]["local_url"]
    assert knowledge.snapshot(key, original["digest"])["content"] == original["content"]
    assert "owner_id" not in saved and "request_hash" not in saved
    # Shared research exports never include private conversations.
    assert "棕毛的需求" not in json.dumps(knowledge.export_archive(), ensure_ascii=False)


def test_history_ownership_and_delete_during_analysis(knowledge):
    history = ResearchHistory(knowledge)
    turn = start(history)
    cid = turn["conversation_id"]
    assert history.list("bob")["conversations"] == []
    for operation in (lambda: history.detail("bob", cid), lambda: history.rename("bob", cid, "越权"),
                      lambda: history.delete("bob", cid), lambda: start(history, "bob", conversation_id=cid)):
        with pytest.raises(KeyError):
            operation()
    assert not history.finish("bob", turn["id"], {})
    history.delete("alice", cid)
    assert not history.finish("alice", turn["id"], {})
    assert history.list("alice")["conversations"] == []
    with knowledge.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM research_turns").fetchone()[0] == 0


def test_idempotent_requests_and_concurrent_turns(knowledge):
    history = ResearchHistory(knowledge)
    first = start(history, request_id="same-request")
    duplicate, created = history.begin("alice", first["question"], first["scope"], request_id="same-request")
    assert duplicate == first and not created
    with pytest.raises(HistoryConflict):
        start(history, question="修改的问题", request_id="same-request")
    with pytest.raises(HistoryConflict):
        start(history, conversation_id=first["conversation_id"])
    history.finish("alice", first["id"], {"sources": []})
    second = start(history, conversation_id=first["conversation_id"])
    assert second["id"] != first["id"]
    # Same request key from another account does not reveal or reuse the first account's turn.
    assert start(history, "bob", request_id="same-request")["id"] != first["id"]


def test_pagination_rename_and_interrupted_turns(knowledge):
    history = ResearchHistory(knowledge)
    first = start(history)
    cid = first["conversation_id"]
    history.finish("alice", first["id"], {"sources": []})
    for _ in range(31):
        turn = start(history, conversation_id=cid)
        history.finish("alice", turn["id"], {"sources": []})
    newest = history.detail("alice", cid)
    assert len(newest["turns"]) == 30 and newest["has_more"]
    older = history.detail("alice", cid, before=newest["turns"][0]["sequence"])
    assert len(older["turns"]) == 2 and not older["has_more"]
    assert older["turns"][0]["id"] == first["id"]
    history.rename("alice", cid, "产品研究")
    assert history.list("alice", query="产品")["conversations"][0]["title"] == "产品研究"
    assert history.list("alice", query="不存在")["conversations"] == []
    assert history.list("alice", offset=1)["conversations"] == []
    pending = start(history, conversation_id=cid)
    with knowledge.connect() as db:
        db.execute("UPDATE research_turns SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (pending["id"],))
    expired = history.detail("alice", cid)["turns"][-1]
    assert expired["status"] == "failed" and "中断" in expired["error"]


def test_conversation_list_paginates_by_latest_activity(knowledge):
    history = ResearchHistory(knowledge)
    first = start(history)
    history.finish("alice", first["id"], {"sources": []})
    for index in range(40):
        start(history, question=f"其他产品研究 {index}")
    page = history.list("alice")
    assert len(page["conversations"]) == 40 and page["has_more"]
    assert history.list("alice", offset=40)["conversations"][0]["id"] == first["conversation_id"]
    latest = start(history, conversation_id=first["conversation_id"])
    history.finish("alice", latest["id"], {"sources": []})
    assert history.list("alice")["conversations"][0]["id"] == first["conversation_id"]


def test_reuse_only_recent_verified_same_subject_scope_and_source_version(web_client):
    headers = {"X-Research-CSRF": web_client.csrf_token}
    app = web_client.application
    with app.app_context():
        library = routes.store()
        sid = add(library)
    complete = app.extensions["research_chat_complete"]
    complete.return_value = '{"findings":[{"text":"定性发现","evidence_ids":["E1"]}]}'

    def ask(**overrides):
        response = web_client.post("/api/ai/user-research/analyze", headers=headers,
                                   json={"question": "棕毛需求", "preview": True, **overrides})
        assert response.status_code == 200 and "analysis_key" not in response.json
        return response.json

    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        original = ask(request_id="first")
        reused = ask(request_id="second")
        assert reused["reused"] and original["findings"] == reused["findings"]
        assert original["turn_id"] != reused["turn_id"] and complete.call_count == 1
        assert not ask(source_ids=[sid]).get("reused")
        library.save(source_id=sid, title="新版本", url="https://a.feishu.cn/docx/test", content="棕毛新记录")
        assert not ask().get("reused")
        assert complete.call_count == 3
        with library.connect() as db:
            db.execute("UPDATE research_turns SET created_at='2020-01-01'")
        assert not ask().get("reused")
        with web_client.session_transaction() as state:
            state["feishu_user_id"] = "other"
        with app.app_context():
            headers["X-Research-CSRF"] = routes.csrf_signer().dumps("other")
        assert not ask().get("reused")
        complete.return_value = '{"findings":[{"text":"无依据","evidence_ids":["E90"]}]}'
        assert ask(question="棕毛测试")["mode"] == "evidence_only"
        assert ask(question="棕毛测试")["mode"] == "evidence_only"
        assert complete.call_count == 7


def test_preview_is_temporary_and_checks_current_access(web_client):
    app = web_client.application
    with app.app_context():
        library = routes.store()
        key = add(library)
        history = ResearchHistory(library)
        turn = start(history, owner="research-user", request_id="job")
        history.stage("research-user", turn["id"], {
            "mode": "preview", "sources": [{"source_id": key, "content": "临时证据"}],
        })
    assert history.preview("other", "job") is None
    path = "/api/ai/user-research/analysis-preview/job"
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        response = web_client.get(path)
        assert response.headers["Cache-Control"] == "private, no-store"
        assert response.json["preview"]["sources"][0]["content"] == "临时证据"
        app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": []}
        assert web_client.get(path).json["preview"]["mode"] == "access_changed"
        history.finish("research-user", turn["id"], error="失败")
        assert web_client.get(path).json["preview"] is None


def test_analysis_routes_persist_and_replay_without_model(web_client):
    headers = {"X-Research-CSRF": web_client.csrf_token}
    app = web_client.application
    with app.app_context():
        add(routes.store())
    app.extensions["research_chat_complete"].return_value = '{"findings":[{"text":"自然感","kind":"fact","evidence_ids":["E1"]}]}'
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        payload = {"question": "棕毛的需求", "request_id": "replay"}
        response = web_client.post("/api/ai/user-research/analyze", headers=headers, json=payload)
        assert response.status_code == 200 and response.json["mode"] == "analysis"
        cid = response.json["conversation_id"]
        repeat = web_client.post("/api/ai/user-research/analyze", headers=headers, json=payload)
        assert repeat.json == response.json
        assert app.extensions["research_chat_complete"].call_count == 1
        detail = web_client.get("/api/ai/user-research/conversations/" + cid)
        assert detail.headers["Cache-Control"] == "private, no-store"
        assert detail.json["turns"][0]["answer"]["sources"] == response.json["sources"]
        assert web_client.patch("/api/ai/user-research/conversations/" + cid, headers=headers, json={"title": "棕毛研究"}).status_code == 200
        assert web_client.get("/api/ai/user-research/conversations?q=棕毛研究").json["conversations"][0]["id"] == cid
        # Follow-up questions are stored in the same conversation.
        followup = web_client.post("/api/ai/user-research/analyze", headers=headers,
                                   json={"question": "棕毛自然感", "conversation_id": cid})
        assert followup.json["conversation_id"] == cid
        assert len(web_client.get("/api/ai/user-research/conversations/" + cid).json["turns"]) == 2
        assert web_client.delete("/api/ai/user-research/conversations/" + cid, headers=headers).status_code == 200
        assert web_client.get("/api/ai/user-research/conversations/" + cid).status_code == 404
        assert web_client.get("/api/ai/user-research/library").json["sources"]


def test_history_routes_isolate_accounts_and_require_csrf(web_client):
    with web_client.application.app_context():
        turn = start(ResearchHistory(routes.store()), "research-user")
    path = "/api/ai/user-research/conversations/" + turn["conversation_id"]
    headers = {"X-Research-CSRF": web_client.csrf_token}
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        assert web_client.patch(path, json={"title": "新名称"}).status_code == 403
        assert web_client.delete(path).status_code == 403
        with web_client.session_transaction() as sess:
            sess["feishu_user_id"] = "other-user"
        with web_client.application.app_context():
            other_headers = {"X-Research-CSRF": routes.csrf_signer().dumps("other-user")}
        assert web_client.get("/api/ai/user-research/conversations").json["conversations"] == []
        assert web_client.get(path).status_code == 404
        assert web_client.patch(path, headers=headers, json={"title": "越权"}).status_code == 403
        assert web_client.patch(path, headers=other_headers, json={"title": "越权"}).status_code == 404
        assert web_client.delete(path, headers=other_headers).status_code == 404
        assert web_client.post("/api/ai/user-research/analyze", headers=other_headers,
                               json={"question": "棕毛", "conversation_id": turn["conversation_id"]}).status_code == 404
        web_client.application.extensions["research_chat_complete"].assert_not_called()
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(False, "denied")):
        assert web_client.get("/api/ai/user-research/conversations").status_code == 403
        assert web_client.get(path).status_code == 403


@pytest.mark.parametrize("payload", [{"conversation_id": []}, {"request_id": {}}, {"conversation_id": "x" * 81}])
def test_invalid_history_ids(web_client, payload):
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        assert web_client.post("/api/ai/user-research/analyze", headers={"X-Research-CSRF": web_client.csrf_token},
                               json={"question": "棕毛", **payload}).status_code == 400


def test_history_validation_and_failure_persistence(web_client):
    headers = {"X-Research-CSRF": web_client.csrf_token}
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        for query in ("offset=-1", "offset=bad"):
            assert web_client.get("/api/ai/user-research/conversations?" + query).status_code == 400
        assert web_client.get("/api/ai/user-research/conversations/missing?before=bad").status_code == 400
        for title in ([], "", "x" * 81):
            assert web_client.patch("/api/ai/user-research/conversations/missing", headers=headers, json={"title": title}).status_code == 400
        with patch.object(routes, "analyze", side_effect=RuntimeError("test only")):
            response = web_client.post("/api/ai/user-research/analyze", headers=headers, json={"question": "失败问题"})
            assert response.status_code == 500
        cid = web_client.get("/api/ai/user-research/conversations").json["conversations"][0]["id"]
        saved = web_client.get("/api/ai/user-research/conversations/" + cid).json["turns"][0]
        assert saved["status"] == "failed" and saved["question"] == "失败问题"
        no_hits = web_client.post("/api/ai/user-research/analyze", headers=headers, json={"question": "没有资料"})
        assert no_hits.status_code == 200 and no_hits.json["mode"] == "no_evidence"
        saved = web_client.get("/api/ai/user-research/conversations/" + no_hits.json["conversation_id"]).json["turns"][0]
        assert saved["status"] == "complete" and saved["answer"]["mode"] == "no_evidence"
