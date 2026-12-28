from io import BytesIO
import json
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from flask import Flask
import pytest
from werkzeug.datastructures import FileStorage

from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_feishu import FeishuResearchReader, SourceError, feishu_location, sync_catalog
from Department.流程与AI部.research_knowledge import DEFAULT_CATALOG, KnowledgeStore, analyze, passages


@pytest.fixture
def knowledge(tmp_path):
    return KnowledgeStore(tmp_path / "research.sqlite3")


def add(knowledge, **kwargs):
    return knowledge.save(title="棕毛用户深访", url="https://company.feishu.cn/docx/Interview1",
                          content="用户原话：棕毛更自然，但是希望佩戴更方便。", kind="深访", **kwargs)


def test_sources_upsert_and_failure_preserves_saved_content(knowledge):
    key = add(knowledge)
    assert knowledge.retrieve("棕毛")
    add(knowledge, status="unavailable", detail="无权读取")
    assert knowledge.retrieve("棕毛")
    assert len(knowledge.sources()) == 1
    assert knowledge.sources()[0]["sync_status"] == "unavailable"
    assert knowledge.snapshot(key)["content"]
    knowledge.delete(key)
    assert knowledge.sources() == []
    assert knowledge.snapshot(key) is None


def test_retrieval_scope_multilingual_and_retired_entries(knowledge):
    first = add(knowledge, origin="catalog:test")
    second = knowledge.save(title="胶水研究", url="https://a.feishu.cn/base/Glue", kind="调研",
                            content="What matters? Glue retention and removal. Adhesive irritation is a problem.")
    hits = knowledge.retrieve("胶水有什么刺激问题", kind="调研", source_ids=[second])
    assert hits and all(h["source_id"] == second for h in hits)
    assert knowledge.retrieve("棕毛", kind="调研", source_ids=[first]) == []
    knowledge.retire_missing("catalog:test", [])
    assert knowledge.retrieve("棕毛", source_ids=[first])
    assert knowledge.snapshot(first)


def test_chunks_have_no_lost_text():
    text = "用户说棕毛更自然。" * 1000
    chunks = list(passages(text, 100))
    assert "".join(chunks) == text
    assert all(len(s) <= 100 for s in chunks)


def test_compact_prompt_keeps_relevant_excerpt_and_original_citation(knowledge):
    text = "背景资料。" * 210 + "用户反馈胶水刺激，想要更温和的胶水。" + "其他记录。" * 25
    knowledge.save(title="深访", url="https://a.feishu.cn/docx/qa", content=text)
    complete = Mock(return_value='{"findings":[{"text":"反馈","evidence_ids":["E1"]}]}')
    previews = []
    result = analyze(knowledge, "胶水刺激", complete, on_ready=previews.append)
    payload = json.loads(complete.call_args[0][0][1]["content"])
    excerpt = payload["evidence"][0]["content"]
    assert "胶水刺激" in excerpt and len(excerpt) < len(text) // 2
    assert previews[0]["mode"] == "preview" and not previews[0]["findings"]
    assert result["sources"][0]["content"] == text


def test_interview_focus_excludes_unrequested_surveys_and_respects_explicit_scope(knowledge):
    interview = add(knowledge)
    survey = knowledge.save(title="棕毛调研", kind="调研", url="https://example.org/test", content="棕毛用户关注什么？")
    extra = Mock(return_value=([], []))
    question = "棕毛用户的深访中，使用痛点有哪些？"
    result = analyze(knowledge, question, lambda _: "{}", supplement=extra)
    assert result["focus"] == "深访" and result["statistics"] == []
    assert {row["source_id"] for row in result["sources"]} == {interview}
    extra.assert_called_once_with(question, "深访")
    mixed = analyze(knowledge, "棕毛用户在问卷和深访中分别提到了什么", lambda _: "{}")
    assert {row["source_id"] for row in mixed["sources"]} == {survey, interview}
    for scope in ({"kind": "调研"}, {"source_ids": [survey]}):
        explicit = analyze(knowledge, question, lambda _: "{}", **scope)
        assert [row["source_id"] for row in explicit["sources"]] == [survey]


