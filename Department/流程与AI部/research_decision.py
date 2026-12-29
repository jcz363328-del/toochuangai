"""Scoped, deterministic evidence checks shared by intake and live Q&A."""
from collections import Counter, defaultdict
import re

from flask import current_app

from .research_knowledge import finished
from .research_people import (DIRECTORY_MISSING, DirectoryCache, directory_scope, norm, profiles)
from .research_quick import _ISSUE, _PAIN, _snippets, _stat_facts
from .research_workbench import CONTACT, terms, public


# A disclosure floor, never a statistical significance threshold.
MIN_GROUP = 5
HINTS = {
    "H": "国家 地区 市场", "M": "年龄 岁数", "G": "职业", "U": "睫毛类型",
    "V": "风格 自然 浓密 妆效", "Y": "棕色 棕毛 颜色", "AC": "弯梗 弯弧梗",
    "AE": "佩戴场景 通勤 拍照", "AW": "胶水", "AX": "持粘 持久",
    "BT": "新手 熟练 老客 复购", "BQ": "品牌",
}
SYNONYMS = {
    "棕毛": ("棕毛", "棕色", "brown"), "弯弧梗": ("弯梗", "弯弧梗", "curved"),
    "自然": ("自然", "natural"), "浓密": ("浓密", "volume"),
    "新手": ("新手", "初学", "beginner"), "美国": ("美国", "united states", "usa"),
    "胶水": ("胶水", "胶粘剂", "glue", "adhesive"),
    "老客": ("老客", "老用户", "回购用户", "复购用户"),
    "敏感肌": ("敏感肌", "敏感皮肤", "sensitive skin"),
    "英国": ("英国", "united kingdom"), "加拿大": ("加拿大", "canada"),
}
_ALIASES = {norm(word): tuple(norm(alias) for alias in variants) for variants in SYNONYMS.values() for word in variants}
_FIELD_TERMS = (
    ("价格|定价|付费|售价|溢价", "价格|定价|付费|售价|溢价|金额|price|pay|cost|premium"),
    ("风格|款式", "风格|款式|style|look|design"),
    ("持久|持粘|保持时长", "持久|持粘|时长|lasting|retention|duration"),
    ("刺激|过敏", "刺激|过敏|irritat|sensitiv|allerg"),
    ("颜色|色号", "颜色|色号|色调|color|shade"),
    ("渠道", "渠道|channel|platform"),
    ("意愿|愿意", "意愿|愿意|是否会|willing|would you|interest"),
    ("年龄", "年龄|age|how old"),
    ("场景|场合", "场景|场合|occasion|when do"),
)
_UNCERTAIN = re.compile(r"^(?:不清楚|不确定|不知道|未提供|不适用|其他|暂无|unknown|n/a)$", re.I)
_TOPICS = {
    "眼头、眼尾与贴合度": r"眼头|眼尾|眼角|贴合|翘起|眼型|翘边|corner|fit my|eye shape",
    "佩戴舒适度": r"扎眼|不适|异物感|不舒服|硌|刺痛|磨眼|comfort|poking|scratch",
    "梗部软硬与厚度": r"太硬|太软|太厚|梗硬|梗粗|厚度|僵硬|stiff|too thick|rigid",
    "牢固度与持久性": r"脱落|易掉|掉落|不粘|持久|粘不住|持粘|fall off|retention|adhesion",
    "上手与操作难度": r"难以|不好戴|手残|太难|难戴|上手|操作|步骤|很难|difficult|hard to|struggl",
    "刺激与敏感反应": r"刺激|过敏|红肿|刺痒|熏眼|irritat|allerg|burning",
    "卸除与清洁": r"卸除|卸妆|卸掉|清洁|残胶|remov|clean",
    "价格与购买意愿": r"价格|预算|太贵|付费|定价|price|expensive|cost",
    "外观与自然度": r"自然|妆效|浓密|款式|风格|natural|wispy|volume|style",
}
_THEMES = [(name, re.compile(pattern, re.I)) for name, pattern in _TOPICS.items()]


