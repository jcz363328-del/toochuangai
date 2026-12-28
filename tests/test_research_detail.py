"""Detailed answers use the original structure within the fast answer budget."""
import json
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

import pytest

from test_research_agent import add, knowledge, web_client  # noqa: F401
from test_research_statistics import survey
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_knowledge import analyze


def test_detail_scope_full_context_and_replay(web_client):
    app = web_client.application
    content = "棕毛试用记录。" + "".join(f"场景{i}的记录。" for i in range(100)) + "用户反馈：棕毛更自然，佩戴还需要练习。"
    with app.app_context():
        sid = routes.store().save(title="棕毛体验", kind="深访", url="https://example.org/detail", content=content)
        add(routes.store())
    point = {"text": "棕毛外观自然", "kind": "fact", "evidence_ids": ["E1"]}
    result = {"findings": [dict(point, text=f"反馈{i}") for i in range(6)],
              "actions": [dict(point, text=f"验证{i}") for i in range(4)], "gaps": ["甲", "乙", "丙", "丁"]}
    stream = app.extensions["research_chat_stream"] = Mock(return_value=json.dumps(result))

    def ask(**changes):
        return web_client.post("/api/ai/user-research/analyze", headers={"X-Research-CSRF": web_client.csrf_token},
                               json={"question": "棕毛体验怎么样？", "source_ids": [sid], "detailed": True, **changes})

    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        first = ask(request_id="detail", quick=False).json
        assert [len(first[key]) for key in ("findings", "actions", "gaps")] == [5, 3, 3]
        assert all(p["kind"] == "inference" for p in first["actions"])
        assert first["mode"] == "analysis" and "analysis_key" not in first
        messages = stream.call_args.args[0]
        assert "详细模式" in messages[0]["content"]
        assert [p["content"] for p in json.loads(messages[1]["content"])["evidence"]] == [content]
        assert 0 < stream.call_args.kwargs["budget"] <= routes.research_quick.ANSWER_BUDGET
        assert ask(request_id="detail").json == first
        assert ask(request_id="detail", detailed=False, quick=False).status_code == 409
        assert ask(quick=True).status_code == 400 and ask(detailed="true").status_code == 400
        repeated = ask().json
        assert repeated["reused"] and repeated["actions"] == first["actions"] and stream.call_count == 1
        detail = web_client.get("/api/ai/user-research/conversations/" + first["conversation_id"]).json
        assert detail["turns"][0]["scope"] == {"kind": "", "source_ids": [sid], "detailed": True}
        assert not ask(detailed=False, quick=False).json.get("reused")
        assert not ask(detailed=False, quick=True).json.get("reused")
        assert not ask(source_ids=[]).json.get("reused")
        with app.app_context():
            routes.store().save(source_id=sid, title="更新", url="https://example.org/detail", content="棕毛新反馈")
        assert not ask().json.get("reused")
        assert stream.call_count == 3


def test_detail_stream_ignores_late_results_and_preserves_checked_findings(knowledge):
    add(knowledge)
    release, finished = Event(), Event()
    previews = []

    def stream(messages, progress):
        text = '{"findings":[{"text":"喜欢自然感","kind":"fact","evidence_ids":["E1"]}'
        progress(text)
        progress(text + ',{"text":"有80%喜欢","kind":"fact","evidence_ids":["E1"]}')
        release.wait(2)
        text += ',{"text":"迟到的发现","kind":"fact","evidence_ids":["E1"]}]}'
        progress(text)
        finished.set()
        return text

    try:
        started = monotonic()
        result = analyze(knowledge, "棕毛反馈", None, stream_complete=stream, detail_deadline=started + .2,
                         lookup=lambda _: None, on_ready=previews.append)
        assert monotonic() - started < .9
    finally:
        release.set()
    assert finished.wait(1)
    assert [len(p["findings"]) for p in previews] == [0, 1]
    assert "80%" not in str(previews) + str(result) and "迟到" not in str(previews) + str(result)
    assert result["mode"] == "partial" and "analysis_key" not in result and "first_finding_ms" in result
    assert result["findings"][0]["text"] == "喜欢自然感"
    assert result["actions"][0]["origin"] == "rule"


@pytest.mark.parametrize("raw", ["{}", "invalid", '{"findings":[{"text":"编造占比99%","evidence_ids":["E1"]}]}'])
def test_detail_fallback_combines_verified_evidence_and_distinct_tests(knowledge, raw):
    add(knowledge)
    survey(knowledge)
    answer = analyze(knowledge, "棕毛问卷与深访中关于自然感的反馈", lambda _: raw,
                     detail_deadline=monotonic() + 1, lookup=lambda _: None)
    assert answer["mode"] == "local_analysis" and "analysis_key" not in answer and "99%" not in str(answer)
    assert "2/2" in answer["findings"][0]["text"] and answer["findings"][0]["statistic_ids"] == ["S1"]
    assert any("希望佩戴" in p["text"] for p in answer["findings"])
    assert len({p["text"] for p in answer["actions"]}) >= 2 and "多选" in answer["gaps"][-1]
    assert all(p["evidence_ids"] for p in answer["findings"] + answer["actions"])


