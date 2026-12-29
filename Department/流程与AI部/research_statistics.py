"""Verified questionnaire distributions, computed from records or existing reader-generated archives."""
from __future__ import annotations

from collections import Counter
import math
import re

from .research_knowledge import passages, redact, snapshot_url, tokens
from .research_relevance import focus_for


def distribution(table, field, records, field_text):
    """Count each nonempty record once per option; no respondent deduplication is implied."""
    counts, answered = Counter(), 0
    multiple = field.get("type") == 4
    for record in records:
        value = (record.get("fields") or {}).get(field["field_name"])
        values = value if isinstance(value, list) else [value]
        labels = {redact(field_text(item)).strip() for item in values if field_text(item).strip()}
        if not labels:
            continue
        if not multiple and len(labels) != 1:
            return None
        answered += 1
        counts.update(sorted(labels))
    if not counts:
        return None
    return {"table": redact(table.get("name", "数据表")), "table_id": table["table_id"],
            "question": redact(field["field_name"]), "multiple": multiple,
            "total_records": len(records), "answered": answered,
            "options": [{"label": label, "count": count} for label, count in counts.most_common()]}


def statistic_text(stat):
    options = "；".join(f"{item['label']}：{item['count']} 条（{item['count'] / stat['answered']:.1%}）" for item in stat["options"])
    kind = "多选题，每个选项按回答记录计数，比例之和可能超过100%。" if stat["multiple"] else "单选题。"
    return (f"【全表统计｜{stat['table']}】题目：{stat['question']}\n"
            f"分母：该题非空回答 {stat['answered']} 条；全表 {stat['total_records']} 条。{kind}\n{options}")


def valid_statistic(stat, tables):
    if not isinstance(stat, dict) or not isinstance(stat.get("multiple"), bool):
        return False
    answered, total = stat.get("answered"), stat.get("total_records")
    if type(answered) is not int or type(total) is not int or not 0 < answered <= total:
        return False
    if not any(table.get("name") == stat.get("table") and table.get("records") == total for table in tables):
        return False
    if not isinstance(stat.get("question"), str) or not stat["question"].strip():
        return False
    options = stat.get("options")
    if not isinstance(options, list) or not options:
        return False
    labels = set()
    for item in options:
        if not isinstance(item, dict) or not isinstance(item.get("label"), str) or not item["label"].strip():
            return False
        if item["label"] in labels or type(item.get("count")) is not int or not 0 < item["count"] <= answered:
            return False
        labels.add(item["label"])
    total_selections = sum(item["count"] for item in options)
    return total_selections >= answered if stat["multiple"] else total_selections == answered


_BLOCK = re.compile(r"(?:\A|\n\n)(【全表统计｜(?P<table>[^\n]+?)】题目：(?P<question>.+?)\n"
                    r"分母：该题非空回答 (?P<answered>\d+) 条；全表 (?P<total>\d+) 条。"
                    r"(?P<kind>单选题。|多选题，每个选项按回答记录计数，比例之和可能超过100%。)\n"
                    r"(?P<options>.*?))(?=\n\n|\Z)", re.S)
_OPTION = re.compile(r"(?P<label>.+?)：(?P<count>\d+) 条（(?P<percent>\d+(?:\.\d+)?)%）(?:；|$)", re.S)


def archived_statistics(snapshot):
    """Legacy text is accepted only in the known bitable preamble, with all arithmetic checked."""
    metadata, content = snapshot["metadata"], snapshot["content"]
    if metadata.get("format") != "bitable":
        return []
    tables = metadata.get("tables") or []
    structured = metadata.get("statistics") if metadata.get("statistics_version") == 1 else None
    if structured is not None and not isinstance(structured, list):
        return []
    preambles = []
    for table in tables:
        marker = f"数据表：{table.get('name')}。全表统计：共 {table.get('records')} 条记录；记录条数不等于去重受访者人数。"
        if content.count(marker) != 1:
            continue  # Ambiguous or respondent-supplied lookalike headers are not statistics.
        start = content.index(marker)
        end_match = re.search(r"\n\n(?:【[^\n]*｜回答记录 \d+】|数据表：)", content[start + len(marker):])
        end = start + len(marker) + end_match.start() if end_match else len(content)
        preambles.append((start, end, table.get("name")))
    stats = []
    for match in _BLOCK.finditer(content):
        # Stats emitted by our importer precede answers within each table; respondent text is never parsed as a summary.
        if not any(start <= match.start(1) and match.end(1) <= end and table == match["table"] for start, end, table in preambles):
            continue
        options, cursor, valid = [], 0, True
        answered = int(match["answered"])
        if answered <= 0:
            continue
        for option in _OPTION.finditer(match["options"]):
            count = int(option["count"])
            if option.start() != cursor or abs(float(option["percent"]) - count / answered * 100) > .051:
                valid = False
                break
            options.append({"label": option["label"], "count": count})
            cursor = option.end()
        stat = {"table": match["table"], "question": match["question"], "answered": answered,
                "total_records": int(match["total"]), "multiple": match["kind"].startswith("多选"), "options": options}
        if not valid or cursor != len(match["options"]) or not valid_statistic(stat, tables):
            continue
        if structured is not None and not any(all(candidate.get(key) == stat[key] for key in stat)
                                               for candidate in structured if isinstance(candidate, dict)):
            continue
        stats.append({**stat, "text": match.group(1), "offset": match.start(1)})
    return stats


