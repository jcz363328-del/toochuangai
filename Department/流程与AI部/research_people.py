"""Encrypted user profiles, exact platform identities and reviewable questionnaire imports."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone
from io import BytesIO, StringIO
from itertools import chain, islice
from pathlib import Path
from threading import Lock
from time import monotonic
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from . import research_images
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

from . import research_controls as controls

PLATFORMS = {"A": "legacy", "C": "instagram", "D": "tiktok", "E": "whatsapp", "F": "email"}
RESERVED = {"id", "recordid", "答卷编号", "提交时间", "提交编号"}


def norm(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(value)).casefold())


def dictionary(db):
    tags = {}
    privacy = controls.current()["fields"]
    for t in db.all("""SELECT code,label,section_name,value_kind,is_private,is_builtin,options_json,
             aliases_json,description FROM dbo.research_tags ORDER BY sort_order,code"""):
        t["is_private"] = privacy.get(t["code"], t["is_private"])
        t["options"] = json.loads(t.pop("options_json"))
        t["aliases"] = json.loads(t.pop("aliases_json"))
        tags[t["code"]] = t
    return tags


def save_tag(db, who, data):
    if data.get("code") or not who.can_add_tags:
        who.require_operator()
    db.lock("dictionary")
    tags = dictionary(db)
    code = text(data.get("code"), 40)
    name = text(data.get("label"), 128, True)
    if not norm(name):
        raise Problem("标签名称需要包含文字或数字")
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
    private = who.can_read_private
    values = {}
    for code, history in profile.items():
        if code not in tags or not who.sees_field(code, tags[code]):
            continue
        last = next((r for r in reversed(history) if not r["d"] or who.sees(r["d"])), None)
        if (
            last
            and last["v"]
            and (private or tags[code]["is_private"] or (not CONTACT.search(last["v"]) and public(last["v"]) == last["v"]))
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


def save_user(db, who, data, *, avatar=None):
    if not who.can_add_tags or not data.get("id"):
        who.require_operator()
    action = data.get("avatar_action", "")
    if action or avatar is not None:
        who.require_operator()
        if not who.can_view_portraits:
            raise Problem("当前账号无权编辑头像", 403)
        if action not in ("upload", "remove", "default") or (action == "upload") != bool(avatar):
            raise Problem("头像操作无效")
    fields = data.get("fields")
    if not isinstance(fields, dict) or not fields and not (action and data.get("id")):
        raise Problem("请填写至少一项资料")
    db.lock("profiles")
    tags = dictionary(db)
    uid = text(data.get("id"), 32)
    if not who.operator and (not uid or any(
        k not in tags or tags[k]["is_builtin"] or tags[k]["is_private"] or not k.startswith("tag_")
        for k in fields
    )):
        raise Problem("只能为已有档案设置自定义标签", 403)
    fields = {k: text(v, 2000) for k, v in fields.items()}
    if any(k in tags and not who.sees_field(k, tags[k]) for k in fields):
        raise Problem("无权修改保密字段", 403)
    if not fields.keys() <= tags.keys() or "A" in fields or not uid and not any(fields.values()):
        raise Problem("请检查档案字段")
    keys, bad = identities(db, fields)
    if bad:
        raise Problem("请检查平台用户名、国际号码或邮箱格式")
    known = index(db) if keys else {}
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
    if action:
        research_images.save_avatar(db, who, uid, action, avatar)
    return {"id": uid}


def merge(db, who, data):
    who.require_operator()
    who.require_private_read()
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
    if research_images.installed(db):
        db.run("UPDATE dbo.research_user_images SET user_id=%s WHERE user_id=%s", target, source)
    if research_images.avatars_installed(db):
        # Keep the target's explicit choice, including an intentionally hidden photo.
        db.run("""UPDATE dbo.research_user_avatars SET user_id=%s WHERE user_id=%s
                  AND NOT EXISTS (SELECT 1 FROM dbo.research_user_avatars WHERE user_id=%s)""",
               target, source, target)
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
    sql = "SELECT id,profile_cipher FROM dbo.research_users WHERE merged_into IS NULL ORDER BY updated_at DESC,id"
    include_empty = who.can_read_private
    for row in db.all(sql):
        fields = visible(db.open(row["profile_cipher"]), who, tags)
        if fields or include_empty:
            yield row["id"], fields


# Counts, choices and rows must all come from the same permission-filtered profiles.
DIRECTORY_DETAILS = ("M", "N", "O", "G", "H")  # 年龄、族裔、肤色、职业、国家
DIRECTORY_FILTERS = ("BQ", *DIRECTORY_DETAILS, "U", "V", "Y", "BT")
DIRECTORY_FIELDS = ("B", *DIRECTORY_DETAILS)
DIRECTORY_MISSING = {
    "", "-", "--", "—", "/", "?", "？", "未知", "不详", "暂无", "未填写", "未提供", "未记录", "未收集",
    "待确认", "未确认", "不确定", "不清楚", "不愿透露", "暂不透露", "保密", "unknown", "null", "n/a", "na", "none",
}
DIRECTORY_COVERAGE = {"brand": ("BQ",), "region": ("H",), "preference": ("U", "V", "Y")}
DIRECTORY_COLUMNS = frozenset(DIRECTORY_FIELDS + DIRECTORY_FILTERS)


class DirectoryCache:
    """Short-lived, process-local projections. Never cache account data or profile histories."""

    def __init__(self, ttl=180):
        self.ttl = ttl
        self.entries = OrderedDict()
        self.lock = Lock()

    def get(self, scope, version):
        with self.lock:
            now = monotonic()
            for key in [key for key, (expires, _, _) in self.entries.items() if expires <= now]:
                del self.entries[key]
            if scope in self.entries and self.entries[scope][1] == version:
                self.entries.move_to_end(scope)
                return self.entries[scope][2]

    def put(self, scope, version, rows):
        if len(rows) > 10000:
            return
        with self.lock:
            self.entries[scope] = (monotonic() + self.ttl, version, rows)
            self.entries.move_to_end(scope)
            while len(self.entries) > 6:
                self.entries.popitem(last=False)


def directory_scope(db, who, tags):
    # Bind to the current data key, subject, department grants and field visibility.
    if not db.key:
        return ""
    return db.token(pack([
        "directory-v2", who.uid, sorted(who.departments.items()), who.admin, who.scope, who.reader,
        who.operator, who.can_read_private, who.can_read_private_columns, who.can_view_portraits,
        sorted((code, bool(tag["is_private"])) for code, tag in tags.items()),
    ]))


def _directory_profiles(db, who, tags, cache, scope):
    portraits = who.can_view_portraits and research_images.installed(db)
    avatars = who.can_view_portraits and research_images.avatars_installed(db)
    # Recheck active IDs, revisions, ordering and image associations even on hits.
    # An import, edit or merge on another worker must be visible on the next request.
    select = "SELECT u.id,u.revision"
    source = " FROM dbo.research_users u"
    if avatars:
        fallback = "p.portrait_id" if portraits else "NULL"
        select += f",CASE WHEN a.user_id IS NULL THEN {fallback} ELSE a.image_id END AS portrait_id"
        source += " LEFT JOIN dbo.research_user_avatars a ON a.user_id=u.id"
    elif portraits:
        select += ",p.portrait_id"
    if portraits:
        source += """ LEFT JOIN (
            SELECT user_id, MIN(id) AS portrait_id FROM dbo.research_user_images
            WHERE match_status='linked' AND image_kind='portrait' GROUP BY user_id
        ) p ON p.user_id=u.id"""
    source += " WHERE u.merged_into IS NULL ORDER BY u.updated_at DESC,u.id"
    if cache is not None and scope:
        # Compare a fixed-size stamp in SQL Server instead of transferring thousands of IDs.
        version = db.one(
            "SELECT HASHBYTES('SHA2_256', (" + select + source + " FOR JSON PATH)) AS stamp"
        )["stamp"]
        saved = cache.get(scope, version)
        if saved is not None:
            yield from saved
            return

    snapshot = []
    include_empty = who.can_read_private_columns or any(
        k in tags and not tags[k]["is_private"] for k in PLATFORMS)
    for row in db.all(select + ",u.profile_cipher" + source):
        fields = visible(db.open(row["profile_cipher"]), who, tags)
        if not fields and not include_empty:
            continue
        if cache is not None and scope:
            fields = {k: v for k, v in fields.items() if k in DIRECTORY_COLUMNS}
            snapshot.append((row["id"], fields, row.get("portrait_id")))
        yield row["id"], fields, row.get("portrait_id")
    if cache is not None and scope:
        cache.put(scope, version, snapshot)


def _page_columns(db, who, tags, rows, columns):
    """Fetch extra fields only for this page. Keep the shared projection small."""
    if not rows:
        return
    profiles_by_id = {r["id"]: r["fields"] for r in rows}
    ids = list(profiles_by_id)
    params = ",".join(["%s"] * len(ids))
    extra = columns - DIRECTORY_COLUMNS - PLATFORMS.keys()
    if extra:
        for row in db.all(
            f"SELECT id,profile_cipher FROM dbo.research_users WHERE merged_into IS NULL AND id IN ({params})",
            *ids,
        ):
            fields = visible(db.open(row["profile_cipher"]), who, tags)
            profiles_by_id[row["id"]].update({k: fields[k] for k in extra if k in fields})
    accounts = {platform: code for code, platform in PLATFORMS.items() if code in columns}
    if accounts:
        for row in db.all(
            f"""SELECT user_id,platform,value_cipher FROM dbo.research_user_accounts
                WHERE user_id IN ({params}) ORDER BY created_at,id""",
            *ids,
        ):
            code = accounts.get(row["platform"])
            if code:
                fields = profiles_by_id[row["user_id"]]
                value = db.open(row["value_cipher"])
                fields[code] = fields[code] + "；" + value if fields.get(code) else value


def _directory_choices(code, raw):
    # A pending lifecycle stage is meaningful, even though the same text in a
    # demographic field means the information hasn't been collected yet.
    if not raw:
        return set()
    parts = [raw] if code == "BT" else re.split("[；;]", raw)
    choices = set()
    for part in parts:
        label = part.strip()
        if label.casefold() in DIRECTORY_MISSING and not (code == "BT" and label == "待确认"):
            continue
        if not CONTACT.search(label):
            choices.add(label)
    return choices


def people(db, who, query, *, cache=None):
    tags = dictionary(db)
    scope = directory_scope(db, who, tags) if cache is not None else ""
    requested = query.get("columns", list(DIRECTORY_DETAILS))
    if not isinstance(requested, list) or any(not isinstance(k, str) for k in requested):
        raise Problem("展示列格式无效")
    allowed = {k for k in tags if who.sees_field(k, tags[k])}
    columns = {*requested, "B"} & allowed
    q = text(query.get("q"), 100).casefold()
    key, value = text(query.get("code"), 40), text(query.get("value"), 100).casefold()
    offset = integer(query.get("offset", 0))
    size = integer(query.get("size", 30), 1)
    coverage = text(query.get("coverage"), 20)
    filters = query.get("filters", {})
    missing = query.get("missing", [])
    dimensions = [k for k in DIRECTORY_FILTERS if k in allowed]
    if size > 60 or (coverage and coverage not in DIRECTORY_COVERAGE):
        raise Problem("无效的分页或资料范围")
    if not isinstance(filters, dict) or any(k not in dimensions for k in filters):
        raise Problem("无效的用户筛选条件")
    if not isinstance(missing, list) or any(k not in dimensions or filters.get(k) for k in missing):
        raise Problem("无效的用户筛选条件")
    selected = {k: text(v, 2000) for k, v in filters.items() if v}
    ranked = defaultdict(list)
    total = 0
    summary = dict(all=0, **dict.fromkeys(DIRECTORY_COVERAGE, 0))
    facets = {k: Counter() for k in DIRECTORY_FILTERS}
    filtered = {k: Counter() for k in dimensions}
    recorded = Counter()
    coverage_counts = Counter()
    matched = set()
    if q and allowed.intersection(PLATFORMS):
        keys, _ = identities(db, {c: q for c in PLATFORMS if c in allowed})
        lookup = index(db)
        matched = {lookup[k] for k in keys if k in lookup}
    # Full-text search needs fields outside the list projection. Never cache search terms.
    if q or (value and key not in DIRECTORY_COLUMNS):
        cache = None
    for uid, fields, portrait_id in _directory_profiles(db, who, tags, cache, scope):
        summary["all"] += 1
        # A multi-select counts once per user per option. The dropdowns stay
        # global so that users can replace a filter without clearing it first.
        choices = {k: _directory_choices(k, fields.get(k)) for k in dimensions}
        for k, options in choices.items():
            if options:
                facets[k].update(options)
        present = {name for name, codes in DIRECTORY_COVERAGE.items() if any(choices.get(k) for k in codes)}
        for name in present:
            summary[name] += 1
        if coverage and coverage not in present:
            continue
        if any(choices[k] for k in missing) or any(v not in choices[k] for k, v in selected.items()):
            continue
        if value and value not in fields.get(key, "").casefold():
            continue
        if q and uid not in matched and q not in uid and not any(q in v.casefold() for v in fields.values()):
            continue
        # The dashboard uses all matches, independent of page and displayed columns.
        coverage_counts.update(present)
        for k, options in choices.items():
            if options:
                recorded[k] += 1
                filtered[k].update(options)
        # Rank only visible data. Keep at most one page prefix per rank, preserving SQL order.
        complete = sum(fields.get(k, "").strip().casefold() not in DIRECTORY_MISSING for k in DIRECTORY_DETAILS)
        group = ranked[bool(portrait_id), complete]
        if len(group) < offset + size:
            row = {"id": uid, "fields": {k: fields[k] for k in columns if k in fields and k in DIRECTORY_COLUMNS}}
            if portrait_id:
                row.update(has_portrait=True, portrait_id=portrait_id)
            group.append(row)
        total += 1
    ordered = chain.from_iterable(ranked[key] for key in sorted(ranked, reverse=True))
    rows = list(islice(ordered, offset, offset + size))
    _page_columns(db, who, tags, rows, columns)

    def ordered_values(counts, limit=None):
        return sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:limit]

    return {
        "directory_scope": scope,
        "rows": rows,
        "total": total,
        "summary": summary,
        "facets": {k: ordered_values(c) for k, c in facets.items()},
        "dashboard": {
            "summary": {"all": total, **{name: coverage_counts[name] for name in DIRECTORY_COVERAGE}},
            "dimensions": {
                k: {
                    "recorded": recorded[k],
                    "multiple": sum(counts.values()) > recorded[k],
                    "distinct": len(counts),
                    "values": ordered_values(counts, None if k == "BT" else 6),
                }
                for k, counts in filtered.items()
            },
        },
    }


def detail(db, who, uid):
    tags = dictionary(db)
    profile, revision = user(db, uid)
    fields = visible(profile, who, tags)
    response = {"id": uid, "fields": fields}
    if who.can_view_portraits:
        response["images"] = research_images.profile_images(db, who, uid)
        response["portrait_id"] = research_images.current_avatar(db, uid, response["images"])
    platforms = {v for k, v in PLATFORMS.items() if k in tags and who.sees_field(k, tags[k])}
    if platforms:
        accounts = db.all(
            "SELECT platform,value_cipher FROM dbo.research_user_accounts WHERE user_id=%s", uid
        )
        response["accounts"] = [{"platform": a["platform"], "value": db.open(a["value_cipher"])}
                                for a in accounts if a["platform"] in platforms]
    if not fields and not who.can_read_private_columns and not response.get("accounts"):
        raise Problem("用户不存在", 404)
    if who.can_read_private or who.operator:
        response["revision"] = revision
    if who.can_read_private:
        response["history"] = {k: [item for item in v if not item["d"] or who.sees(item["d"])]
                               for k, v in profile.items() if k in tags and who.sees_field(k, tags[k])}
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


def user_template(db):
    """Blank import workbook. Only schema labels and instructions are exported."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    tags = dictionary(db)
    book = Workbook()
    sheet = book.active
    sheet.title = "用户信息"
    columns = "A B C D E F H I J M N O G BQ BT U V W Y T".split()
    sheet.append([tags[k]["label"] for k in columns])
    for i, code in enumerate(columns, 1):
        col = sheet.column_dimensions[get_column_letter(i)]
        col.width = 30 if code in {"F", "T", "W"} else 21
        col.number_format = "@"
    sheet.freeze_panes = "C2"
    guide = book.create_sheet("填写说明")
    guide.append(["字段名", "分区", "可见范围", "填写说明"])
    guide.append(["每行一位用户", "仅导入首表", "最多 10,000 行", "用户记录ID、Instagram、TikTok、WhatsApp、邮箱至少填一项。"])
    guide.append(["账号与编号", "按文本填写", "留空不填", "请保留前导零及国际区号。可删减首表列，或按下方字段名添加列。"])
    for tag in tags.values():
        guide.append([tag["label"], tag["section_name"], "保密" if tag["is_private"] else "常规", tag["description"]])
        for cell in guide[guide.max_row]:
            cell.data_type = "s"
    for key, width in zip("ABCD", (36, 24, 18, 84)):
        guide.column_dimensions[key].width = width
    guide.freeze_panes = "B4"
    for page in book:
        page.row_dimensions[1].height = 30
        for cell in page[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="2457AB")
            cell.alignment = Alignment(vertical="center", horizontal="center")
    stream = BytesIO()
    book.save(stream)
    stream.seek(0)
    return stream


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
            # The original merged workbook has section headings above its field names.
            # A regular one-line header need not contain a historical record ID.
            second = next(rows, None)
            if any(re.fullmatch(r"用户记录ID(?:[（(][\d,]+\s*条[）)])?", str(v or "").strip()) for v in second or ()):
                headers = [str(x or "").strip() for x in second]
                start_line = 3
            elif second is not None:
                rows = chain((second,), rows)
        if legacy:
            headers = [re.sub(r"[（(][\d,]+\s*条[）)]$", "", x).strip() for x in headers]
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
    except (BadZipFile, StopIteration, UnicodeError, ValueError, KeyError, IndexError, ParseError, csv.Error) as exc:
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
        if code in PLATFORMS and code not in bad:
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


