from unittest.mock import patch

import pytest

from test_research_agent import knowledge, web_client
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_knowledge import questionnaire_submissions


def metadata(*tables):
    return {"format": "bitable", "tables": [{"name": name, "records": count} for name, count in tables]}


def test_submission_count_excludes_reviews_rewards_and_other_research(knowledge):
    knowledge.save(title="弯弧梗调研", url="https://a.feishu.cn/base/example", kind="调研", content="问卷结果和评论",
                   metadata=metadata(("问卷结果", 26), ("弯弧梗评论", 35), ("问卷中奖记录", 5), ("Survey summary", 1)))
    counts = knowledge.sources()[0]["submissions"]
    assert counts["count"] == 26
    assert counts["tables"] == [{"name": "问卷结果", "records": 26}]
    assert counts["as_of"] and not counts["stale"]
    assert "未去重" in counts["note"]
    assert questionnaire_submissions({"kind": "深访", "metadata": metadata(("问卷", 1))}) is None


def test_multiple_result_tables_are_not_added_together():
    counts = questionnaire_submissions({"kind": "调研", "metadata": metadata(("Survey Responses", 6), ("问卷副本", 6))})
    assert counts["count"] is None
    assert len(counts["tables"]) == 2
    assert "不合并" in counts["note"]


def test_verified_excel_questionnaire_keeps_file_count_and_refresh_scope(knowledge):
    meta = {**metadata(("问卷回答", 3)), "format": "questionnaire_xlsx", "filename": "answers.xlsx"}
    knowledge.save(title="导入问卷回答", url="https://a.feishu.cn/docx/research", kind="调研",
                   content="已核对的三条问卷回答", metadata=meta)
    counts = knowledge.sources()[0]["submissions"]
    assert counts["count"] == 3 and counts["as_of"] and not counts["stale"]
    assert "导入文件" in counts["note"] and "重新导入" in counts["note"]


@pytest.mark.parametrize("value", [-1, True, "25", None])
def test_invalid_metadata_never_becomes_a_submission_total(value):
    counts = questionnaire_submissions({"kind": "调研", "metadata": metadata(("问卷", value))})
    assert counts["count"] is None and counts["tables"] == []


def test_unknown_is_not_zero_and_known_empty_can_be_zero(knowledge):
    key = knowledge.save(title="待接入问卷", url="https://a.feishu.cn/base/pending", kind="调研", status="unavailable")
    assert knowledge.sources()[0]["submissions"]["count"] is None
    knowledge.save(source_id=key, title="待接入问卷", url="https://a.feishu.cn/base/pending", kind="调研",
                   metadata=metadata(("问卷", 0)))
    counts = knowledge.sources()[0]["submissions"]
    assert counts["count"] == 0 and not counts["stale"]
    assert questionnaire_submissions({"kind": "调研", "metadata": {"format": "docx"}})["count"] is None
    assert questionnaire_submissions({"kind": "调研", "metadata": metadata(("数据表", 20))})["count"] is None


def test_failed_or_empty_refresh_keeps_old_count_and_marks_it_stale(knowledge):
    args = {"title": "棕毛问卷", "url": "https://a.feishu.cn/base/brown", "kind": "调研"}
    key = knowledge.save(**args, content="原来的问卷结果", metadata=metadata(("问卷", 5)))
    with knowledge.connect() as db:
        db.execute("UPDATE sources SET updated_at='2026-12-01T00:00:00+00:00' WHERE id=?", (key,))
    for fields in ({"status": "unavailable", "detail": "读取超时"}, {"metadata": metadata(("问卷", 0))}):
        knowledge.save(**args, **fields)
        counts = knowledge.sources()[0]["submissions"]
        assert counts["count"] == 5 and counts["stale"]
        assert counts["as_of"] == "2026-12-01T00:00:00+00:00"
    knowledge.save(**args, content="新问卷结果", metadata=metadata(("问卷", 8)))
    counts = knowledge.sources()[0]["submissions"]
    assert counts["count"] == 8 and not counts["stale"]
    assert counts["as_of"] != "2026-12-01T00:00:00+00:00"


def test_library_exposes_local_counts_without_calling_feishu(web_client):
    with web_client.application.app_context():
        routes.store().save(title="问卷", url="https://a.feishu.cn/base/example", kind="调研", content="完整问卷结果",
                            metadata=metadata(("问卷", 128)))
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "ok")), \
         patch.object(routes, "reader", side_effect=AssertionError("Library reads must stay local")):
        response = web_client.get("/api/ai/user-research/library")
    assert response.status_code == 200
    assert response.json["sources"][0]["submissions"]["count"] == 128
