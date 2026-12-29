"""Exercise the production multi-stage contract with isolated snapshots and deterministic model streams."""
import json
from copy import deepcopy
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

import pytest

from test_research_agent import web_client  # noqa: F401
from test_research_statistics import survey
from Department.流程与AI部 import research_agent as routes, research_staged as staged
from Department.流程与AI部.research_history import ResearchHistory

PREFIX = "/api/ai/user-research/"


def setup(client):
    app = client.application
    with app.test_request_context():
        store = routes.store()
        sid = survey(store)
        other = store.save(title="粉底液命名测试", kind="调研", url="https://example.com/brand",
                          content="Which foundation name is better?", metadata={"summary": "比较品牌名"})
        store.save(title="假睫毛佩戴练习", kind="深访", url="https://example.com/lash",
                   content="新手练习佩戴假睫毛时喜欢更短的款式。")
    return store, sid, other


def response_for(messages, progress, *, budget):
    data = json.loads(messages[1]["content"])
    assert budget > 0
    if "titles" in data:
        assert all("比较品牌名" not in str(t) for t in data["titles"].values())
        selected = [int(i) for i, item in data["titles"].items() if "棕毛" in item[0]]
        result = {"findings": [{"focus": "核对棕毛偏好", "select": selected}]}
    elif "studies" in data:
        assert len(data["studies"]) == 1
        row = data["studies"][0]
        assert "questions" in row and "自然" not in str(row)
        result = {"findings": [{"overview": "问卷涵盖棕毛偏好，需要核对选项分布。"},
                               {"id": row["id"], "summary": "调查棕毛选购因素。", "fit": "direct", "note": "可以查看具体选项。"}],
                  "read": [{"id": row["id"], "fields": ["1"]}, {"id": 9999, "fields": ["2"]}]}
    else:
        assert len(data["evidence"]) == 1 and "自然" in data["evidence"][0]["content"]
        result = {"findings": [{"f": "自然占 100.0%（2/2 条）。", "e": ["E1"], "a": "先核实用户对自然感的理解。"},
                               {"f": "错误统计 93.0%", "e": ["E1"]},
                               {"f": "越权证据", "e": ["E9"]}], "audience": "本题作答者"}
    raw = json.dumps(result, ensure_ascii=False)
    progress(raw[:raw.index("}") + 1])
    progress(raw)
    return raw


@pytest.mark.parametrize("mode", [{"quick": True}, {"quick": False}, {"detailed": True}])
def test_department_policy_filters_all_three_model_inputs_and_replay(web_client, mode):
    store, sid, hidden = setup(web_client)
    policy = routes.ResearchAccess(store)
    policy.assign(sid, "TK运营部", "qa")
    policy.assign(hidden, "彩妆品类事业部", "qa")
    policy.set_rule("user", "research-user", "旧个人权限", "LKK", "qa")
    app = web_client.application
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": ["供应链中心"]}
    prompts = []

    def provider(messages, progress, *, budget):
        prompts.append(json.loads(messages[1]["content"]))
        return response_for(messages, progress, budget=budget)

    app.extensions["research_chat_staged"] = provider
    params = dict(question="棕毛偏好占比？", request_id="department", **mode)
    headers = {"X-Research-CSRF": web_client.csrf_token, "X-Research-Stages": "1"}
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")):
        def post(**changes):
            return web_client.post(PREFIX + "analyze", json=dict(params, **changes), headers=headers)
        assert post(source_ids=[sid, hidden]).status_code == 403 and not prompts
        result = post().get_json()
        assert result["phase"] == "done" and result["statistics"]
        assert len(prompts) == 3 and len(prompts[0]["titles"]) == 1
        for marker in ("粉底液命名测试", "比较品牌名", "Which foundation", "假睫毛佩戴练习"):
            assert marker not in str(prompts) and marker not in str(result)
        assert "access_sources" not in result
        assert post(request_id="cached").get_json()["reused"] and len(prompts) == 3
        policy.assign(sid, "新业务拓展部", "qa")
        assert post().get_json()["mode"] == "access_changed"
        assert post(request_id="new").get_json()["mode"] == "no_evidence" and len(prompts) == 3
        old = web_client.get(PREFIX + "conversations/" + result["conversation_id"]).get_json()
        assert old["turns"][0]["answer"]["mode"] == "access_changed"
        assert "自然" not in str(old)


