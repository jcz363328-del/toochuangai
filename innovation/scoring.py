"""提案列表与待承接提醒共用的评分判定。"""

import re


SCORE_GRADES = {"A+": 100, "A": 50, "B": 30, "C": 20, "D": 10, "E": 0}
_SCORE_NOTE = re.compile(
    r"(?:委员会打分|委员会评分|部门打分|部门评分|提案评分)[：:]\s*"
    r"(?P<score>A\+|[A-E]|\d+(?:\.\d+)?)\s*(?:分|级)?(?=[\s;；，,。\[\]（）()]|$)",
    re.IGNORECASE,
)


def parse_recorded_score(value):
    text = str(value if value is not None else "").strip().upper()
    if text in SCORE_GRADES:
        return SCORE_GRADES[text]
    try:
        score = float(text)
    except (TypeError, ValueError):
        return None
    return score if 0 <= score <= 100 else None


def has_score_note(notes, *, committee_only=False):
    return any(
        parse_recorded_score(match["score"]) is not None
        for match in _SCORE_NOTE.finditer(str(notes or ""))
        if not committee_only or match[0].startswith("委员会")
    )
