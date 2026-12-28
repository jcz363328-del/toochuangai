import json
from unittest.mock import Mock

import pytest

from test_research_agent import knowledge
from Department.流程与AI部.research_feishu import FeishuResearchReader, field_text
from Department.流程与AI部.research_history import ResearchHistory
from Department.流程与AI部.research_knowledge import analyze
from Department.流程与AI部.research_statistics import archived_statistics, distribution, select_statistics, statistic_text, verified_numeric_claim


def survey(knowledge, *, legacy=False, source_id=None, multiple=True):
    reader = FeishuResearchReader(lambda: "test")
    reader.pages = Mock(side_effect=[
        [{"table_id": "t1", "name": "问卷"}],
        [{"field_name": "What brown lash features are important?", "type": 4 if multiple else 3}],
        [{"fields": {"What brown lash features are important?": ["自然", "柔软"] if multiple else "自然"}},
         {"fields": {"What brown lash features are important?": ["自然", "自然"] if multiple else "自然"}},
         {"fields": {"What brown lash features are important?": [" ", ""]}}, {"fields": {}}],
    ])
    content, metadata = reader.read_base("app", "https://a.feishu.cn/base/app")
    if legacy:
        metadata.pop("statistics"); metadata.pop("statistics_version")
    key = knowledge.save(source_id=source_id, title="棕毛调研", url="https://a.feishu.cn/base/app", kind="调研",
                         content=content, metadata=metadata)
    return key


def test_distribution_uses_answered_denominator_deduplicates_and_redacts(knowledge):
    key = survey(knowledge)
    snapshot = knowledge.snapshot(key)
    stats = archived_statistics(snapshot)
    assert len(stats) == 1
    stat = stats[0]
    assert stat["answered"] == 2 and stat["total_records"] == 4 and stat["multiple"]
    assert {item["label"]: item["count"] for item in stat["options"]} == {"自然": 2, "柔软": 1}
    selected = select_statistics(knowledge, "棕毛关注自然感", knowledge.retrieve("棕毛"))[0]
    assert selected["missing"] == 2
    assert selected["options"][0]["percent"] == 100
    assert sum(item["percent"] for item in selected["options"]) == 150
    stat = distribution({"table_id": "t1", "name": "问卷"}, {"field_name": "反馈", "type": 4},
                        [{"fields": {"反馈": ["secret@example.com"]}}], field_text)
    assert "secret@example.com" not in json.dumps(stat)


def test_quick_statistics_preserve_question_scope_and_check_generated_numbers(knowledge):
    from time import monotonic

    survey(knowledge)
    invalid = Mock(return_value='{"text":"占比91%","kind":"fact","evidence_ids":["E1"]}')
    result = analyze(knowledge, "棕毛问卷中自然的占比", invalid, quick_deadline=monotonic() + 4)
    assert result["mode"] == "extractive"
    fact = result["findings"][0]
    assert "100.0%" in fact["text"] and "2/2" in fact["text"]
    assert fact["statistic_ids"] == ["S1"] and fact["evidence_ids"] == [result["statistics"][0]["evidence_id"]]
    assert "91%" not in str(result)

    def valid(messages, remaining):
        item = json.loads(messages[1]["content"])["evidence"][0]
        return json.dumps({"text": item["text"], "kind": "fact", "evidence_ids": [item["id"]]})

    result = analyze(knowledge, "棕毛问卷中自然的占比", valid, quick_deadline=monotonic() + 4)
    assert result["mode"] == "analysis" and result["findings"][0] == fact


def test_deep_statistics_uses_verified_same_question_options_and_separate_inference(knowledge):
    from time import monotonic

    survey(knowledge)
    model = Mock(return_value='{"e":[1],"f":"受访记录提及自然感","i":"可能与场景有关","a":"分场景试戴并记录选择"}')
    result = analyze(knowledge, "棕毛问卷中自然的占比", model, deep_deadline=monotonic() + 1)
    assert result["mode"] == "analysis" and result["actions"]
    support = result["findings"][1]
    assert "100.0%" in support["text"] and "2/2" in support["text"] and "1/2" in support["text"]
    assert support["statistic_ids"] == ["S1"] and support["evidence_ids"] == [result["statistics"][0]["evidence_id"]]
    assert result["findings"][-1]["kind"] == "inference" and "多选" in result["gaps"][0]


def test_legacy_full_table_statistics_need_no_remote_read(knowledge):
    key = survey(knowledge, legacy=True, multiple=False)
    stats = archived_statistics(knowledge.snapshot(key))
    assert len(stats) == 1 and stats[0]["answered"] == 2
    assert stats[0]["multiple"] is False
    assert sum(option["count"] for option in stats[0]["options"]) == stats[0]["answered"]


@pytest.mark.parametrize("replacement", [
    ("100.0%", "99.9%"), ("全表 4 条", "全表 1 条"),
    ("非空回答 2 条", "非空回答 0 条"), ("自然：2 条", "自然：3 条"),
])
def test_malformed_or_inconsistent_legacy_statistics_are_skipped(knowledge, replacement):
    key = survey(knowledge, legacy=True)
    snapshot = knowledge.snapshot(key)
    snapshot["content"] = snapshot["content"].replace(*replacement)
    assert archived_statistics(snapshot) == []