def test_department_change_while_screening_titles_stops_before_summary(web_client):
    store, sid, _ = setup(web_client)
    policy = routes.ResearchAccess(store)
    policy.assign(sid, "睫毛品类事业部", "qa")
    app = web_client.application
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": ["TK运营部"]}
    with app.test_request_context():
        def scoped():
            return routes.scoped_store(store, user_id="research-user")
        def revoke(messages, progress, *, budget):
            policy.assign(sid, "彩妆品类事业部", "qa")
            return '{"findings":[{"select":[1]}]}'
        provider = Mock(side_effect=revoke)
        result = staged.run(scoped(), "棕毛偏好", {}, provider, lambda _: None, refresh=scoped)
        assert result["mode"] == "access_changed" and not result["sources"]
        assert provider.call_count == 1


def test_model_selects_every_stage_and_validates_exact_statistics(web_client):
    store, sid, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        snapshots = []
        provider = Mock(side_effect=response_for)
        with patch.object(scoped, "snapshot", wraps=scoped.snapshot) as read:
            result = staged.run(scoped, "棕毛选购最看重什么？", {"detailed": True}, provider,
                                lambda x: snapshots.append(deepcopy(x)))
        assert provider.call_count == 3
        assert read.call_count == 1 and read.call_args.args[0] == sid
        assert result["phase"] == "done" and result["total_titles"] == 3
        assert all(d["source_id"] == sid for d in result["sources"])
        assert result["reviews"][0]["summary"] == "调查棕毛选购因素。"
        assert result["findings"][0]["statistic_ids"] == ["S1"]
        assert len(result["findings"]) == 1 and len(result["actions"]) == 1
        assert any(p["phase"] == "overview" and p.get("overview") and not p["statistics"] for p in snapshots)
        assert any(p["phase"] == "detail" and p["findings"] for p in snapshots)
        assert all("错误统计" not in str(p) and "越权证据" not in str(p) for p in snapshots)


def test_scoped_background_is_not_used_as_direct_evidence(web_client):
    store, _, other = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1],"focus":"核对选购依据"},{"advice":"范围外建议"}]}',
            '{"findings":[{"overview":"只有命名测试，没有实际试用反馈。","advice":"范围外建议"},'
            '{"id":1,"summary":"品牌印象","fit":"context","note":"未询问如何选购"}],"read":[{"id":1}]}',
        ])
        with patch.object(scoped, "snapshot", side_effect=AssertionError("unexpected detail")):
            result = staged.run(scoped, "新手怎么选择粉底液", {"source_ids": [other]}, provider, lambda _: None)
        assert result["phase"] == "done" and provider.call_count == 2
        assert not result.get("advice") and not result["statistics"] and not result["findings"]
        assert len(json.loads(provider.call_args_list[0].args[0][1]["content"])["titles"]) == 1


