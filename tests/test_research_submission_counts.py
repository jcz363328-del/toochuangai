from threading import Barrier
from unittest.mock import Mock, call, patch

import pytest
import requests

from test_research_agent import knowledge, web_client
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_access import ResearchAccess
from Department.流程与AI部.research_feishu import FeishuResearchReader, SourceError, sync_catalog
from Department.流程与AI部.research_knowledge import DEFAULT_CATALOG, finished, questionnaire_submissions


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
        compact = web_client.get("/api/ai/user-research/library?compact=1").json
    assert response.status_code == 200
    assert response.json["sources"][0]["submissions"]["count"] == 128
    assert compact["sources"][0]["submissions"]["count"] == 128
    assert "metadata" not in compact["sources"][0] and "metadata" in response.json["sources"][0]


def test_counts_only_read_one_row_of_result_tables_and_honor_table_filter():
    reader = FeishuResearchReader(lambda: "test")
    reader.pages = Mock(return_value=[{"table_id": "one", "name": "问卷"},
                                      {"table_id": "two", "name": "问卷中奖"},
                                      {"table_id": "three", "name": "Survey Responses"}])
    reader.get = Mock(return_value={"total": 2505, "items": [{}], "has_more": True})
    url = "https://a.feishu.cn/base/abc"
    assert reader.submission_counts(url) == [{"name": "问卷", "records": 2505},
                                             {"name": "Survey Responses", "records": 2505}]
    reader.pages.assert_called_once_with("/bitable/v1/apps/abc/tables", limit=100)
    assert reader.get.call_args_list == [call(f"/bitable/v1/apps/abc/tables/{t}/records", {"page_size": 1})
                                         for t in ("one", "three")]
    reader.get.return_value = {"total": 0, "items": [], "has_more": False}
    assert reader.submission_counts(url + "?table=one") == [{"name": "问卷", "records": 0}]
    for bad in ({}, {"total": -1}, {"total": True}, {"total": 0, "items": [{}]}, {"total": 0, "has_more": True}):
        reader.get.return_value = bad
        with pytest.raises(SourceError):
            reader.submission_counts(url)


def test_count_retries_only_the_timed_out_request_and_resets_timeout():
    def response(**data):
        result = Mock(status_code=200)
        result.json.return_value = {"code": 0, "data": data}
        return result

    http = Mock()
    reader = FeishuResearchReader(lambda: "test", http=http)
    http.get.side_effect = [response(items=[{"table_id": "one", "name": "问卷"}]),
                            requests.Timeout(), response(total=73), requests.Timeout()]
    assert reader.submission_counts("https://a.feishu.cn/base/abc") == [{"name": "问卷", "records": 73}]
    assert http.get.call_count == 3 and http.get.call_args_list[1] == http.get.call_args_list[2]
    with pytest.raises(SourceError):
        reader.get("/other")
    assert http.get.call_count == 4
    assert http.get.call_args.kwargs["timeout"] == (8, 25)


def entry(key, stage, kind="调研", linked=True):
    return dict(source_id=key, title=key, kind=kind, stage=stage, linked=linked, project_group="COMMON",
                url=f"https://a.feishu.cn/base/{key}")


def seed(knowledge, key, stage):
    item = entry(key, stage)
    knowledge.save(source_id=key, title=key, url=item["url"], stage=stage, kind="调研",
                   origin="catalog:" + DEFAULT_CATALOG, content="旧内容", metadata=metadata(("问卷", 3)))


def test_catalog_tags_follow_current_directory_even_for_closed_documents(knowledge):
    reader = Mock()
    item = dict(entry("study", "已完成"), topic="簇毛", subtopic="棕毛")
    reader.catalog.return_value = [item]
    reader.read.return_value = ("问卷已归档", metadata(("问卷", 7)))
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    snapshot = knowledge.snapshot("study")
    assert snapshot
    for topic, subtopic in [("簇毛", "棕毛"), ("用户画像", "私域用户"), ("用户画像", "")]:
        item.update(topic=topic, subtopic=subtopic)
        sync_catalog(knowledge, reader, knowledge.start_job()[0])
        row = knowledge.sources()[0]
        assert (row["topic"], row["subtopic"]) == (topic, subtopic)
        assert row["submissions"]["count"] == 7
        assert knowledge.snapshot("study") == snapshot
    reader.read.assert_called_once()