def feedback_topics(value):
    """Only return labels from a fixed vocabulary. A mention is not a sentiment."""
    return [name for name, pattern in _THEMES if pattern.search(value)]


def usable(value):
    return bool(value and value.casefold() not in DIRECTORY_MISSING and not _UNCERTAIN.match(value)
                and not CONTACT.search(value) and public(value) == value and "[已隐藏]" not in value)


def field_score(question, code, tag):
    words = terms(question)
    return len(words & terms(" ".join([tag["label"], *tag["aliases"], HINTS.get(code, "")])))


def named_value(value, query):
    val = norm(value)
    if len(val) < 2 or val in {"没有", "一般", "喜欢", "愿意", "同意", "可以", "经常", "其他", "都是", "偶尔"}:
        return False
    if val in query:
        return True
    return any(word in query for word in _ALIASES.get(val, ()))


def profile_index(db, who, tags):
    """Only aggregate public categories with anonymous positions, never IDs or raw answers."""
    # Only anonymous category masks live longer than the directory's three-minute TTL.
    # The permission key and SQL revision stamp are still checked on every question.
    cache = current_app.extensions.setdefault("research_public_summaries", DirectoryCache(ttl=1800))
    scope = directory_scope(db, who, tags)
    version = db.one("""SELECT HASHBYTES('SHA2_256', (SELECT id,revision FROM dbo.research_users
        WHERE merged_into IS NULL ORDER BY id FOR JSON PATH)) AS stamp""")["stamp"]
    key = (scope, tuple((k, t["value_kind"]) for k, t in tags.items()))
    prior = cache.get(key, version) if scope else None
    if prior is not None:
        return prior
    columns = {k for k, tag in tags.items() if not tag["is_private"]
               and (tag["value_kind"] not in {"原文与标签", "标识", "受限关联"} or k in {"AN", "BB", "BC"})}
    masks = defaultdict(Counter)
    total = 0
    allowed_tags = {k: tags[k] for k in columns}
    for _, fields in profiles(db, who, allowed_tags):
        eligible = []
        for k, v in fields.items():
            if k in {"AN", "BB", "BC"}:
                v = "、".join(feedback_topics(v))
            if len(v) <= 60 and usable(v.strip()):
                eligible.append((k, v.strip()))
        if not eligible:
            continue
        bit = 1 << total
        total += 1
        for k, value in eligible:
            masks[k][value] |= bit
    groups = {}
    for k, choices in masks.items():
        all_rows = 0
        visible = {}
        for label, mask in choices.items():
            all_rows |= mask
            if mask.bit_count() >= MIN_GROUP:
                visible[label] = mask
        if visible:
            groups[k] = all_rows, visible
    result = total, groups
    if scope:
        cache.put(key, version, result)
    return result


def profile_segments(db, who, tags, question, audience=""):
    total, groups = profile_index(db, who, tags)
    query = norm(question + " " + audience)
    target = norm(audience)
    scores = {k: field_score(question, k, tags[k]) for k in groups}
    selected = {}
    for code, (_, buckets) in groups.items():
        for value, mask in buckets.items():
            if named_value(value, query):
                weight = (bool(target and named_value(value, target)), len(norm(value)), mask.bit_count())
                if code not in selected or weight > selected[code][0]:
                    selected[code] = weight, value, mask
    # Never add separate marginal counts together. Match the intersection of
    # different characteristics on the same visible, unmerged profile.
    matched = sorted(selected, key=lambda k: selected[k][0], reverse=True)[:4]
    cohort = (1 << total) - 1
    labels = []
    for code in matched:
        _, value, mask = selected[code]
        cohort &= mask
        labels.append(f'{tags[code]["label"]}为「{value}」')
    count = cohort.bit_count()
    if count < MIN_GROUP:
        return []
    relevant = sorted((k for k in groups if scores[k] or k in matched),
                      key=lambda k: (-scores[k], k not in matched))
    result = []
    for code in relevant:
        filled, options = groups[code]
        # Do not present a defining filter as a 100% preference.
        allowed = cohort
        filters = labels
        if code in matched:
            allowed = (1 << total) - 1
            filters = []
            for key, description in zip(matched, labels):
                if key != code:
                    allowed &= selected[key][2]
                    filters.append(description)
        values = Counter({option: (mask & allowed).bit_count() for option, mask in options.items()})
        top = {v: n for v, n in values.most_common(12) if n >= MIN_GROUP}
        if not top:
            continue
        label = tags[code]["label"]
        segment = {"label": "、".join(labels), "count": count} if labels else {
            "label": f"已记录「{label}」", "count": (filled & allowed).bit_count()}
        if code in {"AN", "BB", "BC"}:
            label += "（提及主题组合）"
        if filters:
            label = "、".join(filters) + "的档案 · " + label
        if code not in matched and not _related(question, label + " " + " ".join(top)):
            continue
        result.append((code, label, allowed.bit_count(), (filled & allowed).bit_count(), top, segment))
        if len(result) == 3:
            break
    return result


