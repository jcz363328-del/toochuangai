"""Product boundaries for retrieval, answer fallback and historical display.

A matching cohort or shared adjective is never sufficient to link product categories.
"""
from dataclasses import dataclass
import re


# Chinese and English descriptions in source text often differ from the catalog title.
_PRODUCTS = {
    "粉底": ("粉底", "foundation", "foundations"),
    "遮瑕": ("遮瑕", "concealer"),
    "气垫": ("气垫", "cushion"),
    "腮红": ("腮红", "blush"),
    "口红": ("口红", "唇膏", "唇釉", "唇彩", "lipstick", "lip gloss", "lip tint"),
    "眼影": ("眼影", "eyeshadow", "eye shadow"),
    "眼线": ("眼线", "eyeliner", "eye liner"),
    "眉笔": ("眉笔", "brow pencil", "eyebrow pencil"),
    "睫毛膏": ("睫毛膏", "mascara"),
    "防晒": ("防晒", "sunscreen", "sunblock"),
    "散粉": ("散粉", "定妆粉", "setting powder", "loose powder"),
    "美甲": ("美甲", "穿戴甲", "press-on nails", "nail polish"),
    "棕毛": ("棕毛", "棕色睫毛", "brown lash", "ginger lash"),
    "弯弧梗": ("弯梗", "弯弧梗", "curved band", "curved lash"),
    "睫毛": ("睫毛", "lash", "lashes", "falsies"),
    "胶水": ("胶水", "胶粘剂", "glue", "adhesive", "lash bond"),
}
_NAMING = re.compile(r"命名|取名|品牌名|名字测试|brand nam(?:e|ing)|name test|naming test", re.I)
_SHOPPING = re.compile(r"怎么.{0,5}(?:选|挑|买)|如何.{0,5}(?:选|挑|买)|选购|挑选|购买建议|选色|怎么挑|how (?:to|do I) (?:choose|pick|select)", re.I)
_BEGINNER = re.compile(r"新手|初学|入门|小白|第一次|零基础|\bbeginners?\b|\bnovice\b|first[- ]time", re.I)
_RESEARCH = re.compile(r"根据|仅看|只看|资料|调研|问卷|访谈|受访|数据|多少|比例|百分|占比|原文|证据|反馈|统计|用户|消费者|有哪些人|运营|开发|营销|投放|转化|测算|报告|策略|业务|推荐品牌")
_SELECTION = re.compile(
    r"选购|选择|选色|购买|挑选|试色|色号|肤质|干皮|油皮|妆效|遮瑕力|持妆|卡粉|出油|色差|偏好|看重|"
    r"choose|chose|choice|pick|decid|select|buy|purchas|prefer|priorit|shade|undertone|coverage|skin type|finish|wear time",
    re.I,
)


@dataclass(frozen=True)
class Focus:
    products: tuple
    shopping: bool
    beginner: bool
    naming: bool

    @property
    def aliases(self):
        return tuple(alias for key in self.products for alias in _PRODUCTS[key])

    def matches(self, text):
        lowered = text.lower()
        return any(term in lowered for term in self.aliases)

    def accepts(self, title, text):
        """A matching title can supply context, but cannot override an off-topic question."""
        if self.naming and not _NAMING.search(title + " " + text):
            return False
        if self.shopping and not self.naming and _NAMING.search(title):
            return False
        if not self.matches(text):
            if not self.matches(title):
                return False
            lowered = text.lower()
            family = {"睫毛", "棕毛", "弯弧梗", "胶水"}
            if any(word in lowered for key, words in _PRODUCTS.items() if key not in self.products
                   if not (key in family and family.intersection(self.products))
                   for word in words if not (key == "睫毛" and "睫毛膏" in self.products)):
                return False
        if self.shopping and not self.naming:
            if not _SELECTION.search(text) or _NAMING.search(text):
                return False
            if self.beginner and not _BEGINNER.search(title + " " + text):
                return False
        return True

    def relevant(self, doc):
        title = doc["title"] + " " + doc.get("topic", "")
        if "question" in doc:
            return self.accepts(title, doc["question"])
        if self.shopping or not self.matches(title):
            return any(self.accepts(title, unit) for unit in units(doc["content"]))
        return self.accepts(title, doc["content"])

    def passage(self, doc):
        """Do not send the other questions from a mixed questionnaire to the model."""
        title = doc["title"] + " " + doc.get("topic", "")
        if self.shopping or not self.matches(title):
            return "\n".join(line for line in units(doc["content"]) if self.accepts(title, line))
        return doc["content"]