def test_research_can_start_review_as_soon_as_title_selection_is_complete(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        def stream(messages, progress, *, budget):
            if "titles" in json.loads(messages[1]["content"]):
                prefix = '{"findings":[{"select":[],"intent":"research","focus":"核对复购行为"}'
                assert progress(prefix) is True
                return prefix
            return '{"findings":[{"overview":"未找到复购记录。","advice":"无关建议"}]}'
        result = staged.run(scoped, "弯弧梗的复购表现如何？", {}, stream, lambda _: None)
        assert result["phase"] == "done" and result["mode"] == "no_evidence" and "可见资料" in result["overview"]
        assert not result.get("advice")


@pytest.mark.parametrize("incomplete", [False, True])
def test_final_batch_can_correct_the_overview_without_repeating_earlier_work(web_client, incomplete):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        for i in range(3):
            store.save(title=f"佩戴反馈{i}", kind="深访", url=f"https://example.com/interview{i}",
                       content="眼尾有些翘起。")
        scoped = routes.scoped_store(store, user_id="research-user")
        snapshots = []
        first = "目前的研究只提到了外观。"
        revised = "有研究还提到贴合度，不能只看外观。"
        def provider(messages, progress, *, budget):
            data = json.loads(messages[1]["content"])
            if "titles" in data:
                return json.dumps({"findings": [{"select": list(data["titles"]), "intent": "research"}]})
            if data["remaining"]:
                assert data["remaining"] == 1
                overview = first
            else:
                assert data["earlier_overview"] == first and len(data["earlier_reviews"]) == 5
                assert all(r["title"] for r in data["earlier_reviews"])
                assert len(data["studies"]) == 1
                overview = "" if incomplete else revised
            reviews = [{"id": row["id"], "summary": row["title"], "fit": "context"} for row in data["studies"]]
            reviews[0]["fit"] = "direct"
            return json.dumps({"findings": [{"overview": overview}, *reviews], "read": [{"id": reviews[0]["id"]}]})
        result = staged.run(scoped, "综合研究判断，只看各份的摘要", {}, provider, lambda a: snapshots.append(deepcopy(a)))
        assert not result.get("reading")
        assert any(a.get("overview") == first and a["overview_count"] == 5 for a in snapshots)
        assert len(result["reviews"]) == 6
        if incomplete:
            assert result["phase"] == "partial" and "analysis_key" not in result
        else:
            assert result["phase"] == "done" and result["overview"] == revised


@pytest.mark.parametrize("repair", ["ok", "timeout", "invalid"])
def test_incomplete_six_study_review_repairs_only_omissions_and_keeps_verified_evidence(web_client, repair):
    store, sid, _ = setup(web_client)
    snapshots, calls = [], []
    with web_client.application.test_request_context():
        for i in range(3):
            store.save(title=f"棕色反馈{i}", kind="深访", url=f"https://example.com/brown/{i}", content="用户想了解色号。")
        scoped = routes.scoped_store(store, user_id="research-user")
        saved = {s["id"]: dict(overview="研究选择偏好", purpose="选择", sample="", findings=[], needs=[],
                               differences=[], limits=[], metrics={"Q1": {"question": "选择偏好"}}) for s in store.sources()}
        selected = []

        def provider(messages, progress, *, budget):
            data = json.loads(messages[1]["content"])
            if "titles" in data:
                calls.append("titles")
                selected.extend(sorted(map(int, data["titles"]), key=lambda k: "棕毛调研" not in data["titles"][str(k)][0]))
                return json.dumps({"findings": [{"select": selected, "intent": "research"}]})
            if "evidence" in data:
                calls.append("detail")
                assert len(data["evidence"]) == 1 and "自然 = 2/2" in data["evidence"][0]["content"]
                return '{"findings":[{"e":["E1"],"f":"自然妆效占100%（2/2）。"}]}'
            ids = [s["id"] for s in data["studies"]]
            if len(ids) == 6:
                calls.append("overview")
                assert [r["id"] for r in data["template"]["findings"][1:]] == ids
                return json.dumps({"findings": [
                    {"overview": "关注妆效。", "id": selected[0], "fit": "direct", "fields": ["1"]},
                    {"id": selected[2], "fit": "context"}, {"id": selected[5], "fit": "skip"}]})
            calls.append("repair")
            assert ids == [selected[1], selected[3], selected[4]]
            if repair == "timeout":
                raise TimeoutError()
            extras = [{"id": "R" + str(i), "fit": "context"} for i in ids] if repair == "ok" else []
            return json.dumps({"findings": [*extras, {"id": 9999, "fit": "direct"},
                                             {"id": selected[2], "fit": "direct", "fields": ["1"]}]})

        with patch.object(staged.reading, "saved_briefs", return_value=saved):
            result = staged.run(scoped, "棕毛用户关注哪些特点？有哪些证据？", {"detailed": True},
                                provider, lambda a: snapshots.append(deepcopy(a)))
        assert calls == ["titles", "overview", "repair", "detail"]
        assert any(a.get("rechecking") == 3 and a["overview"] == "关注妆效。" for a in snapshots)
        assert "rechecking" not in result and result["reading"] == selected[:1]
        assert result["statistics"][0]["source_id"] == sid and result["findings"]
        if repair == "ok":
            assert result["phase"] == "done" and len(result["reviews"]) == 6
            assert staged.UNREVIEWED_STUDIES not in result["gaps"]
        else:
            assert result["phase"] == "partial" and len(result["reviews"]) == 3
            assert "analysis_key" not in result and staged.UNREVIEWED_STUDIES in result["gaps"]


def test_wrong_plan_id_triggers_field_selection_not_positional_guessing(web_client):
    store, sid, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1]}]}',
            '{"findings":[{"overview":"关注妆效。"},{"id":1,"fit":"direct","summary":"关注自然妆效"}],"read":[{"id":99}]}',
            '{"findings":[{"id":1,"fields":["1"]}]}',
            '{"findings":[{"e":["E1"],"f":"自然妆效占100%（2/2）。"}]}'])
        result = staged.run(scoped, "棕毛问卷有哪些证据？", {"source_ids": [sid]}, provider, lambda _: None)
        assert result["phase"] == "done" and provider.call_count == 4
        assert result["reading"] == [1] and result["statistics"][0]["source_id"] == sid


