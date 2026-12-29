"""A product, a cohort and a research objective must belong to the same evidence."""
from time import monotonic
from unittest.mock import Mock

import pytest

from test_research_agent import knowledge  # noqa: F401
from test_research_statistics import survey
from Department.流程与AI部.research_knowledge import analyze
from Department.流程与AI部.research_relevance import check_legacy_answer, focus_for
from Department.流程与AI部.research_statistics import select_statistics


def seed(store):
    survey(store)
    store.save(title="睫毛大问卷", kind="调研", url="https://a.feishu.cn/base/Mixed",
               content="Easy application – beginner-friendly, no lash damage.\n"
                       "Which lash glue would you buy?\n"
                       "What is your favorite foundation brand?")
    return store.save(title="粉底液命名测试", kind="调研", url="https://a.feishu.cn/base/Brand",
                      content="What kind of foundation do you imagine from this brand?")


@pytest.mark.parametrize("deadline", ["quick_deadline", "deep_deadline", "detail_deadline"])
def test_shopping_answer_separates_general_guidance_from_research(knowledge, deadline):
    background = seed(knowledge)
    model, preview = Mock(), Mock()
    other = dict(title="睫毛胶水", content="新手选择睫毛胶水", kind="调研")
    stats = dict(title="睫毛", question="新手如何挑选胶水")
    answer = analyze(knowledge, "新手怎么选择粉底液", model, on_ready=preview,
                     supplement=lambda *_: ([other], [stats]), **{deadline: monotonic() + 2})
    assert answer["mode"] == "no_evidence" and not answer["statistics"] and not answer["findings"]
    assert len(answer["sources"]) == 1 and answer["sources"][0]["source_id"] == background
    assert answer["sources"][0]["context_only"] and "胶水" not in str(answer)
    assert "品牌名称" in answer["decision"]["gaps"][0]
    assert answer["decision"]["status"] == "insufficient" and not answer["decision"]["basis"]
    assert not answer.get("guide")  # Retrieval never manufactures an answer.
    model.assert_not_called()
    preview.assert_not_called()


def test_scopes_and_business_questions_never_get_general_advice(knowledge):
    source = seed(knowledge)
    complete = Mock()
    for query, scope in [
        ("新手怎么选粉底液", {"kind": "深访"}),
        ("新手怎么选粉底液", {"source_ids": [source]}),
        ("根据问卷，新手如何挑选粉底液？", {}),
        ("新手怎么选择粉底液", {"decision_only": True}),
    ]:
        result = analyze(knowledge, query, complete, **scope)
        assert not result.get("guide") and not result["statistics"]
    complete.assert_not_called()
    assert not analyze(knowledge, "新手怎么选粉底液", complete, kind="深访")["sources"]


def test_relevant_interview_keeps_selection_evidence_and_other_products_still_work(knowledge):
    seed(knowledge)
    knowledge.save(title="粉底液新手访谈", kind="深访", url="https://a.feishu.cn/docx/Foundation",
                   content="第一次买粉底液时，我会在下颌线试色，再选色号。\n新手选假睫毛时会看胶水的颜色。")
    model = Mock(return_value="{}")
    result = analyze(knowledge, "新手怎么选择粉底液", model)
    assert not result.get("guide") and result["sources"]
    assert "下颌线" in str(model.call_args) and "假睫毛" not in str(model.call_args)
    assert "命名" not in str(result["sources"])
    assert knowledge.retrieve("粉底液命名测试")
    prompt = "棕毛用户关注什么？"
    assert select_statistics(knowledge, prompt, knowledge.retrieve(prompt))


def test_mixed_survey_cannot_join_across_questions_or_relabel_a_saved_turn():
    f = focus_for("新手怎么选粉底液")
    assert not f.relevant({"title": "调查", "content": "新手选睫毛【品牌】：Which foundation would you buy?"})
    assert f.relevant({"title": "Beginner foundation", "content": "I picked the shade that matches my neck."})
    turn = {"question": "新手怎么选粉底液", "scope": {}}
    old = {"mode": "local_analysis", "sources": [{"title": "睫毛", "content": "新手的选择"}]}
    safe = check_legacy_answer(turn, old)
    assert safe["mode"] == "review_required" and not safe["sources"]
    assert old["mode"] == "local_analysis" and old["sources"]
    denied = {"mode": "access_changed", "sources": []}
    assert check_legacy_answer(turn, denied) == denied