def _focus(question):
    clean = re.sub(r"用户|哪些|反馈|情况|分析|调研|调查|深访|访谈|问卷|需要|了解|分别|什么|如何|是否|怎么|"
                   r"可以|应该|我们|一个|以及|对于|关于|多少|占比|比例|原因|问题|产品|主要|为什么|群体|人群|"
                   r"详细|根据|已有|历史|资料|进行|结论|建议|数据|需求|影响|中的|最关注|测试|研究|实际", " ", question)
    return terms(clean)


def _related(query, value):
    wanted = _focus(query)
    if not wanted:
        return False
    for field, pattern in _FIELD_TERMS:
        if re.search(field, query) and not re.search(pattern, value, re.I):
            return False
    anchors = [xs for xs in SYNONYMS.values() if any(x in query.lower() for x in xs)]
    if any(not any(word in value.lower() for word in group) for group in anchors):
        return False
    if anchors:
        # A region or user stage alone says nothing about an unrelated business question.
        rest = re.sub(r"美国|英国|加拿大|老客|新手|初学者|敏感肌|人群|用户|群体|国家|地区", "", query)
        if _focus(rest) and not any(xs in anchors for xs in (
                SYNONYMS["棕毛"], SYNONYMS["弯弧梗"], SYNONYMS["胶水"], SYNONYMS["自然"], SYNONYMS["浓密"])):
            return bool(_focus(rest) & terms(value) or any(re.search(k, rest) for k, _ in _FIELD_TERMS))
    have = terms(value)
    meaningful = wanted & have
    return bool(anchors) or len(meaningful) >= min(2, len(wanted)) and len(meaningful) >= len(wanted) / 4


def _topic(question):
    for subject in ("弯弧梗", "棕毛", "胶水", "自然", "浓密"):
        if any(word in question.lower() for word in SYNONYMS[subject]):
            return subject + ("款睫毛" if subject in ("自然", "浓密") else "")
    match = re.search(r"假睫毛|睫毛|腮红|眼影|卸妆液|眼线|美甲|粉底|唇膏|口红|眉笔", question)
    if match:
        return match.group()
    match = re.search(r"(?:购买|使用|体验|试用)([\u4e00-\u9fff]{2,12}?)(?:的|时|后|意愿|价格|偏好|[？?])", question)
    return public(match.group(1)) if match else "相关产品"


def _target(question, topic):
    groups = [key for key in ("美国", "加拿大", "英国", "敏感肌", "新手", "老客")
              if any(x in question.lower() for x in SYNONYMS[key])]
    audience = "".join(groups) or "用户"
    if groups and groups[-1] not in ("新手", "老客"):
        audience += "用户"
    if re.search("购买|价格|预算|定价|付费", question):
        return f"近期考虑过{topic}的{audience}，同时覆盖购买者与放弃购买者"
    return f"近期实际使用过{topic}的{audience}"