def test_timeout_never_fabricates_an_answer(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        answer = staged.run(scoped, "选什么？", {}, Mock(side_effect=TimeoutError()), lambda _: None)
        assert answer["phase"] == "partial"
        assert not answer["findings"] and not answer["actions"] and not answer.get("advice")


def test_detail_reads_all_selected_fields_and_repairs_only_missing_studies(web_client):
    from Department.流程与AI部.research_feishu import FeishuResearchReader

    store, sid, other = setup(web_client)
    with web_client.application.test_request_context():
        fields = [f"簇毛偏好 {n}" for n in range(1, 10)] + ["邀请人"]
        reader = FeishuResearchReader(lambda: "test")
        reader.pages = Mock(side_effect=[
            [{"table_id": "t1", "name": "问卷"}],
            [{"field_name": label, "type": 3} for label in fields],
            [{"fields": dict.fromkeys(fields, "选项")} for _ in range(6)],
        ])
        content, meta = reader.read_base("test", "https://example.com/test")
        extra = store.save(title="簇毛其他偏好", url="https://example.com/test", kind="调研",
                           content=content, metadata=meta)
        scoped = routes.scoped_store(store, user_id="research-user")
        ids = {item["id"]: i for i, item in staged.reading.catalog(scoped, {})[0].items()}
        saved = {key: dict(overview="用户反馈", sample="", findings=[], purpose="", needs=[], differences=[],
                           limits=[], metrics={"Q1": {"question": "只保存了一题"}}) for key in ids}
        snapshots = []
        def provider(messages, progress, *, budget):
            data = json.loads(messages[1]["content"])
            if "titles" in data:
                return json.dumps({"findings": [{"select": [ids[extra], ids[sid], ids[other]]}]})
            if "evidence" in data:
                assert len(data["evidence"]) == 6
                return '{"findings":[{"e":["E6"],"f":"棕毛问卷中提到自然。"}]}'
            if "template" in data:
                assert "9" in data["studies"][0]["questions"]
                assert "邀请人" not in str(data["studies"])
                return json.dumps({"findings": [{"overview": "关注自然妆感。"},
                    {"id": ids[extra], "fit": "direct", "fields": [9, 2, 3, 4, 5, 9]},
                    {"id": ids[sid], "fit": "direct", "fields": ["Q99"]},
                    {"id": ids[other], "fit": "context", "fields": [1]}]})
            assert [s["id"] for s in data["studies"]] == [ids[sid]]
            return json.dumps({"findings": [{"id": ids[sid], "fields": ["Q1"]}]})
        with patch.object(staged.reading, "saved_briefs", return_value=saved):
            result = staged.run(scoped, "簇毛用户的倾向", {"detailed": True}, provider,
                                lambda a: snapshots.append(deepcopy(a)))
        assert result["phase"] == "done" and result["reading"] == [ids[extra], ids[sid]]
        assert result["statistics"][0]["question"] == "簇毛偏好 9"
        assert result["findings"][0]["statistic_ids"] == ["S6"]
        assert any(len(a["statistics"]) == 6 and not a["findings"] for a in snapshots)


@pytest.mark.parametrize("summary_only", [True, False])
def test_detailed_interview_respects_explicit_limits_and_explains_missing_numbers(web_client, summary_only):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1]}]}',
            '{"findings":[{"overview":"更喜欢短款。"},{"id":1,"fit":"direct","summary":"佩戴体验"}]}',
            '{"findings":[{"f":"受访者喜欢更短的款式。","e":["E1"]}]}'])
        result = staged.run(scoped, "假睫毛佩戴" + ("只看摘要" if summary_only else ""),
                            {"kind": "深访", "detailed": True}, provider, lambda a: None)
        assert result["phase"] == "done" and not result["statistics"]
        assert ("仅分析摘要" if summary_only else "定性依据") in result["statistics_note"]
        assert bool(result.get("reading")) is not summary_only
        assert provider.call_count == (2 if summary_only else 3)