def select_statistics(store, question, evidence, limit=4):
    """Select related full-table questions from the exact versions used by retrieval."""
    query = set(tokens(question))
    focus = focus_for(question)
    if focus:
        for term in focus.aliases:
            query.update(tokens(term))
    expansions = {
        "棕毛": "brown ginger", "胶水": "glue bond seal adhesive", "自然": "natural", "持久": "lasting retention duration",
        "佩戴": "application apply wear comfort comfortable", "新手": "beginner beginners novice",
        "痛点": "problem concern challenge difficult", "刺激": "irritation sensitive burning",
        "关注": "important importance feature factor prefer priority look", "在意": "important feature factor prefer priority look",
        "特点": "feature attribute quality factor prefer", "需求": "need important want prefer feature",
        "喜欢": "like preference prefer", "价格": "price cost pay premium", "购买": "purchase buy buyout price",
        "年龄": "age old", "国家": "country from location", "性别": "gender male female",
    }
    for word, expansion in expansions.items():
        if word in question:
            query.update(tokens(expansion))
    demographic = bool(re.search(r"年龄|国家|地区|性别|age|country|gender|location", question, re.I))
    candidates, seen_sources = [], set()
    for source in evidence:
        key = (source["source_id"], source["digest"])
        if key in seen_sources:
            continue
        seen_sources.add(key)
        snapshot = store.snapshot(*key)
        if not snapshot:
            continue
        for stat in archived_statistics(snapshot):
            if focus and not focus.accepts(snapshot["title"], stat["question"]):
                continue
            if len(stat["options"]) > 100 or len(stat["text"]) > 12000:
                continue
            if not demographic and re.search(r"country|gender|\bage\b|年龄|国家|性别", stat["question"], re.I):
                continue
            field_tokens = Counter(tokens(stat["question"]))
            option_tokens = Counter(tokens(" ".join(item["label"] for item in stat["options"])))
            score = sum(4 * min(field_tokens[word], 2) + min(option_tokens[word], 1) for word in query)
            if not score:
                continue
            score /= math.sqrt(max(1, len(field_tokens)))
            candidates.append((score, source, snapshot, stat))
    result, per_source = [], Counter()
    for _, source, snapshot, stat in sorted(candidates, key=lambda row: row[0], reverse=True):
        if per_source[source["source_id"]] >= 2:
            continue
        offset, position = 0, 1
        for index, part in enumerate(passages(snapshot["content"]), 1):
            offset = snapshot["content"].find(part, offset)
            if offset <= stat["offset"] < offset + len(part):
                position = index
                break
            offset += len(part)
        result.append({key: value for key, value in stat.items() if key != "offset"} | {
            "statistic_id": f"S{len(result) + 1}", "source_id": source["source_id"], "title": snapshot["title"],
            "url": snapshot["url"], "kind": snapshot["kind"], "stage": snapshot["stage"], "digest": snapshot["digest"],
            "saved_at": snapshot["saved_at"], "position": position,
            "local_url": snapshot_url(source["source_id"], snapshot["digest"], position),
            "missing": stat["total_records"] - stat["answered"],
            "options": [{**item, "percent": round(item["count"] / stat["answered"] * 100, 1)} for item in stat["options"]],
        })
        per_source[source["source_id"]] += 1
        if len(result) >= limit:
            break
    return result


def verified_numeric_claim(text, stats):
    """Generated survey percentages/counts must agree with the cited structured statistics."""
    percentages = re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", text)
    counts = re.findall(r"(\d+)\s*(?:条|人|名|位|份(?:回答|问卷)|个(?:样本|受访者))", text)
    fractions = re.findall(r"(\d+)\s*/\s*(\d+)", text)
    if not percentages and not counts and not fractions:
        return True
    if not stats or re.search(r"\d+\s*(?:人|名|位|个受访者)", text):
        return False
    allowed_percentages = [item["percent"] for stat in stats for item in stat["options"]]
    allowed_counts = {value for stat in stats for value in [stat["answered"], stat["total_records"], stat["missing"], *[item["count"] for item in stat["options"]]]}
    return (all(any(abs(float(value) - expected) <= .051 for expected in allowed_percentages) for value in percentages)
            and all(int(value) in allowed_counts for value in counts)
            and all(any(int(denominator) == stat["answered"] and any(item["count"] == int(numerator) for item in stat["options"])
                        for stat in stats) for numerator, denominator in fractions))