def test_stream_preview_never_publishes_partial_unverified_or_unsupported_claims(knowledge):
    add(knowledge)
    snapshots = []
    points = [
        {"text": "无效出处", "evidence_ids": ["E999"], "kind": "fact"},
        {"text": "有80%喜欢", "evidence_ids": ["E1"], "kind": "fact"},
        {"text": "喜欢自然感", "evidence_ids": ["E1"], "kind": "fact"},
        {"text": "可测试简化操作", "evidence_ids": ["E1"], "kind": "inference"},
    ]

    def stream(messages, progress):
        answer = json.dumps({"findings": points}, ensure_ascii=False)
        for index, char in enumerate(answer):
            if char == "}":
                progress(answer[:index + 1])
        return answer

    result = analyze(knowledge, "棕毛", None, stream_complete=stream, on_ready=snapshots.append)
    assert [len(s["findings"]) for s in snapshots] == [0, 1, 2]
    assert snapshots[-1]["findings"] == result["findings"]
    assert [p["text"] for p in result["findings"]] == ["喜欢自然感", "可测试简化操作"]
    assert result["first_finding_ms"] >= result["retrieval_ms"] and result["generation_ms"] >= 0
    assert "streaming" not in result and all(s["mode"] == "preview" and s["streaming"] for s in snapshots)


def test_term_cache_respects_metadata_and_content_changes(knowledge):
    sid = add(knowledge)
    args = {"source_id": sid, "url": "https://example.org/test", "kind": "深访", "title": "测试"}
    assert knowledge.retrieve("棕毛")
    knowledge.save(**args, topic="胶水", content="佩戴体验")
    assert not knowledge.retrieve("棕毛") and knowledge.retrieve("胶水")
    knowledge.save(**args, topic="卸除", content="佩戴体验")
    assert not knowledge.retrieve("胶水") and knowledge.retrieve("卸除")


def test_repeated_interview_excerpt_and_interrupted_generation(knowledge):
    passage = "访谈主持人询问使用情况。用户反馈打开盖子需要两只手。"
    knowledge.save(title="使用体验", kind="深访", url="https://example.org/feedback", content=passage * 8)

    def interrupted(messages, progress):
        payload = json.loads(messages[1]["content"])
        assert payload["evidence"][0]["content"].count(passage) == 1
        progress('{"findings":[{"text":"需要两只手开盖","kind":"fact","evidence_ids":["E1"]}')
        raise TimeoutError("unavailable")

    result = analyze(knowledge, "深访中的使用体验", None, on_ready=lambda _: None,
                     lookup=lambda _: None, stream_complete=interrupted)
    assert result["mode"] == "partial" and "analysis_key" not in result
    assert [p["text"] for p in result["findings"]] == ["需要两只手开盖"]
    assert result["sources"][0]["content"] == passage * 8
    assert result["gaps"] and not result["actions"]


def test_runaway_stream_keeps_only_checked_findings_and_closes_early(knowledge):
    add(knowledge)
    delivered = []

    def stream(messages, progress):
        text = '{"findings":['
        for i in range(25):
            delivered.append(i)
            text += ("," if i else "") + json.dumps({"text": f"反馈{i}", "kind": "fact", "evidence_ids": ["E1"]})
            progress(text)
        pytest.fail("Runaway stream was not interrupted")

    result = analyze(knowledge, "深访中的棕毛", None, on_ready=lambda _: None, stream_complete=stream)
    assert len(delivered) == 11 and result["mode"] == "partial"
    assert len(result["findings"]) == 5 and "analysis_key" not in result