def units(content):
    return (line.strip() for line in re.split(r"[\r\n]+|(?=【[^】\n]+】[：:])", content) if line.strip())


def focus_for(question):
    query = question.lower()
    keys = tuple(key for key, words in _PRODUCTS.items()
                 if any(word in (query.replace("睫毛膏", "") if key == "睫毛" else query) for word in words))
    if not keys:
        return None
    if "睫毛" in keys and ({"棕毛", "弯弧梗"} & set(keys)):
        keys = tuple(key for key in keys if key != "睫毛")
    return Focus(keys, bool(_SHOPPING.search(query)), bool(_BEGINNER.search(query)), bool(_NAMING.search(query)))


def contextual_source(focus, docs):
    """Keep at most one checked snapshot as background. Never promote its answers or metrics."""
    if not focus or not focus.shopping:
        return None
    for doc in docs:
        if focus.matches(doc["title"]) and _NAMING.search(doc["title"]) and not focus.naming:
            return doc
    return None


def clarify_gap(decision, focus, background=None, audience=""):
    if not focus or not focus.shopping or focus.naming or len(focus.products) != 1:
        return
    subject = "粉底液" if focus.products == ("粉底",) else focus.products[0]
    group = audience or ("新手" if focus.beginner else "用户")
    reason = f"当前可见资料中，未找到{group}实际挑选{subject}的直接记录。"
    if background:
        reason = f"《{background['title']}》研究的是品牌名称给人的印象，不能说明{group}实际怎样挑选{subject}。"
    decision["gaps"] = [reason]
    if decision["status"] == "unavailable":
        decision["gaps"].append("本次未能核对工作台的项目和画像，以上仅限已查到的资料。")
    when = "第一次" if focus.beginner else "最近一次"
    decision["audience"] = audience or f"{when}选购{subject}的人，包括购买者和放弃购买的人"
    if subject == "粉底液":
        decision.update(audience=audience or f"{when}选购粉底液的人，覆盖不同肤质以及购买后退换的人",
                        questions=[f"{when}买粉底液时，你用什么方法确定色号和妆效？",
                                   "实际带妆后，哪里和预期不同？哪些问题会让你退换或不再购买？"])


UNREVIEWED_STUDIES = "部分资料与问题的相关性尚未核实，未纳入原文精读。"
_OLD_SUMMARY_GAP = "部分入选研究未返回可核对的摘要，未计入精读。"


def check_legacy_answer(turn, answer):
    """Do not redisplay a known cross-category answer. Leave the saved turn untouched."""
    if answer and answer.get("phase") and _OLD_SUMMARY_GAP in answer.get("gaps", []):
        return dict(answer, gaps=[UNREVIEWED_STUDIES if gap == _OLD_SUMMARY_GAP else gap
                                  for gap in answer["gaps"]])
    if not answer or answer.get("phase") or answer.get("mode") in {"access_changed", "no_evidence", "preview"}:
        return answer
    question = turn.get("question", "")
    focus = focus_for(question)
    if not focus or not focus.shopping or not answer.get("sources"):
        return answer
    if any(focus.relevant(doc) for doc in answer["sources"] if doc.get("title") and doc.get("content")):
        return answer
    return {"mode": "review_required", "findings": [], "actions": [], "sources": [], "statistics": [],
            "gaps": ["这条历史回答引用的资料与选购问题不匹配，已隐藏旧结论和统计。可重新分析以核对最新资料。"]}
