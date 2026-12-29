"""Research decision and hand-off tests. All database writes use connection-local SQL tables."""
from io import BytesIO
import os
from unittest.mock import Mock, patch

import pytest

from test_research_agent import web_client  # noqa: F401
from test_research_workbench import isolated
from Department.流程与AI部 import research_agent as routes, research_workbench as wb
from Department.流程与AI部 import research_recruit as recruit
from Department.流程与AI部.research_decision import assess, profile_segments
from Department.流程与AI部.research_reports import linked_rows


def statistic(label="睫毛风格偏好", n=10):
    return dict(question=label, table="答卷", source_id="a", title="睫毛风格调研", stage="已完成",
                evidence_id="E1", answered=n, multiple=False, total_records=n, missing=0,
                options=[{"label": "自然", "count": n, "percent": 100}])


def test_decision_requires_direct_evidence_and_stated_denominator():
    question = "偏好自然睫毛风格的占比是多少？"
    d = assess(question, [], [statistic()])
    assert d["status"] == "sufficient" and "10/10" in d["conclusion"]
    assert d["basis"][0]["id"] == "E1" and d["recommendation"]
    for s in (statistic(n=3), dict(statistic(), stage="进行中")):
        d = assess(question, [], [s])
        assert d["status"] == "partial" and d["questions"] and d["gaps"]
    for prompt in ("美国新手偏好哪种睫毛风格？", "自然款能否提高购买率？", "自然款什么价格可以接受？",
                   "美国用户多久打一次高尔夫？"):
        d = assess(prompt, [], [statistic("美国用户的睫毛风格偏好")])
        assert d["status"] != "sufficient" and d["questions"]
    assert assess(question, [], [statistic()], unavailable=True)["status"] == "unavailable"
    assert assess(question, [], [statistic()], audience="英国用户")["status"] == "partial"


def test_feedback_independent_sources_and_unknowns():
    docs = [dict(source_id="a", evidence_id="E1", title="弯梗深访", kind="深访", stage="已完成",
                 content="弯梗佩戴时会卡眼角，长时间佩戴不舒服。"),
            dict(source_id="a", evidence_id="E2", title="弯弧梗访谈", kind="深访", stage="已完成",
                 content="弯弧梗不贴合我的眼型，眼尾容易翘起。")]
    q = "弯弧梗有哪些痛点？"
    assert assess(q, docs, [])["status"] == "partial"
    docs[1]["source_id"] = "b"
    d = assess(q, docs, [])
    assert d["status"] == "sufficient" and len(d["basis"]) == 2
    assert assess("弯弧梗的定价多少？", docs, [])["status"] != "sufficient"
    weak = dict(docs[0], archived="样本不足，尚待验证。")
    assert assess(q, [weak], [])["status"] == "partial"


def test_question_plan_guards_and_table_restrictions():
    assert not recruit.equivalent("过去30天有没有用过睫毛胶水", "过去90天有没有用过睫毛胶水")
    assert not recruit.equivalent("过去30天有没有用过睫毛胶水", "过去30天有没有用过睫毛胶水不")
    assert recruit._canonical("1. 你最喜欢哪种假睫毛风格？") == recruit._canonical("请问您最喜欢哪种假睫毛风格")
    reader = Mock()
    reader.resolve.return_value = "base", "demo", ""
    reader._tables.return_value = "/base", [{"table_id": "tblDemo", "name": "中奖名单"}]
    with pytest.raises(wb.Problem):
        linked_rows(reader, "https://test.feishu.cn/base/Test?table=tblDemo")
    reader.pages.assert_not_called()