def test_quick_answer_has_separate_scope_replay_and_model_cache(web_client):
    app = web_client.application
    with app.app_context():
        add(routes.store())
    quick = app.extensions["research_chat_quick"] = Mock(
        return_value='{"text":"用户希望佩戴更方便。","kind":"fact","evidence_ids":["E1"]}'
    )
    headers = {"X-Research-CSRF": web_client.csrf_token}

    def ask(**data):
        return web_client.post("/api/ai/user-research/analyze", headers=headers, json={
            "question": "棕毛深访中的用户反馈", "quick": True, **data,
        })

    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        first = ask(request_id="fast").json
        assert first["mode"] == "analysis" and first["findings"][0]["text"] == "用户希望佩戴更方便。"
        assert 0 < quick.call_args.kwargs["budget"] <= 4
        assert ask(request_id="fast").json == first
        assert ask(request_id="fast", quick=False).status_code == 409
        assert ask().json["reused"] and quick.call_count == 1
        assert not ask(quick=False).json.get("reused")
        app.extensions["research_chat_complete"].assert_called_once()
        assert ask(quick="no").status_code == 400


def test_deep_workspace_deadline_and_isolated_reuse(web_client):
    app = web_client.application
    with app.app_context():
        add(routes.store())
    model = app.extensions["research_chat_deep"] = Mock(return_value=json.dumps({
        "e": [1], "f": "用户喜欢自然的效果。", "i": "熟练度可能影响佩戴。", "a": "分组试戴并记录耗时。",
    }))
    headers = {"X-Research-CSRF": web_client.csrf_token}

    def ask(**overrides):
        return web_client.post("/api/ai/user-research/analyze", headers=headers, json={
            "question": "棕毛深访中有哪些用户反馈？", "quick": False, "preview": True, **overrides,
        })

    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        first = ask(request_id="deep").json
        assert 0 < model.call_args.kwargs["budget"] <= routes.research_deep.ANSWER_BUDGET
        assert first["mode"] == "analysis" and first["gaps"] and "analysis_key" not in first
        assert [item["kind"] for item in first["findings"]] == ["fact", "fact", "inference"]
        assert first["actions"][0]["evidence_ids"] == ["E1"]
        assert ask(request_id="deep").json == first
        assert ask(request_id="deep", quick=True).status_code == 409
        repeated = ask().json
        assert repeated["reused"] and repeated["actions"] == first["actions"]
        assert repeated["gaps"] == first["gaps"] and model.call_count == 1
        with app.app_context():
            routes.store().save(title="棕毛用户深访", url="https://company.feishu.cn/docx/Interview1",
                                content="棕毛佩戴希望有详细的操作说明。", kind="深访")
        assert not ask().json.get("reused") and model.call_count == 2


def test_deep_timeout_preserves_evidence_and_does_not_cache_late_generation(knowledge):
    from threading import Event
    from time import monotonic

    add(knowledge)
    release, finished = Event(), Event()
    previews = []

    def delayed(*_):
        release.wait(2)
        finished.set()
        return '{"e":[1],"f":"迟到结果","i":"假设","a":"试戴对比"}'

    try:
        started = monotonic()
        result = analyze(knowledge, "棕毛深访中的反馈", delayed, deep_deadline=started + 0.15,
                         lookup=lambda _: None, on_ready=previews.append)
        assert monotonic() - started < 0.9
    finally:
        release.set()
    assert finished.wait(1) and previews[0]["mode"] == "preview"
    assert result["mode"] == "local_analysis" and "analysis_key" not in result and "迟到结果" not in str(result)
    assert result["findings"][0]["text"] in result["sources"][0]["content"]
    assert result["findings"][-1]["kind"] == "inference" and result["actions"] and result["gaps"]