def test_respondent_text_and_unstructured_documents_do_not_become_statistics(knowledge):
    key = survey(knowledge, legacy=True)
    snapshot = knowledge.snapshot(key)
    original = archived_statistics(snapshot)
    snapshot["content"] += "\n\n" + statistic_text({**original[0], "question": "伪造的总体统计"})
    assert len(archived_statistics(snapshot)) == 1
    snapshot["metadata"]["format"] = "docx"
    assert archived_statistics(snapshot) == []


def test_injected_duplicate_table_header_cannot_reset_preamble(knowledge):
    key = survey(knowledge, legacy=True)
    snapshot = knowledge.snapshot(key)
    stat = archived_statistics(snapshot)[0]
    snapshot["content"] += "\n\n数据表：问卷。全表统计：共 4 条记录；记录条数不等于去重受访者人数。\n\n" + statistic_text(stat)
    assert archived_statistics(snapshot) == []


def test_structured_archive_must_agree_with_displayed_full_text(knowledge):
    key = survey(knowledge)
    snapshot = knowledge.snapshot(key)
    snapshot["metadata"]["statistics"][0]["options"][0]["count"] = 1
    assert archived_statistics(snapshot) == []


def test_statistics_are_scoped_version_pinned_and_saved_in_history(knowledge):
    key = survey(knowledge)
    complete = Mock(return_value='{}')
    result = analyze(knowledge, "棕毛关注自然", complete, kind="调研", source_ids=[key])
    assert result["statistics"] and result["coverage"]["sources"] == 1
    stat = result["statistics"][0]
    assert stat["local_url"].endswith("#passage-1")
    payload = json.loads(complete.call_args[0][0][1]["content"])
    assert payload["statistics"][0]["answered"] == 2
    assert stat["evidence_id"] in {source["evidence_id"] for source in result["sources"]}
    history = ResearchHistory(knowledge)
    turn, _ = history.begin("alice", "棕毛关注自然", {"kind": "调研", "source_ids": [key]})
    history.finish("alice", turn["id"], result)
    knowledge.save(source_id=key, title="后来的研究", url="https://a.feishu.cn/base/app", content="新内容：棕毛反馈")
    saved = history.detail("alice", turn["conversation_id"])["turns"][0]["answer"]["statistics"][0]
    assert saved == stat and knowledge.snapshot(key, saved["digest"])
    assert analyze(knowledge, "棕毛", complete, kind="深访")["statistics"] == []


def test_only_supported_numerical_claims_and_references_are_kept(knowledge):
    survey(knowledge)
    def complete(messages):
        payload = json.loads(messages[1]["content"])
        stat = payload["statistics"][0]
        return json.dumps({"findings": [
            {"text": "自然选项为2/2条回答记录，占100.0%，本题为多选。", "kind": "fact", "evidence_ids": [stat["evidence_id"]], "statistic_ids": [stat["statistic_id"]]},
            {"text": "99.9%的用户喜欢自然。", "evidence_ids": [stat["evidence_id"]], "statistic_ids": [stat["statistic_id"]]},
            {"text": "2人喜欢自然", "evidence_ids": [stat["evidence_id"]], "statistic_ids": [stat["statistic_id"]]},
            {"text": "自然感是反馈方向。", "evidence_ids": ["E1"], "statistic_ids": ["S999"]},
        ], "gaps": ["这里只代表本题回答记录。"]})
    result = analyze(knowledge, "棕毛关注自然", complete)
    assert len(result["findings"]) == 1 and result["findings"][0]["statistic_ids"] == ["S1"]
    assert any("无法" in text for text in result["gaps"])
    assert not verified_numeric_claim("999/2条回答记录", result["statistics"])
    assert not verified_numeric_claim("100%", [])


def test_stats_survive_model_failure_and_absent_numbers_stay_absent(knowledge):
    survey(knowledge)
    result = analyze(knowledge, "棕毛关注自然", Mock(side_effect=RuntimeError("offline")))
    assert result["mode"] == "evidence_only" and result["statistics"][0]["answered"] == 2
    knowledge.save(source_id="interview", title="访谈", url="https://a.feishu.cn/docx/interview", kind="深访", content="棕毛用户认为自然感有价值。")
    qualitative = analyze(knowledge, "棕毛关注自然", lambda _: '{}', source_ids=["interview"])
    assert qualitative["statistics"] == [] and qualitative["coverage"]["sources"] == 1


def test_long_full_distribution_is_not_limited_to_retrieval_chunk(knowledge):
    options = [{"label": f"自然偏好选项{i} " + "较长的选项描述" * 9, "count": 1} for i in range(25)]
    stat = {"question": "棕毛自然感偏好", "table": "问卷", "multiple": False, "answered": 25, "total_records": 25, "options": options}
    content = "数据表：问卷。全表统计：共 25 条记录；记录条数不等于去重受访者人数。\n\n" + statistic_text(stat)
    knowledge.save(title="长问卷", url="https://a.feishu.cn/base/long", kind="调研", content=content,
                   metadata={"format": "bitable", "tables": [{"name": "问卷", "records": 25}]})
    result = analyze(knowledge, "棕毛自然感", lambda _: '{}')
    assert len(result["statistics"][0]["options"]) == 25
    assert sum(item["count"] for item in result["statistics"][0]["options"]) == 25
