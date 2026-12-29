"""Private, per-person interview plans. No raw answers are put into model prompts."""
import csv
from collections import defaultdict
from io import BytesIO, StringIO
import re

from werkzeug.datastructures import FileStorage

from .research_decision import SYNONYMS, assess, usable, named_value
from .research_people import PLATFORMS, RESERVED, USER_HEADERS, mapping, norm
from .research_workbench import public, terms


def _canonical(value):
    value = re.sub(r"^\s*(?:[Qq]?\d{1,3}[.、:：)）\s]+|第[一二三四五六七八九十\d]+题)", "", value)
    return norm(re.sub(r"请问|请填写|请描述|您的|你的|您|你|是什么|是什么样的|[（(](?:单选|多选|必填)[）)]", "", value))


def labels(tags):
    result = mapping(tags)
    for code, aliases in USER_HEADERS.items():
        if code in tags:
            for alias in aliases:
                result.setdefault(norm(alias), code)
    result.update({_canonical(key): code for key, code in list(result.items()) if _canonical(key)})
    return result


def bind_headers(tags, headers):
    names = labels(tags)
    for header in headers:
        code = names.get(_canonical(header))
        if code:
            names.setdefault(norm(header), code)
    return names


def _questions(contents, suffix, names, tags):
    rows = csv.reader(StringIO(contents)) if suffix == "csv" else (s.split(" | ") for s in contents.splitlines())
    for row in rows:
        for cell in row:
            for value in re.split(r"(?<=[?？])|[\n；;]", cell):
                value = value.strip(" \t\"")
                key = _canonical(value)
                code = names.get(key)
                if (not key or key in RESERVED or len(value) > 240 or not usable(value)
                        or code in PLATFORMS or (code and tags[code]["is_private"])):
                    continue
                if code or re.search(r"[？?]|^(?:请|如何|为什么|是否|哪|[Qq]?\d+[.、：:])|^(?:what|how|which|why)\b", value, re.I):
                    yield key, value, code


def outline(db, p, tags, names):
    from .research_agent import file_text

    questions = {}
    warning = ""
    if p["file_name"]:
        data = db.one("SELECT file_cipher FROM dbo.research_projects WHERE id=%s", p["id"])
        raw = db.open(data["file_cipher"], raw=True)
        try:
            content = file_text(FileStorage(stream=BytesIO(raw), filename=p["file_name"]))
            for key, value, code in _questions(content, p["file_name"].lower().split(".")[-1], names, tags):
                questions.setdefault(code or key, (key, value, code))
                if len(questions) == 100:
                    warning = "仅核对前 100 个可识别问题，其余请人工复核。"
                    break
        except Exception:
            warning = "附件无法解析，已按业务问题筛选，请人工核对提纲。"
    _, marker, prompts = p["details"].partition("【补充提纲】")
    if marker or not questions:
        for key, value, code in _questions(prompts if marker else p["details"], "", names, tags):
            questions.setdefault(code or key, (key, value, code))
    if not questions:
        warning = warning or "未识别逐题提纲，已按需求生成建议问题，联系前请核对具体问法。"
        for value in assess(public(p["details"]), [], [])["questions"]:
            key = _canonical(value)
            questions[key] = (key, value, names.get(key))
    return list(questions.values()), warning


def equivalent(left, right):
    if left == right:
        return True
    if min(len(left), len(right)) < 6:
        return False
    if re.findall(r"\d+|不|没|未|否|以前|现在|最近", left) != re.findall(r"\d+|不|没|未|否|以前|现在|最近", right):
        return False
    a, b = terms(left), terms(right)
    return bool(a and b and len(a & b) / len(a | b) >= .82)


def previous(db, who, p, tags, names, since):
    recent, same = set(), set()
    answered = defaultdict(set)
    interests = defaultdict(set)
    rows = db.all("""SELECT r.user_id,p.id,p.title,p.details,p.department,r.created_at,
            r.answers_cipher,r.review_cipher FROM dbo.research_responses r
            JOIN dbo.research_projects p ON p.id=r.project_id WHERE r.user_id IS NOT NULL""")
    for row in rows:
        uid = row["user_id"]
        if row["created_at"] >= since.replace(tzinfo=None):
            recent.add(uid)
        if (row["id"] == p["id"] or norm(row["title"]) == norm(p["title"])
                or norm(row["details"]) == norm(p["details"])):
            same.add(uid)
        if not who.sees(row["department"]) or uid in same or uid in recent:
            continue
        review = db.open(row["review_cipher"])
        for q, val in db.open(row["answers_cipher"]).items():
            if q in review.get("ignored", []):
                continue
            val = review.get("values", {}).get(q, val)
            key = _canonical(q)
            code = review.get("mapped", {}).get(q) or names.get(key)
            if (not key or key in RESERVED or code in PLATFORMS or not usable(val)
                    or (code and (code not in tags or tags[code]["is_private"]))):
                continue
            # Unknown wording may still be an exact repeat. Do not infer a
            # profile field or use a disputed answer for matching until reviewed.
            answered[uid].add(key)
            if q not in review.get("pending", []) and code:
                answered[uid].add(code)
                interests[uid].update(terms(val))
    return recent, same, answered, interests


def plan(questions, known, fields):
    skip, ask = [], []
    for key, prompt, code in questions:
        if ((code and (usable(fields.get(code)) or code in known)) or key in known or
                any(equivalent(key, old) for old in known)):
            skip.append(prompt)
        else:
            ask.append(prompt)
    return ask, skip


def match(fields, tags, wanted, target, code, value):
    matched, preferred = {}, []
    for k, v in fields.items():
        if tags[k]["is_private"] or not usable(v):
            continue
        direct = bool(target and any(named_value(part, target) for part in re.split("[；;、,，]", v)))
        if direct:
            preferred.append(tags[k]["label"])
        if direct or (k == code and value) or wanted & terms(v):
            matched[tags[k]["label"]] = v[:100]
    return matched, preferred


def target_groups(target):
    groups = []
    for dimension in (("美国", "英国", "加拿大"), ("新手", "老客"), ("敏感肌",)):
        options = [key for key in dimension if any(norm(word) in target for word in SYNONYMS[key])]
        if options:
            groups.append({norm(x) for key in options for x in SYNONYMS[key]})
    return groups


def fits_groups(groups, fields, tags):
    if not groups:
        return True
    values = {norm(part) for k, v in fields.items() if not tags[k]["is_private"] and len(v) <= 60
              for part in re.split("[；;、,，]", v)}
    return all(group & values for group in groups)
