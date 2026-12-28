"""Exercise the approved model endpoint without sending any study material to a live service."""

import json
from unittest.mock import Mock, patch

import pytest
import requests
from test_research_agent import add, web_client  # noqa: F401

from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部 import research_spark


@pytest.fixture
def spark_client(web_client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SPARK_API_KEY", "test-spark-key")
    monkeypatch.delenv("SPARK_BASE_URL", raising=False)
    monkeypatch.delenv("SPARK_MODEL", raising=False)
    with web_client.application.app_context():
        source = add(routes.store())
        routes.store().save(
            title="无关材料", url="https://company.feishu.cn/docx/Another", content="棕毛另外的无关材料"
        )
    with (
        patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")),
        patch.object(requests.Session, "post", autospec=True) as upstream,
    ):
        upstream.return_value = Mock(status_code=200)
        upstream.return_value.json.return_value = {
            "choices": [
                {"message": {"content": '{"findings":[{"text":"喜欢自然感","evidence_ids":["E1"]}]}'}}
            ]
        }

        def ask(**overrides):
            params = {"model": "spark", "question": "棕毛需求", "source_ids": [source], **overrides}
            return web_client.post(
                "/api/ai/user-research/analyze",
                headers={"X-Research-CSRF": web_client.csrf_token},
                json=params,
            )

        yield web_client, ask, upstream


def test_spark_scope_replay_and_model_switch(spark_client):
    client, ask, upstream = spark_client
    page = client.get("/ai/user-research")
    assert b'"sparkConfigured": true' in page.data and b"test-spark-key" not in page.data
    result = ask(request_id="same")
    assert result.status_code == 200 and result.json["mode"] == "analysis"
    assert result.json["elapsed_ms"] >= 0
    assert ask(request_id="same").json == result.json
    assert ask(model="default", request_id="same").status_code == 409
    upstream.assert_called_once()
    args, kwargs = upstream.call_args
    assert not args[0].trust_env and args[1] == research_spark.spark.BASE_URL + "/chat/completions"
    assert not kwargs["allow_redirects"] and kwargs["headers"]["Authorization"] == "Bearer test-spark-key"
    body = kwargs["json"]
    assert body["model"] == "gpt-oss:120b" and body["reasoning_effort"] == "low"
    assert body["response_format"] == {"type": "json_object"}
    sent = json.loads(body["messages"][1]["content"])
    assert len(sent["evidence"]) == 1 and "无关材料" not in str(sent)
    cid = result.json["conversation_id"]
    assert ask(model="default", conversation_id=cid).status_code == 200
    turns = client.get("/api/ai/user-research/conversations/" + cid).json["turns"]
    assert [t["scope"].get("model", "default") for t in turns] == ["spark", "default"]
    client.application.extensions["research_chat_complete"].assert_called_once()


def test_spark_rejects_invalid_selection_and_respects_access(spark_client):
    client, ask, upstream = spark_client
    for model in ("https://invalid.example", [], None, "gpt-oss:120b"):
        assert ask(model=model).status_code == 400
    assert ask(source_ids=["unknown"]).status_code == 403
    assert client.post("/api/ai/user-research/analyze", json={"model": "spark"}).status_code == 403
    upstream.assert_not_called()


def test_detail_spark_keeps_full_generation_limit_with_short_timeout(spark_client):
    _, ask, upstream = spark_client
    upstream.return_value.headers = {"Content-Type": "application/json"}
    result = ask(request_id="detail", detailed=True).json
    assert result["mode"] == "analysis" and result["findings"][0]["text"] == "喜欢自然感"
    call = upstream.call_args.kwargs
    assert call["json"]["stream"] and call["json"]["max_tokens"] == 3200
    assert 0 < call["timeout"][1] <= routes.research_quick.ANSWER_BUDGET
    assert "详细模式" in call["json"]["messages"][0]["content"]


def test_spark_stream_reads_only_visible_content_and_finishes(spark_client):
    _, ask, upstream = spark_client
    response = upstream.return_value
    response.headers = {"Content-Type": "text/event-stream; charset=utf-8"}
    content = '{"findings":[{"kind":"fact","text":"喜欢自然感","evidence_ids":["E1"]}]}'

    def event(delta):
        return ("data: " + json.dumps({"choices": [{"delta": delta}]})).encode()

    response.iter_lines.return_value = [
        b": hello", event({"reasoning_content": "not for display"}), event({"content": content[:18]}),
        event({"content": content[18:]}), b"data: [DONE]",
    ]
    data = ask(request_id="stream", preview=True).json
    assert upstream.call_args.kwargs["json"]["stream"] is True
    assert data["mode"] == "analysis" and data["findings"][0]["text"] == "喜欢自然感"
    assert "not for display" not in str(data)
    assert "first_finding_ms" in data
    response.close.assert_called_once()
    response.iter_lines.return_value = [event({"content": content[:18]})]
    failure = ask(question="棕毛反馈", request_id="interrupted", preview=True).json
    assert failure["mode"] == "evidence_only" and not failure["findings"]


@pytest.mark.parametrize("setting", ["SPARK_API_KEY", "SPARK_BASE_URL", "SPARK_MODEL"])
def test_missing_or_wrong_config_never_forwards_evidence(spark_client, monkeypatch, setting):
    client, ask, upstream = spark_client
    monkeypatch.setenv(setting, "" if setting == "SPARK_API_KEY" else "wrong")
    assert b'"sparkConfigured": false' in client.get("/ai/user-research").data
    result = ask().json
    assert result["mode"] == "evidence_only" and "尚未配置" in result["gaps"][0]
    upstream.assert_not_called()
    client.application.extensions["research_chat_complete"].assert_not_called()


def test_spark_failures_keep_evidence_without_changing_provider(spark_client):
    client, ask, upstream = spark_client
    for status, tip in [(401, "鉴权"), (429, "正忙"), (503, "暂不可用")]:
        upstream.return_value.status_code = status
        result = ask().json
        assert result["mode"] == "evidence_only" and result["sources"] and tip in result["gaps"][0]
    upstream.side_effect = requests.Timeout("private diagnostic")
    result = ask().json
    assert "超时" in result["gaps"][0] and "private diagnostic" not in str(result)
    client.application.extensions["research_chat_complete"].assert_not_called()