USER_HEADERS = {
    "A": ("用户ID", "原始记录ID"),
    "B": ("姓名", "用户昵称", "用户名", "客户姓名"),
    "C": ("Ins账号", "IG账号", "Ins", "Instagram链接", "Instagram主页"),
    "D": ("TK账号", "TK", "TikTok链接", "TikTok主页"),
    "E": ("WhatsApp手机号", "WA账号"),
    "F": ("客户邮箱", "用户邮箱", "E-mail"),
    "G": ("职业/身份", "职业"),
    "H": ("地区", "国家或地区"),
    "I": ("省份",),
    "L": ("地址",),
    "M": ("年龄",),
    "N": ("种族",),
    "P": ("头发颜色",),
    "Q": ("眉毛颜色",),
    "R": ("眼睛颜色",),
    "W": ("睫毛长度偏好",),
    "Y": ("睫毛颜色喜好",),
    "AC": ("偏好的假睫毛梗类型",),
    "AE": ("佩戴场景",),
    "AI": ("对毛假睫毛佩戴年限",),
    "AK": ("一副假睫毛重复使用次数",),
    "AW": ("选择胶水最看重什么",),
    "BG": ("每个月化妆消费投入",),
    "BQ": ("品牌",),
    "BT": ("用户阶段",),
    "CA": ("是否愿意参与付费深度访谈",),
}