@pytest.mark.parametrize("change", [{"e": [0]}, {"e": [True]}, {"e": [99]}, {"a": "占比99%"}, {"f": "用户普遍喜欢"}])
def test_deep_invalid_model_claims_never_become_cached_analysis(knowledge, change):
    from time import monotonic

    add(knowledge)
    model = Mock(return_value=json.dumps({"e": [1], "f": "未经核对", "i": "不可靠推断", "a": "对照试验", **change}))
    result = analyze(knowledge, "棕毛深访中的反馈", model, deep_deadline=monotonic() + 1, lookup=lambda _: None)
    assert result["mode"] == "local_analysis" and "analysis_key" not in result
    assert "不可靠推断" not in str(result) and "99%" not in str(result)


def test_quick_slow_model_and_supplement_share_deadline(knowledge):
    from threading import Event
    from time import monotonic

    sid = add(knowledge)
    knowledge.save(kind="深访", title="其他资料", content="棕毛用户反馈太硬", url="https://example.org/sample")
    release = Event()

    def slow(*args):
        release.wait(3)
        raise TimeoutError()

    try:
        for params in ({"source_ids": [sid]}, {"supplement": slow}):
            started = monotonic()
            result = analyze(knowledge, "棕毛的用户反馈", slow, quick_deadline=started + 0.15, **params)
            assert monotonic() - started < 0.9
            assert result["mode"] == "extractive" and result["findings"]
            assert "analysis_key" not in result
            if "source_ids" in params:
                assert {s["source_id"] for s in result["sources"]} == {sid}
            else:
                assert result["gaps"] and "工作台" in result["gaps"][0]
    finally:
        release.set()


def test_citations_are_resolved_from_source_and_invalid_points_discarded(knowledge):
    add(knowledge)
    complete = Mock(return_value=json.dumps({
        "findings": [
            {"text": "用户关注自然感", "kind": "fact", "evidence_ids": ["E1"]},
            {"text": "无依据的发现", "evidence_ids": ["E999"]},
            {"text": "没有引用的发现", "evidence_ids": []},
        ], "actions": [{"text": "验证佩戴便利性", "evidence_ids": ["E1"]}], "gaps": ["样本有限"]
    }))
    result = analyze(knowledge, "棕毛", complete)
    assert len(result["findings"]) == 1
    assert result["actions"][0]["kind"] == "inference"
    assert result["sources"][0]["url"] == "https://company.feishu.cn/docx/Interview1"
    assert "用户原话" in result["sources"][0]["content"]
    assert any("省略" in s for s in result["gaps"])


@pytest.mark.parametrize("response", ["<script>alert(1)</script>", "[]", '{"findings":"bad"}'])
def test_bad_ai_response_falls_back_to_real_evidence(knowledge, response):
    add(knowledge)
    result = analyze(knowledge, "棕毛", lambda _: response)
    assert result["mode"] == "evidence_only"
    assert result["findings"] == []
    assert result["sources"]


def test_empty_search_does_not_call_model(knowledge):
    complete = Mock()
    assert analyze(knowledge, "新产品", complete)["mode"] == "no_evidence"
    complete.assert_not_called()


def test_parallel_sync_is_deduplicated_and_completes(knowledge):
    job, created = knowledge.start_job()
    assert created
    assert knowledge.start_job() == (job, False)
    knowledge.update_job(job, state="done")
    assert knowledge.start_job()[1]