def assess(question, passages, statistics, *, audience="", unavailable=False):
    """Conservative decision support. Retrieval alone cannot establish sufficiency."""
    topic = _topic(question)
    numeric = bool(re.search(r"多少|占比|比例|百分|几成|分布|频次|排名|覆盖人数", question))
    causal = bool(re.search(r"因果|是否能|能否|带来|提高|提升|降低|拉动|导致|增长|显著", question))
    comparison = bool(re.search(r"对比|比较|区别|相比|差异|分别|哪个更", question))
    need_behavior = bool(re.search(r"实付|销量|下单|转化率|购买率|复购率|实际购买", question))
    intent = bool(re.search(r"痛点|体验|问题|反馈|原因|不满|不适|困难|为什么", question))
    basis, populations = [], []
    verified = []
    valid_stats = []
    for item in statistics:
        label = item["question"]
        fields = label + " " + " ".join(o["label"] for o in item["options"][:20])
        segment = item.get("segment")
        if segment and segment not in populations and ("为「" in segment["label"] or _related(question, fields)):
            populations.append(segment)
        if not _related(question, fields + " " + item["title"]):
            continue
        profiles_only = item["table"].startswith("可见档案")
        if profiles_only and need_behavior:
            continue
        if intent and not re.search(r"痛点|问题|体验|困难|不满|原因|反馈|不适|改进|problem|pain|issue", label, re.I):
            continue
        valid_stats.append(item)
    facts = _stat_facts(question, valid_stats, compare=True)
    for fact in facts:
        stat = next(s for s in valid_stats if s["evidence_id"] == fact["id"])
        basis.append({"id": fact["id"], "text": fact["text"]})
        if (stat["answered"] >= MIN_GROUP and stat.get("confirmed", True)
                and (finished(stat["stage"]) or stat["stage"] == "汇总")):
            verified.append(stat)
    by_id = {p["evidence_id"]: p for p in passages}
    prior, interviews = [], {}
    for doc in passages:
        if doc.get("archived"):
            finding = doc["archived"].split("【判断依据】")[0].strip()[:320]
            if not _related(question, doc["title"] + " " + finding):
                continue
            if doc.get("valid_count", 1) > 0 and not re.search(r"不足|尚无|缺少|需补充|待验证|无法判断|尚待|不确定", finding):
                prior.append(doc)
            basis.append({"id": doc["evidence_id"], "text": finding})
    qualitative = [d for d in passages if not d.get("archived") and
                   (d["kind"] == "深访" or d["kind"] == "调研" and finished(d["stage"]))]
    for fact in _snippets(question, qualitative):
        doc = by_id[fact["id"]]
        if doc["kind"] == "调研" and not re.search(r"反馈|提到|用户认为|受访|表示|体验|反映|评价|认为|reported|feedback|said", fact["text"], re.I):
            continue
        issue = _ISSUE.search(fact["text"]) or re.search(r"卡眼|不贴合|翘起|硌|翘边|费劲|扎眼|掉落", fact["text"])
        if _related(question, doc["title"] + fact["text"]) and (not _PAIN.search(question) or issue):
            basis.append(fact)
            if finished(doc["stage"]) or not doc["stage"]:
                interviews[doc["source_id"]] = fact["text"]
    gaps, questions = [], []
    specific = public(audience.strip())
    people = specific or _target(question, topic)
    if not basis:
        gaps.append(f"未找到直接回答「{question[:60]}」的可核对记录。")
        if populations:
            gaps.append("已匹配部分档案特征，缺少同时符合全部条件且回答过该问题的可核对样本。")
    if unavailable:
        gaps.append("工作台本次未返回，需核对已归档项目和画像后再决定是否立项。")
    if causal or need_behavior:
        gaps.append("现有描述不能证明业务效果，还要核对实际行为记录、观察周期及对照条件。")
        questions.append(f"在相同使用条件下，{topic}改动前后实际购买或使用行为有什么变化？")
    if numeric and not verified:
        gaps.append("缺少同一问题、同一人群的完整计数和有效分母。")
        questions.append(f"在最近一次使用{topic}时你选择了哪个选项？")
    if comparison and len(verified) < 2 and not prior:
        gaps.append("缺少对比各组在相同条件下的分组结果。")
        questions.append(f"相同场景下试用不同方案时，你的选择和原因有什么不同？")
    target = norm(re.sub("用户|人群|消费者|全体|全部|所有", "", audience))
    if target and not any(target in norm(p.get("audience", "")) for p in prior) and not any(
            target in norm(s["question"]) for s in verified):
        gaps.append(f"尚无「{public(audience)}」这一人群单独作答的直接证据。")
    if not verified and not prior and len(interviews) < 2 and basis:
        gaps.append("现有反馈只能作为线索，缺少独立反馈或可核对的完整样本。")
    if not basis or gaps:
        if re.search("价格|定价|溢价|付费|购买意愿", question):
            questions.extend([f"最近一次考虑购买{topic}时，看到了什么价格，最后买了吗？",
                              "什么因素影响了决定？换成什么条件会改变你的选择？"])
        elif re.search("偏好|选择|风格|喜欢|款式|颜色", question):
            questions.extend([f"你最近一次选择了哪种{topic}，在什么场景使用？",
                              "为什么选择这一款？和没有选的款式相比，最重要的区别是什么？"])
        elif intent or not questions:
            questions.extend([f"上一次使用{topic}时，在哪个场景、哪一步遇到了什么问题？",
                              "当时怎样处理？什么改变会影响你下次的选择？"])
    supported = bool(basis and not gaps)
    recommendation = ""
    themes = Counter()
    if supported:
        if prior and not numeric:
            conclusion = prior[0]["archived"].split("【判断依据】")[0].strip()[:320]
            people = "该研究实际覆盖的受访者" + (f"（目标为{prior[0]['audience']}）" if prior[0].get("audience") else "")
        elif verified:
            first = verified[0]
            conclusion = next(f["text"] for f in basis if f["id"] == first["evidence_id"])
            people = (f"已记录「{first['question']}」的用户" if first.get("segment")
                      else f"「{first['title']}」中实际回答该题的用户")
        else:
            themes = Counter(name for reply in interviews.values() for name in feedback_topics(reply))
            focus = "、".join(name for name, _ in themes.most_common(3))
            conclusion = (f"受访者谈到的{topic}体验涉及{focus}，仅作为定性线索。" if focus else
                          "受访者的直接反馈包括“" + "”和“".join(list(interviews.values())[:2]) + "”。")
            people = "本次引用记录中的受访者"
        recommendation = (f"优先在上述人群中试投与{topic}相关的内容，跟踪实际点击和转化后再扩大范围。"
                          if re.search(r"运营|渠道|营销|触达|促销|转化", question) else
                          f"针对上述人群安排{topic}小范围试用，按反馈验证改动，再决定是否扩大投产。")
        if not prior and not verified and themes:
            recommendation = f"先围绕「{themes.most_common(1)[0][0]}」做样品对照试用，记录问题是否复现以及使用者的选择。"
    elif basis:
        conclusion = "已有部分线索，暂不支持直接作出完整判断。"
    else:
        conclusion = "当前资料不足，建议先补充直接证据。"
    return {"status": "unavailable" if unavailable else "sufficient" if supported else "partial" if basis else "insufficient",
            "conclusion": conclusion, "basis": basis[:5], "segments": populations[:3],
            "audience": people, "gaps": gaps, "questions": questions[:4], "recommendation": recommendation,
            "scope": ("仅限有对应记录的可见档案" if verified and verified[0].get("segment") and (not prior or numeric) else
                      "仅限已归档研究覆盖的人群" if prior and not numeric else "仅限对应题目的有效记录" if verified else
                      "仅限引用的定性反馈，不能推断总体占比" if interviews else "适用范围尚待核实")}