def import_users(db, who, file, data):
    who.require_user_import()
    file_hash, headers, rows = read_rows(file, legacy=True)
    tags = dictionary(db)
    names = mapping(tags)
    for code, labels in USER_HEADERS.items():
        if code in tags:
            for label in labels:
                names.setdefault(norm(label), code)
    columns, ignored = {}, []
    for header in headers:
        code = names.get(norm(header.removeprefix("【保密】")))
        if not code or (header.startswith("【保密】") and not tags[code]["is_private"]):
            ignored.append(header)
        else:
            columns[header] = code
    if not set(columns.values()).intersection(PLATFORMS):
        raise Problem("请在表头中至少包含用户记录ID、Instagram账号、TikTok账号、WhatsApp账号或邮箱中的一列")

    # Bind confirmation to the uploader, file and field mapping. Recheck identities under the write lock.
    digest = db.token(pack(["import-users", who.uid, file_hash, columns]))
    write = bool(data.get("confirm"))
    if write:
        if data["confirm"] != digest:
            raise Problem("文件或字段映射已变化，请重新预览", 409)
        if ignored and data.get("ignore_unmapped") != "1":
            raise Problem("请确认跳过未识别的列后再导入")
        db.lock("profiles")
    lookup = index(db)
    frequencies = Counter()
    prepared = []
    for line, answers in rows:
        fields, ambiguous = {}, set()
        for label, value in answers.items():
            code = columns.get(label)
            if not code:
                continue
            if code in fields and fields[code] != value:
                ambiguous.add(code)
                if code in PLATFORMS:
                    frequencies.update(identities(db, {code: value})[0].keys())
            else:
                fields[code] = value
        keys, bad = identities(db, fields)
        frequencies.update(keys.keys())
        prepared.append((line, fields, keys, bad, ambiguous))

    counts, issues, reasons, batch = Counter(), [], {}, []
    for line, fields, keys, bad, ambiguous in prepared:
        hits = {lookup[k] for k in keys if k in lookup}
        if ambiguous:
            reason = "多列内容不一致（" + "、".join(tags[k]["label"] for k in sorted(ambiguous)) + "）"
        elif bad:
            reason = "格式有误（" + "、".join(tags[k]["label"] for k in sorted(bad)) + "）"
        elif not keys:
            reason = "缺少用户记录ID或有效联系方式"
        elif len(hits) > 1:
            reason = "同一行的编号或账号对应多份档案"
        elif hits and all(k in lookup for k in keys):
            counts["skipped"] += 1
            continue
        elif hits:
            reason = "部分账号已登记，请核对已有档案"
        elif any(frequencies[k] > 1 for k in keys):
            reason = "文件内存在重复编号或同平台账号"
        else:
            counts["created"] += 1
            if write:
                profile = {}
                for code, value in fields.items():
                    if code not in PLATFORMS:
                        put(profile, code, value, who)
                batch.append((ident(), db.seal(profile), who.uid, keys))
                if len(batch) >= 80:
                    flush_legacy(db, batch)
            continue
        counts["conflict"] += 1
        issues.append(line)
        reasons.setdefault(reason, []).append(line)
    flush_legacy(db, batch)
    return {
        "digest": digest, "saved": write, "total": len(rows), "counts": dict(counts),
        "issues": issues, "reasons": reasons, "ignored": ignored, "mapped": len(columns),
    }