@pytest.mark.parametrize("legacy", [True, False])
def test_compact_review_uses_original_ids_and_verified_legacy_statistics(web_client, legacy):
    with web_client.application.test_request_context():
        store = routes.store()
        key = survey(store, legacy=legacy)
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1]}]}',
            '{"findings":[{"overview":"偏好自然。"},[1,"direct","偏好自然","[1]"]]}',
            '{"findings":[{"f":"自然占 100.0%（2/2 条）。","e":"E1"}]}'])
        saved = {key: dict(overview="关注妆效", sample="", findings=[], purpose="", needs=[], differences=[],
                           limits=[], metrics={})}
        with patch.object(staged.reading, "saved_briefs", return_value=saved):
            result = staged.run(scoped, "棕毛偏好", {"detailed": True}, provider, lambda a: None)
        assert result["phase"] == "done" and provider.call_count == 3
        assert result["statistics"][0]["answered"] == 2 and result["first_statistics_ms"] >= 0
        assert result["findings"][0]["statistic_ids"] == ["S1"]


def test_no_direct_result_states_no_data_and_never_reads_background(web_client):
    store, _, other = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1]}]}',
            '{"findings":[{"overview":"没有购买记录。"},{"id":1,"fit":"context","summary":"品牌命名"}]}'])
        with patch.object(scoped, "snapshot", side_effect=AssertionError("unrelated study")):
            result = staged.run(scoped, "实际复购情况", {"source_ids": [other], "detailed": True}, provider, lambda a: None)
        assert result["phase"] == "done" and not result["statistics"]
        assert "未找到" in result["statistics_note"] and provider.call_count == 2