def test_interrupted_job_is_recoverable_from_polling(knowledge):
    job, _ = knowledge.start_job()
    with knowledge.connect() as db:
        db.execute("UPDATE jobs SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job,))
    assert knowledge.latest_job()["state"] == "failed"
    assert knowledge.start_job()[1]


@pytest.mark.parametrize("url", ["http://a.feishu.cn/docx/a", "https://evil.com/docx/a", "https://a.feishu.cn.evil.com/base/a", "https://a.feishu.cn@evil.com/base/a", "https://a.feishu.cn/share/base/form/xxx", "file:///tmp/a"])
def test_feishu_input_is_not_arbitrary_fetch(url):
    with pytest.raises(ValueError):
        feishu_location(url)


def test_canonical_url_punctuation():
    assert feishu_location(DEFAULT_CATALOG + "，") == ("wiki", "SqkwwGJS5i7SqokFFiGcg6onnzF")


def test_pagination_requires_complete_unique_tokens():
    reader = FeishuResearchReader(lambda: "test")
    reader.get = Mock(side_effect=[{"items": [1], "has_more": True, "page_token": "p"},
                                   {"items": [2], "has_more": True, "page_token": "p"}])
    with pytest.raises(SourceError, match="分页"):
        reader.pages("/path")
    reader.get = Mock(side_effect=[{"items": [1], "has_more": True, "page_token": "p"},
                                   {"items": [2], "has_more": False}])
    assert reader.pages("/path") == [1, 2]
    assert reader.get.call_args[0][1]["page_token"] == "p"


def test_questionnaire_stats_exclude_missing_and_contact_fields():
    reader = FeishuResearchReader(lambda: "test")
    reader.pages = Mock(side_effect=[
        [{"table_id": "tbl1", "name": "棕毛问卷"}],
        [{"field_name": "偏好", "type": 4}, {"field_name": "Email", "type": 1}],
        [{"fields": {"偏好": ["自然", "柔软"], "Email": "secret@example.com"}},
         {"fields": {"偏好": ["自然"]}}, {"fields": {}}],
    ])
    content, meta = reader.read_base("app1", "https://a.feishu.cn/base/app1")
    assert "非空回答 2 条；全表 3 条" in content
    assert "自然：2 条（100.0%）" in content
    assert "柔软：1 条（50.0%）" in content
    assert "多选题" in content
    assert "secret@example.com" not in content
    assert meta["tables"][0]["records"] == 3


def test_catalog_does_not_ingest_link_caption_credentials():
    reader = FeishuResearchReader(lambda: "test")
    reader.resolve = Mock(return_value=("bitable", "app1", "研究目录"))
    reader.pages = Mock(side_effect=[[{"table_id": "t1"}], [{"field_name": "项目组"}], [{"record_id": "r1", "fields": {
        "主主题": " 单店铺需求 ", "子主题": "嫁接师/化妆师",
        "用研主题": "访谈", "用研类型": "深访", "问卷链接": {"link": "https://a.feishu.cn/docx/test", "text": "密码 never-ingest-this"}}}]])
    entries = reader.catalog()
    assert "never-ingest-this" not in json.dumps(entries)
    assert (entries[0]["topic"], entries[0]["subtopic"]) == ("单店铺需求", "嫁接师/化妆师")


def test_reward_tables_are_not_research_samples():
    reader = FeishuResearchReader(lambda: "test")
    reader.pages = Mock(return_value=[{"table_id": "private", "name": "中奖记录"}])
    content, meta = reader.read_base("app1", "https://a.feishu.cn/base/app1")
    assert content == ""
    assert meta["tables"] == []
    assert meta["skipped_tables"] == ["中奖记录"]
    assert reader.pages.call_count == 1


def test_sync_partial_failures_and_deleted_catalog_rows(knowledge):
    add(knowledge, origin="catalog:" + DEFAULT_CATALOG)
    reader = Mock()
    reader.catalog.return_value = [
        {"source_id": "one", "title": "研究一", "url": "https://a.feishu.cn/docx/one", "linked": True, "kind": "深访"},
        {"source_id": "two", "title": "研究二", "url": "https://a.feishu.cn/docx/two", "linked": True, "kind": "深访"},
    ]
    reader.read.side_effect = [("真实用户反馈", {}), SourceError("需要阅读权限")]
    job, _ = knowledge.start_job()
    sync_catalog(knowledge, reader, job)
    statuses = {s["id"]: s["status"] for s in knowledge.sources()}
    assert statuses["one"] == "ready" and statuses["two"] == "unavailable"
    assert any(s["sync_status"] == "removed" and s["status"] == "ready" for s in knowledge.sources())
    assert knowledge.latest_job()["state"] == "done"
    assert "1 份可用于分析" in knowledge.latest_job()["message"]


@pytest.fixture
def web_client(tmp_path):
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
    app.secret_key = "test-only"
    app.config["RESEARCH_KNOWLEDGE_PATH"] = str(tmp_path / "routes.sqlite3")
    app.register_blueprint(routes.research_agent_bp)
    app.add_url_rule("/ai_modules", "ai_modules", lambda: "AI")
    app.add_url_rule("/login", "feishu_auth", lambda: "login")
    app.extensions["research_chat_complete"] = Mock(return_value='{}')
    app.extensions["research_access_identity"] = lambda owner: {"user_id": owner, "name": "测试管理员", "department_names": ["流程与AI部"]}
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["feishu_user_id"] = "research-user"
    with app.app_context():
        client.csrf_token = routes.csrf_signer().dumps("research-user")
    return client


def test_read_permission_does_not_grant_management(web_client):
    with patch.object(routes.permission_manager, "check_user_permission", side_effect=lambda uid, key: (key == "user_research", "test")):
        assert web_client.get("/api/ai/user-research/library").status_code == 200
        assert web_client.post("/api/ai/user-research/sync", headers={"X-Research-CSRF": web_client.csrf_token}).status_code == 403
        page = web_client.get("/ai/user-research")
        assert page.status_code == 200
        assert b'id="add-source"' not in page.data


def test_permission_denial_and_csrf(web_client):
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(False, "denied")):
        assert web_client.get("/api/ai/user-research/library").status_code == 403
        assert web_client.post("/api/ai/user-research/analyze", json={"question": "棕毛"}).status_code == 403
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        assert web_client.post("/api/ai/user-research/import", json={}).status_code == 403
        assert web_client.delete("/api/ai/user-research/sources/id").status_code == 403