def ingest(db, who, file, data, legacy=False):
    if legacy:
        return import_users(db, who, file, data)
    who.require_operator()
    digest, headers, rows = read_rows(file)
    write = data.get("confirm") == digest
    return ingest_rows(db, who, data.get("id"), digest, headers, rows, write)


def ingest_rows(db, who, pid, digest, headers, rows, write):
    from .research_recruit import bind_headers

    who.require_operator()
    if write:
        db.lock("profiles")
    p = project(db, who, pid, write)
    if p["status"] != "active":
        raise Problem("请在进行中的项目导入结果")
    tags = dictionary(db)
    mapping_by_name = bind_headers(tags, headers)
    columns = [mapping_by_name.get(norm(h)) for h in headers]
    if len(set(filter(None, columns))) != len(list(filter(None, columns))):
        raise Problem("多列指向同一字段，请先核对表头")
    lookup = index(db)
    existing = {
        r["source_key"]
        for r in db.all("SELECT source_key FROM dbo.research_responses WHERE project_id=%s", p["id"])
    }
    counts, issues = Counter(), []
    for line, answers in rows:
        external = next(
            (v for h, v in answers.items() if norm(h) in ("答卷编号", "提交编号", "recordid")), None
        )
        source = db.token(external or f"{digest}:{line}")
        if source in existing:
            counts["skipped"] += 1
            continue
        fields = {mapping_by_name[norm(k)]: v for k, v in answers.items() if norm(k) in mapping_by_name}
        # A legacy ID can link to an existing account, never create one from a survey.
        if "A" in fields and db.token("legacy:" + account("A", fields["A"])) not in lookup:
            fields.pop("A")
        keys, bad = identities(db, fields)
        hits = {lookup[k] for k in keys if k in lookup and keys[k][0] != "email"}
        if len(hits) > 1 or bad or any(lookup[k] not in hits for k in keys if k in lookup):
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
                review = apply_answers(profile, answers, tags, who, p, mapping_by_name, bad)
                store_user(db, who, uid, profile, rev, new_keys, p["id"])
        existing.add(source)
        if write:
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
    if write and counts["skipped"] != len(rows):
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
    who.require_private_read()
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
    who.require_private_read()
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
            from .research_recruit import bind_headers
            src = bind_headers(tags, [question]).get(norm(question))
            if not tags[code]["is_private"] and (CONTACT.search(value) or (src and tags[src]["is_private"])):
                raise Problem("受限资料不可写入公开字段")
            if tags[code]["options"] and value not in tags[code]["options"]:
                raise Problem("请先核对标签选项")
            profile, rev = user(db, uid)
            put(profile, code, value, who, p)
            store_user(db, who, uid, profile, rev)
            review["mapped"][question] = code
            review.setdefault("values", {})[question] = value
        else:
            review.setdefault("ignored", []).append(question)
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
    from .research_decision import feedback_topics
    from .research_recruit import _canonical, labels as known_labels

    labels = known_labels(tags)
    stats = {}
    # Free text and unreviewed questions stay in the private review queue.
    for row in db.all("SELECT answers_cipher,review_cipher FROM dbo.research_responses WHERE project_id=%s", pid):
        review = db.open(row["review_cipher"])
        seen = set()
        for q, v in db.open(row["answers_cipher"]).items():
            if q in review.get("ignored", []) or q in review.get("pending", []):
                continue
            code = review.get("mapped", {}).get(q) or labels.get(norm(q)) or labels.get(_canonical(q))
            v = review.get("values", {}).get(q, v)
            if code in tags and code not in seen and not tags[code]["is_private"] and tags[code]["value_kind"] == "原文与标签":
                v = "、".join(feedback_topics(v))
                if v:
                    stats.setdefault(code, Counter())[v] += 1
                    seen.add(code)
                continue
            if (
                code in tags and code not in seen
                and not tags[code]["is_private"]
                and tags[code]["value_kind"] not in {"标识", "受限关联", "原文与标签"}
                and not CONTACT.search(v)
                and public(v) == v
                and len(v) <= 60
            ):
                stats.setdefault(code, Counter())[v] += 1
                seen.add(code)
    return {
        tags[k]["label"] + ("（提及主题组合）" if tags[k]["value_kind"] == "原文与标签" else ""): {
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

    who.require_private_read()
    if record:
        who.require_operator()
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
    from . import research_recruit as recruit

    names = recruit.labels(tags)
    questions, warning = recruit.outline(db, p, tags, names)
    recent, same, answered, interests = recruit.previous(db, who, p, tags, names, since)
    target = norm(p["audience"] or p["title"] + " " + p["details"].split("【补充提纲】")[0])
    groups = recruit.target_groups(target)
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
        if not recruit.fits_groups(groups, fields, tags):
            excluded["目标人群特征不符或未记录"] += 1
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
        ask, skip = recruit.plan(questions, answered.get(uid, set()), fields)
        if not ask and not warning:
            excluded["本轮问题均已有答案"] += 1
            continue
        if record:
            profile.setdefault("_invites", []).append({"at": now(), "p": p["id"], "by": who.uid})
            store_user(db, who, uid, profile, row["revision"])
            return {"ok": True}
        matched, preferred = recruit.match(fields, tags, wanted, target, code, value)
        past = len(wanted & interests.get(uid, set()))
        score = 10 * len(preferred) + 2 * len(matched) + min(past, 5) + len(ask) / len(questions)
        pool.append({"id": uid, "matched": matched, "score": round(score, 2), "preferred": preferred,
                     "related_history": bool(past), "ask": ask, "skip": skip})
    if record:
        raise Problem("候选资格发生变化，请重新筛选", 409)
    pool.sort(key=lambda x: -x["score"])
    return {"rows": pool[:50], "total": len(pool), "excluded": dict(excluded),
            "questions": len(questions), "warning": warning,
            "recommended": sum(bool(row["matched"] or row["related_history"]) for row in pool)}
