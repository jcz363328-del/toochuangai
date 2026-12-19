"""Encrypted user profiles, exact platform identities and reviewable questionnaire imports."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .research_workbench import (
    CONTACT,
    Problem,
    ident,
    integer,
    iso,
    pack,
    project,
    public,
    set_progress,
    text,
)

PLATFORMS = {"A": "legacy", "C": "instagram", "D": "tiktok", "E": "whatsapp", "F": "email"}
RESERVED = {"id", "recordid", "答卷编号", "提交时间", "提交编号"}


def norm(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(value)).casefold())


def dictionary(db):
    tags = {}
    for t in db.all("""SELECT code,label,section_name,value_kind,is_private,is_builtin,options_json,
             aliases_json,description FROM dbo.research_tags ORDER BY sort_order,code"""):
        t["options"] = json.loads(t.pop("options_json"))
        t["aliases"] = json.loads(t.pop("aliases_json"))
        tags[t["code"]] = t
    return tags


def save_tag(db, who, data):
    who.require_operator()
    db.lock("dictionary")
    tags = dictionary(db)
    code = text(data.get("code"), 40)
    name = text(data.get("label"), 128, True)
    old = tags.get(code)

    def values(key):
        raw = data.get(key, [])
        if not isinstance(raw, list) or len(raw) > 100:
            raise Problem("选项或问法过多")
        return list(dict.fromkeys(text(x, 150, True) for x in raw))

    options, aliases = values("options"), values("aliases")
    if code and (not old or old["is_private"]):
        raise Problem("不可编辑保密或不存在的字段")
    if old and old["is_builtin"] and old["label"] != name:
        raise Problem("内置字段名不可修改，请添加等价问法")
    for k, t in tags.items():
        if k != code and {norm(x) for x in [name, *aliases]} & {norm(x) for x in [t["label"], *t["aliases"]]}:
            raise Problem("名称或问法已关联其他字段")
    if old:
        db.run(
            """UPDATE dbo.research_tags SET label=%s,options_json=%s,aliases_json=%s,updated_by=%s,
               updated_at=SYSUTCDATETIME() WHERE code=%s""",
            name,
            pack(options),
            pack(aliases),
            who.uid,
            code,
        )
    else:
        code = "tag_" + ident()
        db.run(
            """INSERT dbo.research_tags(code,label,section_name,value_kind,is_private,is_builtin,
           options_json,aliases_json,description,sort_order,updated_by)
           VALUES (%s,%s,N'自定义标签',N'自定义标签',0,0,%s,%s,N'由用户部维护的自定义画像字段',1000,%s)""",
            code,
            name,
            pack(options),
            pack(aliases),
            who.uid,
        )
    return {"code": code}


def mapping(tags):
    return {norm(label): code for code, t in tags.items() for label in (t["label"], *t["aliases"])}


def account(code, value):
    value = unicodedata.normalize("NFKC", value).strip()
    if code == "A":
        return value
    value = value.casefold()
    if code == "F":
        return value if re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", value) else ""
    if code == "E":
        value = re.sub(r"[\s().-]", "", value)
        return value.lstrip("+") if re.fullmatch(r"\+?[1-9][0-9]{7,14}", value) else ""
    domain = PLATFORMS[code]
    value = re.sub(rf"^(?:https?://)?(?:www\.)?{domain}\.com/", "", value)
    value = value.split("?")[0].rstrip("/").removeprefix("@")
    if value in {
        "unknown",
        "null",
        "none",
        "instagram",
        "tiktok",
        "na",
        "n.a.",
        "no",
        "user",
        "test",
        "private",
    }:
        return ""
    return value if re.fullmatch(r"[a-z0-9_][a-z0-9._]{0,39}", value) else ""


def identities(db, fields):
    keys, invalid = {}, set()
    for code, plat in PLATFORMS.items():
        if not fields.get(code):
            continue
        for raw in re.split(r"[\n;,；，]+", fields[code]) if code != "A" else [fields[code]]:
            if not raw.strip():
                continue
            clean = account(code, raw)
            if clean:
                keys[db.token(plat + ":" + clean)] = (plat, raw.strip())
            else:
                invalid.add(code)
    return keys, invalid


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def put(profile, code, value, who, p=None):
    history = profile.setdefault(code, [])
    record = {
        "v": value,
        "at": now(),
        "by": who.uid,
        "p": p["id"] if p else "",
        "d": p["department"] if p else "",
    }
    if not history or any(history[-1][k] != record[k] for k in ("v", "p", "d")):
        history.append(record)


def visible(profile, who, tags):
    # Inspect each contribution independently. A restricted change cannot suppress a previous public value.
    values = {}
    for code, history in profile.items():
        if code not in tags or (tags[code]["is_private"] and not who.operator):
            continue
        last = next((r for r in reversed(history) if not r["d"] or who.sees(r["d"])), None)
        if (
            last
            and last["v"]
            and (who.operator or (not CONTACT.search(last["v"]) and public(last["v"]) == last["v"]))
        ):
            values[code] = last["v"]
    return values


def user(db, uid):
    row = db.one(
        "SELECT id,revision,profile_cipher FROM dbo.research_users WHERE id=%s AND merged_into IS NULL", uid
    )
    if not row:
        raise Problem("用户不存在或已合并", 404)
    return db.open(row["profile_cipher"]), row["revision"]


def store_user(db, who, uid, profile, revision=0, keys=None, pid=None):
    if revision:
        if (
            db.run(
                """UPDATE dbo.research_users SET profile_cipher=%s,revision=revision+1,updated_at=SYSUTCDATETIME()
                  WHERE id=%s AND revision=%s AND merged_into IS NULL""",
                db.seal(profile),
                uid,
                revision,
            )
            != 1
        ):
            raise Problem("档案已变更，请刷新后再保存", 409)
    else:
        db.run(
            "INSERT dbo.research_users(id,profile_cipher,created_by) VALUES(%s,%s,%s)",
            uid,
            db.seal(profile),
            who.uid,
        )
    for key, (plat, raw) in (keys or {}).items():
        db.run(
            """INSERT dbo.research_user_accounts(id,user_id,platform,lookup_key,value_cipher,project_id)
               VALUES(%s,%s,%s,%s,%s,%s)""",
            ident(),
            uid,
            plat,
            key,
            db.seal(raw),
            pid,
        )


def index(db):
    return {
        r["lookup_key"]: r["user_id"]
        for r in db.all("SELECT user_id,lookup_key FROM dbo.research_user_accounts")
    }


def save_user(db, who, data):
    who.require_operator()
    fields = data.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise Problem("请填写至少一项资料")
    db.lock("profiles")
    tags = dictionary(db)
    uid = text(data.get("id"), 32)
    fields = {k: text(v, 2000) for k, v in fields.items()}
    if not fields.keys() <= tags.keys() or "A" in fields or not uid and not any(fields.values()):
        raise Problem("请检查档案字段")
    keys, bad = identities(db, fields)
    if bad:
        raise Problem("请检查平台用户名、国际号码或邮箱格式")
    known = index(db)
    duplicates = sorted({known[k] for k in keys if k in known} - {uid})
    if duplicates:
        raise Problem("发现可能重复的档案，请打开已有档案补充", 409, matches=duplicates)
    profile, rev = user(db, uid) if uid else ({}, 0)
    if uid and integer(data.get("revision")) != rev:
        raise Problem("档案已被其他人更新，请刷新", 409)
    uid = uid or ident()
    for code, val in fields.items():
        if code not in PLATFORMS:
            if val and tags[code]["options"] and val not in tags[code]["options"]:
                raise Problem(tags[code]["label"] + "不在标签选项中")
            put(profile, code, val, who)
    store_user(db, who, uid, profile, rev, {k: v for k, v in keys.items() if k not in known})
    return {"id": uid}


def merge(db, who, data):
    who.require_operator()
    db.lock("profiles")
    target, source = (text(data.get(k), 32, True) for k in ("id", "source"))
    if source == target:
        raise Problem("请指定两个不同的用户")
    a, rev = user(db, target)
    b, other = user(db, source)
    if (integer(data.get("revision")), integer(data.get("other_revision"))) != (rev, other):
        raise Problem("档案有更新，请先重新查看", 409)
    for code, history in b.items():
        a[code] = history + a.get(code, [])
    store_user(db, who, target, a, rev)
    db.run("UPDATE dbo.research_user_accounts SET user_id=%s WHERE user_id=%s", target, source)
    db.run(
        "UPDATE dbo.research_responses SET user_id=%s,updated_at=SYSUTCDATETIME() WHERE user_id=%s",
        target,
        source,
    )
    db.run(
        """UPDATE dbo.research_users SET merged_into=%s,merged_at=SYSUTCDATETIME(),merged_by=%s,
           updated_at=SYSUTCDATETIME(),revision=revision+1 WHERE id=%s""",
        target,
        who.uid,
        source,
    )
    return {"id": target}


def profiles(db, who, tags):
    for row in db.all(
        "SELECT id,profile_cipher FROM dbo.research_users WHERE merged_into IS NULL ORDER BY updated_at DESC,id"
    ):
        fields = visible(db.open(row["profile_cipher"]), who, tags)
        if fields or who.operator:
            yield row["id"], fields


# Counts, choices and rows must all come from the same permission-filtered profiles.
DIRECTORY_FILTERS = ("BQ", "H", "M", "U", "V", "Y", "BT")
DIRECTORY_COVERAGE = {"brand": ("BQ",), "region": ("H",), "preference": ("U", "V", "Y")}


def people(db, who, query):
    tags = dictionary(db)
    q = text(query.get("q"), 100).casefold()
    key, value = text(query.get("code"), 40), text(query.get("value"), 100).casefold()
    offset = integer(query.get("offset", 0))
    size = integer(query.get("size", 30), 1)
    coverage = text(query.get("coverage"), 20)
    filters = query.get("filters", {})
    if size > 60 or (coverage and coverage not in DIRECTORY_COVERAGE):
        raise Problem("无效的分页或资料范围")
    if not isinstance(filters, dict) or any(k not in DIRECTORY_FILTERS for k in filters):
        raise Problem("无效的用户筛选条件")
    selected = {k: text(v, 2000) for k, v in filters.items() if v}
    rows = []
    total = 0
    summary = dict(all=0, **dict.fromkeys(DIRECTORY_COVERAGE, 0))
    facets = {k: Counter() for k in DIRECTORY_FILTERS}
    matched = set()
    if who.operator and q:
        keys, _ = identities(db, {c: q for c in PLATFORMS})
        lookup = index(db)
        matched = {lookup[k] for k in keys if k in lookup}
    for uid, fields in profiles(db, who, tags):
        summary["all"] += 1
        present = {name for name, codes in DIRECTORY_COVERAGE.items() if any(fields.get(k) for k in codes)}
        for name in present:
            summary[name] += 1
        # Each profile counts once per option, including multi-select imports.
        choices = {}
        for k, counts in facets.items():
            raw = fields.get(k, "")
            parts = [raw] if k == "BT" else re.split("[；;]", raw)
            choices[k] = {v.strip() for v in parts if v.strip()}
            counts.update(choices[k])
        if coverage and coverage not in present:
            continue
        if any(v not in choices[k] for k, v in selected.items()):
            continue
        if value and value not in fields.get(key, "").casefold():
            continue
        if q and uid not in matched and q not in uid and not any(q in v.casefold() for v in fields.values()):
            continue
        if offset <= total < offset + size:
            rows.append(
                {"id": uid, "fields": {k: fields[k] for k in ("B", *DIRECTORY_FILTERS) if k in fields}}
            )
        total += 1
    return {
        "rows": rows,
        "total": total,
        "summary": summary,
        "facets": {k: sorted(c.items(), key=lambda x: (-x[1], x[0])) for k, c in facets.items()},
    }


def detail(db, who, uid):
    tags = dictionary(db)
    profile, revision = user(db, uid)
    fields = visible(profile, who, tags)
    if not fields and not who.operator:
        raise Problem("用户不存在", 404)
    response = {"id": uid, "fields": fields}
    if who.operator:
        accounts = db.all(
            "SELECT platform,value_cipher FROM dbo.research_user_accounts WHERE user_id=%s", uid
        )
        response.update(
            revision=revision,
            history={k: v for k, v in profile.items() if k in tags},
            accounts=[{"platform": a["platform"], "value": db.open(a["value_cipher"])} for a in accounts],
        )
    response["studies"] = [
        iso(p)
        for p in db.all(
            """SELECT DISTINCT p.id,p.title,p.department,p.status
        FROM dbo.research_projects p JOIN dbo.research_responses r ON r.project_id=p.id WHERE r.user_id=%s""",
            uid,
        )
        if who.sees(p["department"])
    ]
    return response


def read_rows(file, legacy=False):
    if not file:
        raise Problem("请选择文件")
    content = file.read(12 * 1024 * 1024 + 1)
    if not content or len(content) > 12 * 1024 * 1024:
        raise Problem("空文件或文件超过 12 MB")
    suffix = Path(file.filename or "").suffix.lower()
    book = None
    try:
        if suffix == ".xlsx":
            from openpyxl import load_workbook

            with ZipFile(BytesIO(content)) as archive:
                if sum(f.file_size for f in archive.infolist()) > 90 * 1024 * 1024:
                    raise Problem("文件解压后过大")
            book = load_workbook(BytesIO(content), read_only=True, data_only=True)
            sheet = book.worksheets[0]
            sheet.reset_dimensions()  # The supplied export declares A1 even though it contains 97 columns.
            rows = sheet.iter_rows(values_only=True)
        elif suffix == ".csv":
            rows = csv.reader(StringIO(content.decode("utf-8-sig")))
        else:
            raise Problem("请选择 XLSX 或 UTF-8 CSV")
        headers = [str(x or "").strip() for x in next(rows)]
        start_line = 2
        if legacy and not any(h.startswith("用户记录ID") for h in headers):
            headers = [str(x or "").strip() for x in next(rows)]
            start_line = 3
        if legacy:
            headers = [
                re.sub(r"[（(][\d,]+\s*条[）)]$", "", x.removeprefix("【保密】")).strip() for x in headers
            ]
        if len(headers) > 300 or not all(headers) or len({norm(h) for h in headers}) != len(headers):
            raise Problem("表头存在空列、重名或超过 300 列，请核对")
        output = []
        for line, row in enumerate(rows, start_line):
            if line > 10003 or len(row) > len(headers) or len(output) >= 10000:
                raise Problem("请核对列数，单次最多 10000 行")
            values = {k: text(v, 16000) for k, v in zip(headers, row) if v is not None and str(v).strip()}
            if values:
                output.append((line, values))
        if not output:
            raise Problem("未读到有效记录")
        return hashlib.sha256(content).hexdigest(), headers, output
    except (BadZipFile, StopIteration, UnicodeError, ValueError, KeyError, csv.Error) as exc:
        raise Problem("文件无效，请检查首张表和表头") from exc
    finally:
        if book:
            book.close()


def apply_answers(profile, answers, tags, who, p, fields, bad):
    review = {"pending": [], "mapped": {}, "actions": []}
    for question, val in answers.items():
        code = fields.get(norm(question))
        if norm(question) in RESERVED:
            continue
        if code in PLATFORMS and code not in bad and code != "A":
            continue
        prev = profile.get(code, [])
        if (
            not code
            or tags[code]["is_private"]
            or CONTACT.search(val)
            or len(val) > 160
            or (tags[code]["options"] and val not in tags[code]["options"])
            or (prev and prev[-1]["v"] != val)
            or re.search(
                r"不确定|不清楚|不知道|不适用|说不准|可能|不喜欢|不是|maybe|^[-—/]+$|^n/?a$|^其他$",
                val,
                re.IGNORECASE,
            )
        ):
            review["pending"].append(question)
        else:
            put(profile, code, val, who, p)
            review["mapped"][question] = code
    return review


def flush_legacy(db, batch):
    """Write parents before identities, keeping each statement below SQL Server's parameter limit."""
    if not batch:
        return
    users, accounts = [], []
    for uid, payload, actor_id, keys in batch:
        users.extend((uid, payload, actor_id))
        for token, (platform, raw) in keys.items():
            accounts.extend((ident(), uid, platform, token, db.seal(raw)))
    db.run(
        "INSERT dbo.research_users(id,profile_cipher,created_by) VALUES "
        + ",".join(["(%s,%s,%s)"] * len(batch)),
        *users,
    )
    for i in range(0, len(accounts), 1000):
        chunk = accounts[i : i + 1000]
        db.run(
            "INSERT dbo.research_user_accounts(id,user_id,platform,lookup_key,value_cipher) VALUES "
            + ",".join(["(%s,%s,%s,%s,%s)"] * (len(chunk) // 5)),
            *chunk,
        )
    batch.clear()


def ingest(db, who, file, data, legacy=False):
    who.require_operator()
    digest, headers, rows = read_rows(file, legacy)
    write = data.get("confirm") == digest
    if write:
        db.lock("profiles")
    p = None if legacy else project(db, who, data.get("id"), write)
    if p and p["status"] != "active":
        raise Problem("请在进行中的项目导入结果")
    tags = dictionary(db)
    mapping_by_name = mapping(tags)
    columns = [mapping_by_name.get(norm(h)) for h in headers]
    if legacy and ("A" not in columns or None in columns):
        raise Problem("用户首表必须包含用户记录ID，且每一列都要匹配字段库")
    if len(set(filter(None, columns))) != len(list(filter(None, columns))):
        raise Problem("多列指向同一字段，请先核对表头")
    lookup = index(db)
    frequencies = Counter()
    if legacy:
        for _, answers in rows:
            raw = {mapping_by_name[norm(k)]: v for k, v in answers.items()}
            frequencies.update(identities(db, raw)[0].keys())
    existing = (
        {
            r["source_key"]
            for r in db.all("SELECT source_key FROM dbo.research_responses WHERE project_id=%s", p["id"])
        }
        if p
        else set()
    )
    counts, issues, batch = Counter(), [], []
    for line, answers in rows:
        external = next(
            (v for h, v in answers.items() if norm(h) in ("答卷编号", "提交编号", "recordid")), None
        )
        source = db.token(external or f"{digest}:{line}")
        if source in existing:
            counts["skipped"] += 1
            continue
        fields = {mapping_by_name[norm(k)]: v for k, v in answers.items() if norm(k) in mapping_by_name}
        if not legacy:
            fields.pop("A", None)
        keys, bad = identities(db, fields)
        hits = {lookup[k] for k in keys if k in lookup and (legacy or keys[k][0] != "email")}
        if legacy:
            legacy_id = next((k for k, v in keys.items() if v[0] == "legacy"), None)
            if legacy_id in lookup:
                counts["skipped"] += 1
                continue
            # Avoid merging two source IDs on a shared phone, recycled account or placeholder.
            if not legacy_id or hits or bad or any(frequencies[k] > 1 for k in keys):
                issues.append(line)
                counts["conflict"] += 1
                continue
            status = "created"
        elif len(hits) > 1 or bad or any(lookup[k] not in hits for k in keys if k in lookup):
            status = "conflict"
            issues.append(line)
        elif hits:
            status = "matched"
        elif any(v[0] != "email" for v in keys.values()):
            status = "created"
        else:
            status = "anonymous"
        counts[status] += 1
        uid = None
        review = {"pending": [], "mapped": {}, "actions": []}
        if status in ("created", "matched"):
            uid = ident() if status == "created" else next(iter(hits))
            new_keys = {k: v for k, v in keys.items() if k not in lookup}
            lookup.update(dict.fromkeys(keys, uid))
            if write:
                profile, rev = user(db, uid) if hits else ({}, 0)
                if legacy:
                    for code, value in fields.items():
                        if code not in PLATFORMS:
                            put(profile, code, value, who)
                    batch.append((uid, db.seal(profile), who.uid, new_keys))
                    if len(batch) >= 80:
                        flush_legacy(db, batch)
                else:
                    review = apply_answers(profile, answers, tags, who, p, mapping_by_name, bad)
                    store_user(db, who, uid, profile, rev, new_keys, p["id"])
        existing.add(source)
        if write and p:
            db.run(
                """INSERT dbo.research_responses(id,project_id,user_id,source_key,answers_cipher,
                review_cipher,match_status,pending_count,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                ident(),
                p["id"],
                uid,
                source,
                db.seal(answers),
                db.seal(review),
                status,
                len(review["pending"]),
                who.uid,
            )
    flush_legacy(db, batch)
    if p and write and counts["skipped"] != len(rows):
        set_progress(
            db,
            p,
            who.uid,
            "import",
            max(p["received_count"], len(existing)),
            p["valid_count"],
            "已导入原始记录，待核定有效量",
        )
    return {"digest": digest, "saved": write, "total": len(rows), "counts": dict(counts), "issues": issues}


def pending(db, who, pid):
    who.require_operator()
    project(db, who, pid)
    result = []
    for item in db.all(
        """SELECT TOP (100) id,user_id,match_status,answers_cipher,review_cipher FROM dbo.research_responses
                    WHERE project_id=%s AND (pending_count>0 OR match_status='conflict') ORDER BY created_at,id""",
        pid,
    ):
        review = db.open(item.pop("review_cipher"))
        answers = db.open(item.pop("answers_cipher"))
        questions = review["pending"] if item["user_id"] else answers.keys()
        result.append(dict(item, answers={k: answers[k] for k in questions}))
    return {"rows": result}


def confirm(db, who, data):
    who.require_operator()
    db.lock("profiles")
    p = project(db, who, data.get("id"), True)
    row = db.one(
        """SELECT id,user_id,match_status,answers_cipher,review_cipher FROM dbo.research_responses
              WITH (UPDLOCK) WHERE id=%s AND project_id=%s""",
        text(data.get("response_id"), 32, True),
        p["id"],
    )
    if not row:
        raise Problem("记录不存在", 404)
    answers = db.open(row["answers_cipher"])
    review = db.open(row["review_cipher"])
    tags = dictionary(db)
    uid, status = row["user_id"], row["match_status"]
    if status == "conflict":
        uid = text(data.get("user_id"), 32) or None
        status = "matched" if uid else "anonymous"
        if uid:
            user(db, uid)
            review["pending"] = list(answers)
    else:
        question = text(data.get("question"), 1000, True)
        if question not in review["pending"] or not uid:
            raise Problem("此题已处理或没有关联档案", 409)
        code = text(data.get("code"), 40)
        if code:
            if code not in tags or code in PLATFORMS:
                raise Problem("请在用户资料页单独维护身份账号")
            value = text(data.get("value", answers[question]), 2000, True)
            src = mapping(tags).get(norm(question))
            if not tags[code]["is_private"] and (CONTACT.search(value) or (src and tags[src]["is_private"])):
                raise Problem("受限资料不可写入公开字段")
            if tags[code]["options"] and value not in tags[code]["options"]:
                raise Problem("请先核对标签选项")
            profile, rev = user(db, uid)
            put(profile, code, value, who, p)
            store_user(db, who, uid, profile, rev)
            review["mapped"][question] = code
        review["pending"].remove(question)
    review["actions"].append(
        {
            "by": who.uid,
            "at": now(),
            "question": data.get("question"),
            "user_id": uid,
            "code": data.get("code"),
        }
    )
    db.run(
        """UPDATE dbo.research_responses SET review_cipher=%s,pending_count=%s,user_id=%s,
              match_status=%s,updated_at=SYSUTCDATETIME() WHERE id=%s""",
        db.seal(review),
        len(review["pending"]),
        uid,
        status,
        row["id"],
    )
    return {"ok": True}


def distributions(db, pid, tags):
    labels = mapping(tags)
    stats = {}
    # Free text and unreviewed questions stay in the private review queue.
    for row in db.all("SELECT answers_cipher FROM dbo.research_responses WHERE project_id=%s", pid):
        for q, v in db.open(row["answers_cipher"]).items():
            code = labels.get(norm(q))
            if (
                code
                and not tags[code]["is_private"]
                and not CONTACT.search(v)
                and public(v) == v
                and len(v) <= 60
            ):
                stats.setdefault(code, Counter())[v] += 1
    return {
        tags[k]["label"]: {
            "answered": sum(c.values()),
            "values": {v: n for v, n in c.most_common(12) if n >= 5},
        }
        for k, c in stats.items()
        if sum(c.values()) >= 5
    }


def recruitment(db, who, data, record=False):
    """Rank eligible contacts; logging an invitation never sends a message."""
    from datetime import timedelta

    from .research_workbench import terms

    who.require_operator()
    if record:
        db.lock("profiles")
    p = project(db, who, data.get("id"), record)
    if p["status"] != "active":
        raise Problem("只可在进行中的项目筛选招募对象")
    tags = dictionary(db)
    code = text(data.get("code"), 40)
    value = text(data.get("value"), 100).casefold()
    if value and (code not in tags or tags[code]["is_private"]):
        raise Problem("请选择非保密筛选字段")
    since = datetime.now(timezone.utc) - timedelta(days=30)
    recent, same = set(), set()
    for row in db.all("""SELECT DISTINCT r.user_id,p.id,p.title,p.details,r.created_at
                FROM dbo.research_responses r JOIN dbo.research_projects p ON p.id=r.project_id
                WHERE r.user_id IS NOT NULL"""):
        if row["created_at"] >= since.replace(tzinfo=None):
            recent.add(row["user_id"])
        if (
            row["id"] == p["id"]
            or norm(row["title"]) == norm(p["title"])
            or norm(row["details"]) == norm(p["details"])
        ):
            same.add(row["user_id"])
    excluded = Counter()
    pool = []
    wanted = terms(" ".join([p["title"], p["details"], p["audience"] or ""]))
    for row in db.all("""SELECT u.id,u.profile_cipher,u.revision FROM dbo.research_users u
             WHERE merged_into IS NULL AND EXISTS(SELECT 1 FROM dbo.research_user_accounts a
             WHERE a.user_id=u.id AND a.platform<>'legacy') ORDER BY u.id"""):
        uid = row["id"]
        if record and uid != data.get("user_id"):
            continue
        profile = db.open(row["profile_cipher"])
        fields = visible(profile, who, tags)
        if value and value not in fields.get(code, "").casefold():
            continue
        consent = [fields.get("CB", "")]
        if p["kind"] == "深访":
            consent.append(fields.get("CA", ""))
        if any(
            re.search(
                r"拒绝|拒访|不愿|不同意|不要联系|不接受|不参加|不想|不感兴趣|^否$|^no\b|^false$|^0$",
                x,
                re.IGNORECASE,
            )
            for x in consent
        ):
            excluded["拒访或不愿参与"] += 1
            continue
        if uid in same:
            excluded["已参加本项目或相同主题"] += 1
            continue
        if uid in recent or any(
            x["p"] == p["id"] or x["at"] >= since.isoformat() for x in profile.get("_invites", [])
        ):
            excluded["已邀请或近期参与"] += 1
            continue
        if record:
            profile.setdefault("_invites", []).append({"at": now(), "p": p["id"], "by": who.uid})
            store_user(db, who, uid, profile, row["revision"])
            return {"ok": True}
        matched = {
            tags[k]["label"]: v
            for k, v in fields.items()
            if not tags[k]["is_private"]
            and not CONTACT.search(v)
            and (k == code and value or wanted & terms(v))
        }
        pool.append({"id": uid, "matched": matched, "score": len(matched)})
    if record:
        raise Problem("候选资格发生变化，请重新筛选", 409)
    pool.sort(key=lambda x: -x["score"])
    return {"rows": pool[:50], "total": len(pool), "excluded": dict(excluded)}