def test_no_general_guidance_for_personal_or_research_questions(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        for q in ("新手怎么选择粉底液", "新手怎么选择粉底液，请查调研原文"):
            answers = []
            provider = Mock(side_effect=[
                '{"findings":[{"intent":"personal","focus":"个人选购","select":[]},{"advice":"第一条模型建议"},{"advice":"第二条模型建议"}]}',
                '{"findings":[{"overview":"缺少相关试用记录。","advice":"其他建议"}]}'])
            result = staged.run(scoped, q, {}, provider, lambda a: answers.append(deepcopy(a)))
            assert result["phase"] == "done" and not result["findings"]
            assert not result.get("advice") and result["mode"] == "no_evidence"
            assert provider.call_count == 1
            assert not any(a.get("advice") for a in answers)


def test_inline_personal_tips_finish_without_an_empty_second_call(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        provider = Mock(return_value='{"findings":[{"select":[],"intent":"personal","advice":"先试色","advice":"比较妆效"}]}')
        result = staged.run(scoped, "新手怎么选择粉底液", {}, provider, lambda _: None)
        assert result["phase"] == "done" and provider.call_count == 1
        assert "先试色" not in str(result) and "比较妆效" not in str(result)
        assert not result["questions"]


def test_personal_tips_cannot_be_repeated_as_internal_evidence_without_direct_research(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        snapshots = []
        def provider(messages, progress, *, budget):
            data = json.loads(messages[1]["content"])
            if "titles" in data:
                key = next(i for i, row in data["titles"].items() if "粉底" in row[0])
                return json.dumps({"findings": [{"select": [key], "intent": "personal"}, {"advice": "先试色"}]})
            assert data["restricted"] and "先试色" not in str(data)
            r = {"id": data["studies"][0]["id"], "fit": "skip", "summary": "测试命名", "note": "不涉及使用体验。"}
            progress('{"findings":[{"overview":"先试色"}')
            return json.dumps({"findings": [{"overview": "先试色"}, r]})
        result = staged.run(scoped, "新手怎么选择粉底液", {}, provider, lambda a: snapshots.append(deepcopy(a)))
        assert result["phase"] == "done" and not result.get("advice")
        assert not any(a.get("overview") for a in snapshots)
        assert result["reviews"][0]["note"] == "不涉及使用体验。"


@pytest.mark.parametrize("valid", [True, False])
def test_spark_combined_first_review_checks_id_and_keeps_saved_summary(web_client, valid):
    store, _, key = setup(web_client)
    saved = dict(overview="只比较名称。", purpose="品牌命名", sample="", findings=[], needs=[],
                 differences=[], limits=[], metrics={})
    def provider(messages, progress, *, budget):
        data = json.loads(messages[1]["content"])
        if "titles" in data:
            i = next(k for k, v in data["titles"].items() if "粉底液" in v[0])
            return json.dumps({"findings": [{"select": [i], "intent": "personal"}, {"advice": "先试色"}]})
        assert data["studies"][0]["overview"] == saved["overview"]
        i = data["studies"][0]["id"] if valid else 9999
        raw = json.dumps({"findings": [{"overview": "无法判断如何选择。", "id": i, "fit": "skip",
                                        "note": "只测试名称", "summary": "不能替换已保存的摘要"}],
                          "read": [{"id": i}]})
        progress(raw)
        return raw
    with web_client.application.test_request_context(), patch.object(staged.reading, "saved_briefs", return_value={key: saved}):
        result = staged.run(routes.scoped_store(store, user_id="research-user"),
                            "新手怎么选择粉底液", {}, provider, lambda a: None)
    assert not result.get("advice") and not result.get("reading") and not result.get("overview")
    assert result["saved_summaries"] == 1 and not result["findings"]
    if valid:
        assert result["phase"] == "done" and len(result["reviews"]) == 1
        assert result["reviews"][0]["summary"] == saved["overview"]
        assert result["reviews"][0]["fit"] == "skip" and "证据" in result["gaps"][0]
    else:
        assert result["phase"] == "partial" and not result["reviews"]
        assert "相关性尚未核实" in result["gaps"][0]


def test_older_tab_cannot_replay_unsupported_advice(web_client):
    store, _, _ = setup(web_client)
    app = web_client.application
    app.extensions["research_chat_staged"] = Mock(return_value='{"findings":[{"select":[],"intent":"personal","advice":"先试色"}]}')
    data = dict(question="新手怎么选择粉底液", detailed=True, request_id="legacy")
    headers = {"X-Research-CSRF": web_client.csrf_token}
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "qa")):
        for _ in range(2):
            answer = web_client.post(PREFIX + "analyze", json=data, headers=headers).get_json()
            assert "先试色" not in str(answer) and not answer["actions"]
        url = PREFIX + "conversations/" + answer["conversation_id"]
        assert "先试色" not in str(web_client.get(url).get_json())
        current = web_client.get(url, headers={"X-Research-Stages": "1"}).get_json()["turns"][0]["answer"]
        assert not current.get("advice") and not current["actions"]
        history = ResearchHistory(store)
        assert not history.completed_answer("research-user", answer["turn_id"])["actions"]
        assert app.extensions["research_chat_staged"].call_count == 1


def test_old_gap_corrected_on_display_only_and_hidden_on_permission_loss(web_client):
    store, _, key = setup(web_client)
    history = ResearchHistory(store)
    turn, _ = history.begin("research-user", "新手怎么选择粉底液", {"staged": True})
    saved = dict(staged.initial(), phase="partial", advice="先试色",
                 sources=[{"source_id": key, "evidence_id": "R41", "summary_preview": "只比较了名称"}],
                 gaps=["部分入选研究未返回可核对的摘要，未计入精读。"])
    history.finish("research-user", turn["id"], answer=saved)
    url = PREFIX + "conversations/" + turn["conversation_id"]
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "qa")):
        shown = web_client.get(url).get_json()["turns"][0]["answer"]
        assert "相关性尚未核实" in shown["gaps"][0] and "先试色" not in str(shown)
        assert history.completed_answer("research-user", turn["id"]) == saved
        with patch.object(routes.ScopedResearchStore, "can_read", return_value=False):
            hidden = web_client.get(url).get_json()["turns"][0]["answer"]
            assert hidden["mode"] == "access_changed" and "先试色" not in str(hidden)