def test_malformed_filter_is_rejected(web_client):
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        response = web_client.post("/api/ai/user-research/analyze", headers={"X-Research-CSRF": web_client.csrf_token},
                                   json={"question": "棕毛", "kind": []})
        assert response.status_code == 400


def test_csrf_token_is_bound_to_user_and_expires(web_client):
    with web_client.application.app_context():
        other_user = routes.csrf_signer().dumps("other-user")
        with patch("itsdangerous.timed.time.time", return_value=0):
            expired = routes.csrf_signer().dumps("research-user")
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        for token in (other_user, expired, "tampered." + web_client.csrf_token):
            response = web_client.post("/api/ai/user-research/analyze", headers={"X-Research-CSRF": token}, json={"question": "棕毛"})
            assert response.status_code == 403


def test_manual_import_then_analysis_and_delete(web_client):
    headers = {"X-Research-CSRF": web_client.csrf_token}
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        result = web_client.post("/api/ai/user-research/import", headers=headers, json={
            "title": "棕毛调研", "kind": "调研", "url": "https://a.feishu.cn/docx/test", "content": "用户喜欢棕毛的自然感。"})
        assert result.status_code == 201
        answer = web_client.post("/api/ai/user-research/analyze", headers=headers, json={"question": "棕毛"})
        assert answer.status_code == 200 and answer.json["sources"]
        assert web_client.delete("/api/ai/user-research/sources/" + result.json["source_id"], headers=headers).status_code == 200
        assert web_client.get("/api/ai/user-research/library").json["sources"] == []


def test_docx_text_and_oversized_zip():
    blob = BytesIO()
    with ZipFile(blob, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>深访原文</w:t></w:r></w:p></w:body></w:document>')
    blob.seek(0)
    assert "深访原文" in routes.file_text(FileStorage(blob, filename="interview.docx"))
    with pytest.raises(ValueError, match="12 MB"):
        routes.file_text(FileStorage(BytesIO(b"x" * (12 * 1024 * 1024 + 1)), filename="big.txt"))