def test_timed_detail_overlaps_retrieval_without_expanding_scope(knowledge):
    sid = add(knowledge)
    local, external = Event(), Event()
    retrieve = knowledge.retrieve

    def workbench(*args):
        external.set()
        local.wait(1)
        return [], []

    def library(*args, **kwargs):
        local.set()
        assert external.wait(.5)
        return retrieve(*args, **kwargs)

    with patch.object(knowledge, "retrieve", library):
        analyze(knowledge, "棕毛", lambda _: "{}", supplement=workbench, detail_deadline=monotonic() + 1)
    supplement = Mock()
    analyze(knowledge, "棕毛", lambda _: "{}", source_ids=[sid], supplement=supplement, detail_deadline=monotonic() + 1)
    supplement.assert_not_called()


def test_detail_does_not_treat_questions_as_user_feedback(knowledge):
    knowledge.save(title="棕毛提纲", kind="深访", url="https://example.org/questions", content="访谈员：棕毛佩戴是否方便？")
    answer = analyze(knowledge, "棕毛佩戴", lambda _: "{}", detail_deadline=monotonic() + 1)
    assert answer["mode"] == "evidence_only" and not answer["findings"] and not answer["actions"]


def test_compact_rows_use_exact_statistics_and_ignore_bad_references(knowledge):
    survey(knowledge)

    def complete(messages):
        ref = json.loads(messages[1]["content"])["statistics"][0]["evidence_id"]
        return json.dumps({"findings": [
            {"e": [ref], "f": "本题选择自然的记录较多", "a": "对照不同色号，追问选择原因"},
            {"e": [ref], "f": "占比99%"},
            {"e": ["E404"], "i": "伪造推断", "a": "伪造建议"},
            {"e": [True], "i": "错误编号"},
        ]})

    result = analyze(knowledge, "棕毛问卷中自然的占比", complete, detail_deadline=monotonic() + 1, lookup=lambda _: None)
    assert result["findings"][0]["statistic_ids"] == ["S1"] == result["actions"][0]["statistic_ids"]
    assert any("2/2" in p["text"] for p in result["findings"])
    assert "99%" not in str(result) and "伪造" not in str(result) and "错误编号" not in str(result)
    assert "analysis_key" not in result


@pytest.mark.parametrize("scenario", ["valid", "invalid", "deleted"])
def test_detail_continuation_is_scoped_validated_and_never_replaces_first_answer(web_client, monkeypatch, scenario):
    app = web_client.application
    monkeypatch.setattr(routes.research_deep, "DETAIL_FIRST_BUDGET", .18)
    with app.app_context():
        library = routes.store()
        sid = add(library)
    done, release = Event(), Event()
    attach = routes.ResearchHistory.attach_detail

    def tracked(*args):
        attach(*args)
        done.set()

    monkeypatch.setattr(routes.ResearchHistory, "attach_detail", tracked)

    def stream(messages, progress, budget):
        release.wait(3)
        return json.dumps({"findings": [
            {"e": ["E1" if scenario != "invalid" else "E404"], "f": "新增完整发现", "a": "比较不同光线下的选择"},
            {"e": "E1", "i": "可能与熟练度有关"},
        ], "gaps": ["还需要了解上手过程"]})

    provider = app.extensions["research_chat_stream"] = Mock(side_effect=stream)
    endpoint = "/api/ai/user-research/"
    headers = {"X-Research-CSRF": web_client.csrf_token}

    def ask(**overrides):
        return web_client.post(endpoint + "analyze", headers=headers, json={
            "question": "棕毛反馈", "source_ids": [sid], "detailed": True, "preview": True, **overrides,
        }).json

    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")):
        try:
            first = ask(request_id="expand")
            assert first["expanding"] and first["mode"] == "local_analysis"
            path = endpoint + "analysis-detail/" + first["turn_id"]
            assert web_client.get(path).json == {"pending": True}
            if scenario == "deleted":
                web_client.delete(endpoint + "conversations/" + first["conversation_id"], headers=headers)
        finally:
            release.set()
        assert done.wait(1)
        data = web_client.get(path).json
        assert not data["pending"] and "analysis_key" not in str(data)
        if scenario == "deleted":
            assert "answer" not in data and not web_client.get(endpoint + "conversations").json["conversations"]
            return
        assert data["answer"]["findings"] == first["findings"]
        if scenario == "invalid":
            assert "expanded" not in data["answer"] and "新增完整发现" not in str(data)
            assert not ask().get("reused")
            return
        full = data["answer"]["expanded"]
        assert full["findings"][0]["text"] == "新增完整发现"
        assert full["actions"][0]["text"] == "比较不同光线下的选择"
        assert ask()["reused"] and provider.call_count == 1
        assert ask(request_id="expand")["expanded"] == full
        app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": []}
        assert web_client.get(path).json["answer"]["mode"] == "access_changed"
        with web_client.session_transaction() as state:
            state["feishu_user_id"] = "different-account"
        assert "answer" not in web_client.get(path).json