def test_single_interview_does_not_extrapolate_to_prospective_buyers(web_client):
    store, _, _ = setup(web_client)
    with web_client.application.test_request_context():
        scoped = routes.scoped_store(store, user_id="research-user")
        snapshots = []
        provider = Mock(side_effect=[
            '{"findings":[{"select":[1],"intent":"research"}]}',
            '{"findings":[{"overview":"受访者练习佩戴时喜欢更短的款式。"},'
            '{"id":1,"fit":"direct","summary":"练习佩戴时的体验"}],"read":[{"id":1}],"audience":"所有潜在买家"}',
            '{"findings":[{"e":["E1"],"f":"受访者提到更短的款式。"}],"audience":"考虑购买的消费者"}',
        ])
        result = staged.run(scoped, "新手佩戴体验", {"kind": "深访"}, provider, lambda a: snapshots.append(deepcopy(a)))
        assert result["phase"] == "done" and "受访者" in result["audience"]
        assert all(not a.get("audience") or "仅限" in a["audience"] for a in snapshots)
        assert "考虑购买" not in result["audience"]


def test_async_progress_ownership_reload_and_invalidation(web_client):
    store, sid, _ = setup(web_client)
    app = web_client.application
    waiting, release = Event(), Event()
    headers = {"X-Research-CSRF": web_client.csrf_token}
    def provider(messages, progress, *, budget):
        if "evidence" in json.loads(messages[1]["content"]):
            waiting.set()
            assert release.wait(8)
        return response_for(messages, progress, budget=budget)
    app.extensions["research_chat_staged"] = Mock(side_effect=provider)
    params = dict(question="棕毛偏好占比？", detailed=True, source_ids=[sid], staged=True, request_id="phase1")
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")):
        started = web_client.post(PREFIX + "analyze", json=params, headers=headers).get_json()
        assert started["processing"]
        endpoint = PREFIX + "analysis-stage/" + started["turn_id"]
        try:
            assert waiting.wait(5)
            interim = web_client.get(endpoint).get_json()
            assert interim["answer"]["phase"] == "detail"
            assert not web_client.get(endpoint + "?seen=" + str(interim["answer"]["revision"])).get_json()["answer"]
            saved = web_client.get(PREFIX + "conversations/" + started["conversation_id"]).get_json()
            assert saved["turns"][0]["answer"]["overview"]
            with pytest.raises(KeyError):
                ResearchHistory(store).progress("another-user", started["turn_id"], -1)
        finally:
            release.set()
        until = monotonic() + 5
        while monotonic() < until:
            final = web_client.get(endpoint).get_json()
            if final["status"] == "complete":
                break
            sleep(.03)
        assert final["answer"]["phase"] == "done" and final["answer"]["statistics"]
        assert "analysis_key" not in final["answer"]
        replay = web_client.post(PREFIX + "analyze", json=dict(params, staged=False, request_id="replay"), headers=headers)
        assert replay.get_json()["reused"] and app.extensions["research_chat_staged"].call_count == 3
        store.save(source_id=sid, title="棕毛调研", url="https://a.feishu.cn/base/app", kind="调研", content="资料已更新")
        app.extensions["research_chat_staged"] = Mock(side_effect=TimeoutError())
        updated = web_client.post(PREFIX + "analyze", json=dict(params, staged=False, request_id="updated"), headers=headers)
        assert updated.get_json()["phase"] == "partial" and not updated.get_json().get("reused")