def test_marginal_counts_are_never_a_joint_segment():
    tags = {k: {"label": label, "aliases": [], "is_private": False}
            for k, label in (("H", "国家"), ("BT", "阶段"), ("V", "睫毛风格"))}
    # 7 American and 6 beginner users out of 10, but only 3 are both.
    groups = {"H": (127, {"美国": 127}), "BT": (1008, {"新手": 1008}),
              "V": (1023, {"自然": 1023})}
    q = "美国新手偏好哪种睫毛风格？"
    with patch("Department.流程与AI部.research_decision.profile_index", return_value=(10, groups)):
        assert not profile_segments(None, None, tags, q)
        groups["BT"] = (63, {"新手": 63})
        _, _, total, answered, opts, cohort = profile_segments(None, None, tags, q)[0]
        assert total == answered == cohort["count"] == opts["自然"] == 6
        groups["V"] = (1023, {"自然": 63})
        cols = profile_segments(None, None, tags, "美国用户偏好自然睫毛风格的占比是多少？")
        _, label, total, answered, opts, cohort = next(row for row in cols if row[0] == "V")
        assert "美国" in label and total == answered == 7 and opts["自然"] == cohort["count"] == 6
    groups = recruit.target_groups("美国或英国新手")
    assert not recruit.fits_groups(groups, {"H": "美国"}, tags)
    assert recruit.fits_groups(groups, {"H": "英国", "BT": "新手"}, tags)


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
def test_decision_delivery_reuse_and_recruitment(web_client):  # noqa: F811
    client = web_client
    app = client.application
    prefix = "/api/ai/user-research/workbench/"
    headers = {"X-Research-CSRF": client.csrf_token}
    names = [wb.AI]
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": names}

    def post(action, status=200, **data):
        args = {"data": data} if "file" in data else {"json": data}
        r = client.post(prefix + action, **args, headers=headers)
        assert r.status_code == status, (action, r.status_code, r.json)
        return r.json

    def read(action, **data):
        r = client.get(prefix + action, query_string=data)
        assert r.status_code == 200, (action, r.status_code, r.json)
        return r.json

    url = "https://test.feishu.cn/base/Test?table=tblTest"
    question = "美国用户偏好的睫毛风格是什么？"
    form = dict(title="睫毛风格", details=question, department="彩妆品类事业部", kind="深访",
                target_count=5, budget="10", request_id="qa-cycle", audience="美国用户")
    reader = Mock()
    reader.resolve.return_value = "base", "Test", ""
    reader._tables.return_value = "/api/base", [{"table_id": "tblTest", "name": "访谈结果"}]
    rows = [{"record_id": f"r{i}", "fields": {"IG": f"tester_{i}", "地区": "美国", "睫毛风格": "自然",
             "睫毛痛点": "眼尾容易翘起，这里是保密的访谈原话", "你在哪种场景使用？": "通勤"}} for i in range(5)]
    reader.pages.side_effect = lambda path, **kw: ([{"field_name": q} for q in rows[0]["fields"]]
                                                   if path.endswith("/fields") else rows)
    with (
        isolated() as factory,
        patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")),
        patch.object(routes, "reader", return_value=reader),
    ):
        app.extensions["research_workbench_db"] = factory
        names[:] = [form["department"]]
        post("assess", 403, details=question, scope={"source_ids": ["unknown"]})
        first = post("submit", **form)
        assert first["decision"]["status"] == "insufficient"
        pid = first["id"]
        names[:] = [wb.AI]
        post("progress", event="start", id=pid, source_url=url)
        finish = dict(id=pid, event="finish", source_url=url, sync_results=True, valid_count=5)
        post("progress", 409, **dict(finish, source_url=url + "2"))
        reader.pages.assert_not_called()
        post("progress", 400, **dict(finish, valid_count=6))
        assert read("project", id=pid)["metrics"]["imported"] == 0
        assert read("project", id=pid)["project"]["status"] == "active"
        delivery = post("progress", **finish)["delivery"]
        assert delivery["linked"] == delivery["pending"] == 5
        assert delivery["department"] == form["department"]
        study = read("project", id=pid)
        assert study["project"]["valid_count"] == study["metrics"]["imported"] == 5
        assert study["stats"]["睫毛风格偏好"]["values"]["自然"] == 5
        memo = study["project"]["conclusion"]
        assert "【判断依据】" in memo and "【适用人群】" in memo and "自然" in memo and "tester" not in memo
        assert "眼头、眼尾与贴合度" in memo and "保密的访谈原话" not in memo
        assert post("assess", details="睫毛痛点有哪些？")["basis"]
        pending = read("pending", id=pid)["rows"]
        uid = pending[0]["user_id"]
        assert read("person", id=uid)["fields"]["V"] == "自然"
        for item in pending:
            post("confirm", id=pid, response_id=item["id"], code="AE", question="你在哪种场景使用？", value="日常通勤")
        assert read("project", id=pid)["stats"]["睫毛佩戴场景"]["values"] == {"日常通勤": 5}
        assert "日常通勤" in str(post("assess", details="睫毛佩戴场景是什么？")["basis"])
        names[:] = [form["department"]]
        assert read("overview")["projects"][0]["conclusion"] == memo
        answer = post("assess", details=question)
        assert answer["status"] == "sufficient" and answer["segments"][0]["count"] == 5
        assert all("tester_" not in str(row) for row in answer["basis"])
        assert post("assess", details=question, scope={"kind": "搜集"})["status"] == "insufficient"
        resolved = post("submit", **dict(form, request_id="answer"))
        assert resolved["resolved"] and len(read("overview")["projects"]) == 1
        names[:] = ["供应链中心"]
        assert not read("overview")["projects"]
        hidden = post("assess", details=question)
        assert not hidden["segments"] and not hidden["basis"]
        names[:] = [wb.AI]
        second = dict(form, title="通勤体验回访", details="新款试戴是否方便？", department=wb.AI, request_id="next",
                      followups="最近一次试戴遇到什么困难？", new_research="1")
        outline = "1. 睫毛风格？\n2. 请问您在哪种场景使用？\n3. 还想如何改进？"
        new = post("submit", **second, file=(BytesIO(outline.encode()), "questions.txt"))["id"]
        post("progress", id=new, event="start")
        assert not read("candidates", id=new)["rows"]
        with factory() as db:
            db.run("UPDATE dbo.research_responses SET created_at=DATEADD(day,-45,SYSUTCDATETIME())")
        pool = read("candidates", id=new)
        assert pool["total"] == pool["recommended"] == 5
        candidate = next(r for r in pool["rows"] if r["id"] == uid)
        assert len(candidate["skip"]) == len(candidate["ask"]) == 2
        assert candidate["preferred"] and "最近一次" in candidate["ask"][1]
        post("invited", id=new, user_id=uid)
        post("invited", 409, id=new, user_id=uid)
        assert read("candidates", id=new)["total"] == 4
        app.extensions["research_chat_complete"].assert_not_called()