def test_counts_publish_before_content_and_skip_finished_but_update_permissions(knowledge):
    assert all(finished(s) for s in ("已结束", "已完成", " 结项 ", "已归档", "已关闭（终止）", "Completed"))
    assert not any(finished(s) for s in ("未完成", "已暂停", "进行中", "待结束", ""))
    seed(knowledge, "old", "已完成")
    seed(knowledge, "active", "进行中")
    seed(knowledge, "closing", "进行中")
    previous = knowledge.snapshot("active")
    reader = Mock()
    reader.catalog.return_value = [entry("old", "已完成"), entry("closing", "已结束"),
                                   entry("active", "进行中"), entry("paused", "已暂停"),
                                   entry("empty", "排队中", linked=False), entry("other", "进行中", "深访")]
    barrier = Barrier(2, timeout=5)

    def count(url):
        barrier.wait()
        return metadata(("问卷", 10))["tables"]

    reader.submission_counts.side_effect = count
    def read(url):
        if url.endswith("/active"):
            rows = {s["id"]: s for s in knowledge.sources()}
            job = knowledge.latest_job()
            assert job["state"] == "running" and job["progress"] == job["total"] == 2
            assert job["stats"] == dict(phase="content", closed=2, refreshed=2, content_done=0, content_total=4)
            assert rows["active"]["submissions"]["count"] == rows["paused"]["submissions"]["count"] == 10
            assert rows["active"]["submissions"]["live"] and rows["paused"]["status"] == "pending"
            assert rows["old"]["submissions"]["count"] == 3 and rows["old"]["sync_status"] == "ready"
            assert knowledge.snapshot("active") == previous
        return "新内容", metadata(("问卷", 11))

    reader.read.side_effect = read
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    assert knowledge.latest_job()["state"] == "done"
    assert knowledge.latest_job()["stats"]["content_done"] == 4
    assert sorted(c.args[0].split("/")[-1] for c in reader.submission_counts.call_args_list) == ["active", "paused"]
    assert [c.args[0].split("/")[-1] for c in reader.read.call_args_list] == ["active", "paused", "other", "closing"]
    assert ResearchAccess(knowledge).source_groups()["old"]["group"] == "COMMON"
    assert knowledge.snapshot("old")["content"] == "旧内容"
    assert knowledge.snapshot("closing")["content"] == "新内容"
    updated = next(s for s in knowledge.sources() if s["id"] == "active")["submissions"]
    assert updated["count"] == 11 and not updated.get("live")
    reader.catalog.return_value = reader.catalog.return_value[:2]
    reader.reset_mock()
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    assert knowledge.latest_job()["state"] == "done" and knowledge.latest_job()["total"] == 0
    reader.submission_counts.assert_not_called()
    reader.read.assert_not_called()


def test_failed_content_keeps_fast_count_and_failed_count_never_becomes_zero(knowledge):
    seed(knowledge, "old", "进行中")
    reader = Mock()
    reader.catalog.return_value = [entry("old", "进行中"), entry("new", "进行中")]
    reader.submission_counts.side_effect = lambda url: [] if url.endswith("/old") else metadata(("问卷", 21))["tables"]
    reader.read.side_effect = SourceError("超时")
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    rows = {s["id"]: s for s in knowledge.sources()}
    assert knowledge.latest_job()["stats"]["refreshed"] == 1
    assert rows["old"]["submissions"]["count"] == 3 and rows["old"]["submissions"]["stale"]
    assert knowledge.snapshot("old")["content"] == "旧内容"
    assert rows["new"]["status"] == "unavailable"
    first = rows["new"]["submissions"]
    assert first["count"] == 21 and not first["stale"] and first["live"]
    reader.submission_counts.side_effect = SourceError("读取失败")
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    assert knowledge.latest_job()["state"] == "done"
    assert next(s for s in knowledge.sources() if s["id"] == "new")["submissions"] == dict(first, stale=True)


def test_interrupted_final_download_is_retried_without_counting_closed(knowledge):
    seed(knowledge, "closing", "进行中")
    item = entry("closing", "已完成")
    knowledge.prepare_catalog([item], "catalog:" + DEFAULT_CATALOG)
    reader = Mock()
    reader.catalog.return_value = [item]
    reader.read.return_value = "最终内容", metadata(("问卷", 5))
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    reader.submission_counts.assert_not_called()
    reader.read.assert_called_once()
    assert knowledge.snapshot("closing")["content"] == "最终内容"


def test_newly_linked_questionnaire_gets_fast_count_before_first_archive(knowledge):
    reader = Mock()
    item = entry("new", "进行中")
    reader.catalog.return_value = [dict(item, linked=False, url=DEFAULT_CATALOG)]
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    assert knowledge.latest_job()["total"] == 0
    reader.catalog.return_value = [item]
    reader.submission_counts.return_value = metadata(("问卷", 12))["tables"]
    reader.read.side_effect = SourceError("暂无原文")
    sync_catalog(knowledge, reader, knowledge.start_job()[0])
    row = knowledge.sources()[0]
    assert knowledge.latest_job()["stats"]["refreshed"] == 1
    assert row["url"] == item["url"] and row["submissions"]["count"] == 12
