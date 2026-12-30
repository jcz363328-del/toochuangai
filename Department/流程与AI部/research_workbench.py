"""Business tables for 用户调研工作台. One transaction per write, no schema changes on requests."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import cached_property
from urllib.parse import parse_qs, urlsplit

import pytds
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, has_request_context, session

from department_permissions import is_local_superadmin, permission_manager
from secret_settings import env, sql_server_config

from .research_departments import AI, IDS, TEAM, canonical, resolve
from . import research_controls as controls
from .research_feishu import feishu_location
from .research_knowledge import redact

PRIVATE_COLUMNS_PERMISSION = "user_research_private_columns"

CONTACT = re.compile(
    r"@|(?:\d[\s()+.-]*){8}|https?://|(?:微信|手机|邮箱|地址|instagram|tiktok|whatsapp)\s*[:：]", re.I
)


class Problem(Exception):
    def __init__(self, message, status=400, **data):
        super().__init__(message)
        self.status, self.data = status, data


@dataclass
class Actor:
    uid: str
    departments: dict
    admin: bool = False
    preview: bool = False
    rules: dict = field(default_factory=controls.empty, repr=False)
    primary_department: str = ""

    @cached_property
    def scope(self):
        return controls.scope(self.departments, self.rules, self.admin)

    @cached_property
    def reader(self):
        if (self.admin or self.preview or not self.can_view or
                (has_request_context() and session.get("local_dev_identity_override"))):
            return {}
        return self.rules["readers"].get(self.uid, {})

    def sees_field(self, code, tag):
        if not tag["is_private"]:
            return True
        if self.reader.get("mode") == "selected":
            return code in self.reader["codes"]
        return self.can_read_private_columns

    @property
    def local_full_access(self):
        # admin is verified on every request, independently of role previews.
        return (self.admin and self.uid == "dev_admin_user_001" and not self.preview
                and env("TC_CONTAINER_MODE") == "0" and env("RESEARCH_LOCAL_FULL_ACCESS") == "1")

    @property
    def workbench_admin(self):
        return not self.preview and (AI in self.departments or self.local_full_access)

    @property
    def can_manage_library(self):
        # Managing research materials does not grant operator or private profile access.
        return not self.preview and (self.admin or AI in self.departments or TEAM in self.departments)

    @property
    def can_manage_studies(self):
        # Study lifecycle is separate from access to raw contact details and portraits.
        return not self.preview and (self.workbench_admin or TEAM in self.departments)

    @property
    def operator(self):
        if self.preview:
            return False
        if self.workbench_admin:
            return True
        configured = set(filter(None, re.split(r"[,;；\s]+", env("RESEARCH_OPERATOR_IDS"))))
        return TEAM in self.departments and (not configured or self.uid in configured)

    @property
    def can_read_private(self):
        # Department-wide research visibility (full) never implies access to personal data.
        # actor() sets admin only for the loopback administrator outside impersonation.
        if not self.can_view or self.reader.get("mode") in ("none", "selected"):
            return False
        return self.operator or (
            self.admin and env("TC_CONTAINER_MODE") == "0" and env("RESEARCH_LOCAL_FULL_READ") == "1"
        )

    @cached_property
    def _personal_column_grant(self):
        # Only direct grants on the signed-in Feishu account count here.
        # Never inherit a wildcard, department, name or simulated identity.
        if (self.preview or not self.can_view or not self.uid.startswith(("ou_", "ou-"))
                or not has_request_context() or session.get("feishu_user_id") != self.uid
                or session.get("local_dev_identity_override")):
            return False
        try:
            if not permission_manager.is_permission_enabled(PRIVATE_COLUMNS_PERMISSION):
                return False
            overrides = permission_manager.get_user_permission_overrides(self.uid)
            return overrides.get(PRIVATE_COLUMNS_PERMISSION, {}).get("is_allowed") is True
        except Exception:
            current_app.logger.warning("用研保密列个人权限读取失败，本次不授予额外权限")
            return False

    @property
    def can_read_private_columns(self):
        if self.reader:
            return self.reader["mode"] == "all" or bool(self.reader["codes"])
        return self.can_read_private or self._personal_column_grant

    def require_private_read(self):
        if not self.can_read_private:
            raise Problem("当前账号无权查看保密资料", 403)

    @property
    def can_view_portraits(self):
        return self.can_read_private or (
            self.admin and env("TC_CONTAINER_MODE") == "0" and env("RESEARCH_LOCAL_PORTRAIT_PREVIEW") == "1"
        )

    @property
    def can_import_users(self):
        return self.operator or (
            self.admin and env("TC_CONTAINER_MODE") == "0" and env("RESEARCH_LOCAL_USER_IMPORT") == "1"
        )

    @property
    def can_add_tags(self):
        return self.operator or (
            self.admin and self.can_read_private and env("RESEARCH_LOCAL_USER_TAGS") == "1"
        )

    def require_user_import(self):
        if not self.can_import_users:
            raise Problem("当前账号没有上传用户信息的权限", 403)

    @property
    def full(self):
        return self.scope[0] == "FULL"

    @property
    def can_view(self):
        return self.scope[0] != "NONE"

    @property
    def can_import_sources(self):
        return self.can_view and not self.preview

    @property
    def submission_targets(self):
        if self.local_full_access:
            # Attribute the project to the chosen business root, retaining the actual creator.
            return {name: key for name, key in IDS.items() if controls.department(name, self.rules)["can_submit"]}
        if self.preview or self.uid.startswith("dev_"):
            return {}
        return {name: key for name, key in self.departments.items()
                if name in IDS and controls.department(name, self.rules)["can_submit"] and key.startswith("od-")}

    @property
    def submit_departments(self):
        return sorted(self.submission_targets)

    def sees(self, department):
        return department in self.scope[1]

    def require_operator(self):
        if not self.operator:
            raise Problem("仅用研管理员或授权用户部经办人可操作", 403)


def research_identity(uid=None, *, rules=None):
    current = uid is None
    uid = str(session["feishu_user_id"] if current else uid)
    debug = (permission_manager._get_debug_user_from_session().get("open_id")
             or permission_manager._get_debug_departments_from_session())
    local = (current and uid == "dev_admin_user_001" and is_local_superadmin()
             and not debug and not session.get("local_dev_identity_override"))
    preview = (current and bool(debug)) or (uid.startswith("dev_") and not local)
    resolver = current_app.extensions.get("research_access_identity")
    if resolver:
        identity = resolver(uid)
        names = identity.get("department_names", [])
        departments = {canonical(n): IDS[canonical(n)] for n in names if canonical(n) in IDS}
        primary = next(iter(departments), "")
    else:
        ctx = permission_manager._permission_context(uid)
        membership = resolve(ctx["user_departments"])
        departments, primary = membership.workbench, membership.primary_department
        identity = {"user_id": uid, "name": session.get("feishu_user_name", uid) if current else uid}
    return Actor(uid, departments, local, preview, controls.current() if rules is None else rules, primary_department=primary), {
        **identity, "workbench_departments": departments}


def actor():
    return research_identity()[0]


def ident():
    return uuid.uuid4().hex


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def text(value, size, required=False):
    value = str(value if value is not None else "").strip()
    if (required and not value) or len(value.encode("utf-16-le")) > 2 * size:
        raise Problem(f"字段不能为空或长度超过 {size} 字" if required else f"字段长度不能超过 {size} 字")
    return value


def integer(value, minimum=0):
    if not re.fullmatch(r"\d{1,9}", str(value)) or int(value) < minimum:
        raise Problem(f"请输入不小于 {minimum} 的整数")
    return int(value)


def public(value):
    return redact(CONTACT.sub("[已隐藏]", str(value)))


class DB:
    def __init__(self, cursor, key):
        self.cursor, self.key = cursor, key.encode() if isinstance(key, str) else key
        self._cipher = None

    def run(self, sql, *args):
        self.cursor.execute(sql, args or None)
        return self.cursor.rowcount

    def all(self, sql, *args):
        self.run(sql, *args)
        return self.cursor.fetchall()

    def one(self, sql, *args):
        self.run(sql, *args)
        return self.cursor.fetchone()

    def lock(self, resource):
        self.run(
            """DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=%s,
                    @LockMode='Exclusive',@LockTimeout=8000; SELECT @r AS result""",
            "research:" + resource,
        )
        while not self.cursor.description and self.cursor.nextset():
            pass
        row = self.cursor.fetchone()
        if row["result"] < 0:
            raise Problem("其他人正在更新，请稍后重试", 409)

    def cipher(self):
        if self._cipher is not None:
            return self._cipher
        if not self.key:
            raise Problem("服务器未配置用研数据密钥，请联系管理员恢复原密钥。", 503, code="RESEARCH_KEY_MISSING")
        try:
            # Compose raw env files preserve quotes. HMAC uses the exact key bytes.
            if self.key[:1] in (b"'", b'"') or self.key[-1:] in (b"'", b'"'):
                raise ValueError
            self._cipher = Fernet(self.key)
        except ValueError:
            raise Problem("用研数据密钥格式异常，请管理员检查配置中的引号或缺失字符。", 503,
                          code="RESEARCH_KEY_INVALID") from None
        return self._cipher

    def token(self, value):
        self.cipher()
        return hmac.new(self.key, value.encode(), hashlib.sha256).hexdigest()

    def seal(self, value):
        data = value if isinstance(value, bytes) else pack(value).encode()
        return pytds.Binary(self.cipher().encrypt(data))

    def open(self, value, raw=False):
        try:
            data = self.cipher().decrypt(bytes(value))
        except InvalidToken:
            raise Problem("用研数据解密失败，请管理员核对导入时的原密钥及数据完整性。", 503,
                          code="RESEARCH_DECRYPT_FAILED") from None
        return data if raw else json.loads(data)


@contextmanager
def transaction():
    factory = current_app.extensions.get("research_workbench_db")
    if factory:
        with factory() as db:
            yield db
        return
    config = sql_server_config()
    config["dsn"] = config.pop("server")
    with pytds.connect(**config, as_dict=True, timeout=45, login_timeout=5) as cn:
        try:
            yield DB(cn.cursor(), env("RESEARCH_DATA_KEY"))
            cn.commit()
        except Exception:
            cn.rollback()
            raise


# A paused project returns to the queue with its original assignee. This keeps
# existing SQL constraints valid and excludes it from all active-only queries.
PROJECT_COLUMNS = """id,title,details,kind,department,budget,currency,target_count,audience,due_date,
                 CASE WHEN status='queued' AND owner_id IS NOT NULL THEN 'paused' ELSE status END AS status,
                 received_count,valid_count,conclusion,created_at,completed_at,updated_at,notice_status"""


def project(db, who, pid, lock=False):
    if not re.fullmatch(r"[a-f0-9]{32}", str(pid)):
        raise Problem("项目不存在", 404)
    hint = " WITH (UPDLOCK)" if lock else ""
    p = db.one(
        f"SELECT {PROJECT_COLUMNS},owner_id,file_name,source_url FROM dbo.research_projects{hint} WHERE id=%s", pid
    )
    if not p or not who.sees(p["department"]):
        raise Problem("项目不存在或当前无权访问", 404)
    return p


def submit(db, who, form, attachment):
    department = text(form.get("department"), 80, True)
    department_id = who.submission_targets.get(department)
    if not department_id:
        raise Problem("请选择当前账号有权提报的飞书部门", 403)
    req = text(form.get("request_id"), 80, True)
    key = hashlib.sha256(pack([who.uid, req]).encode()).hexdigest()
    db.lock("submit:" + key)
    old = db.one("SELECT id FROM dbo.research_projects WHERE request_key=%s", key)
    if old:
        return {"id": old["id"], "duplicate": True}
    from .research_insights import intake
    decision = intake(db, who, form) if who.can_view else None
    if decision and decision["status"] == "sufficient" and form.get("new_research") not in (True, "1"):
        return {"resolved": True, "decision": decision}
    kind = form.get("kind")
    if kind not in ("问卷", "深访") or (kind == "问卷" and not attachment):
        raise Problem("请选择问卷或深访，问卷必须上传题目文件")
    try:
        budget = Decimal(str(form.get("budget")))
        if not budget.is_finite() or not 0 <= budget < 10**13 or budget != budget.quantize(Decimal(".01")):
            raise ValueError
        due = date.fromisoformat(form["due_date"]) if form.get("due_date") else None
    except (InvalidOperation, TypeError, ValueError):
        raise Problem("请检查预算金额和交付日期") from None
    currency = form.get("currency", "CNY")
    if currency not in ("CNY", "USD", "EUR", "GBP"):
        raise Problem("不支持该币种")
    filename, blob = None, None
    if attachment:
        filename = text(attachment.filename, 255, True)
        data = attachment.read(12 * 1024 * 1024 + 1)
        if (
            not re.fullmatch(r"[^\\/\x00-\x1f]+\.(xlsx|docx|pdf|txt|csv|md)", filename, re.I)
            or not 0 < len(data) <= 12 * 1024 * 1024
        ):
            raise Problem("题目文件须为非空 XLSX、DOCX、PDF、TXT、CSV 或 MD，最大 12 MB")
        blob = db.seal(data)
    details = public(text(form.get("details"), 4000, True))
    followups = public(text(form.get("followups"), 1500))
    if followups:
        details = text(details + "\n【补充提纲】\n" + followups, 4000, True)
    pid = ident()
    db.run(
        """INSERT dbo.research_projects(id,request_key,title,details,kind,department,department_id,
            created_by,budget,currency,target_count,audience,due_date,file_name,file_cipher)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        pid,
        key,
        public(text(form.get("title"), 160, True)),
        details,
        kind,
        department,
        department_id,
        who.uid,
        budget,
        currency,
        integer(form.get("target_count"), 1),
        public(text(form.get("audience"), 500)),
        due,
        filename,
        blob,
    )
    return {"id": pid, "duplicate": False, "decision": decision}


def set_progress(db, p, uid, event, received, valid, note="", conclusion=None, source=None):
    if valid > received:
        raise Problem("有效数量不能大于回收数量")
    status = {"finish": "done", "pause": "queued"}.get(event, "active")
    if event in ("pause", "resume", "reopen"):
        note = {"pause": "暂停调研", "resume": "恢复调研", "reopen": "重新开启调研"}[event]
        event = "manual"
    db.run(
        """UPDATE dbo.research_projects SET status=%s,owner_id=COALESCE(owner_id,%s),received_count=%s,
           valid_count=%s,updated_at=SYSUTCDATETIME(),source_url=%s,conclusion=%s,
           completed_at=CASE WHEN %s='done' THEN SYSUTCDATETIME() END WHERE id=%s""",
        status,
        uid,
        received,
        valid,
        source if source is not None else p["source_url"],
        conclusion,
        status,
        p["id"],
    )
    db.run(
        """INSERT dbo.research_progress(project_id,event_type,received_count,valid_count,note,actor)
              VALUES (%s,%s,%s,%s,%s,%s)""",
        p["id"],
        event,
        received,
        valid,
        note,
        uid,
    )


def table_id(url):
    try:
        kind = feishu_location(url)[0]
    except ValueError as exc:
        raise Problem("飞书地址无效，请复制结果表的完整链接") from exc
    if kind not in ("base", "wiki"):
        raise Problem("请提供飞书多维表格地址")
    table = parse_qs(urlsplit(url).query).get("table", [""])[0]
    if not re.fullmatch(r"tbl[a-zA-Z0-9]+", table):
        raise Problem("请提供包含 table 参数的飞书结果表地址")
    return table


def advance(db, who, form):
    event = form.get("event")
    if event not in ("finish", "pause", "reopen", "resume") or not who.can_manage_studies:
        who.require_operator()
    p = project(db, who, form.get("id"), True)
    if event not in {"queued": ["start"], "active": ["manual", "finish", "pause"],
                     "paused": ["resume"], "done": ["reopen"]}[p["status"]]:
        raise Problem("当前项目状态已变化，请刷新", 409)
    if event in ("reopen", "resume", "pause"):
        set_progress(db, p, who.uid, event, p["received_count"], p["valid_count"])
        return {"id": p["id"]}
    received = integer(form.get("received_count", p["received_count"]))
    valid = integer(form.get("valid_count", p["valid_count"]))
    url = text(form.get("source_url", p["source_url"]), 1000)
    if url:
        table_id(url)
    conclusion = None
    result = {"id": p["id"]}
    if event == "finish":
        from .research_reports import report

        manual = public(text(form.get("conclusion"), 8000))
        memo = report(db, who, p, received, valid, manual)
        if received < memo["imported"]:
            raise Problem("回收数不能少于已导入的记录数，请核对后再归档。")
        if not manual and not memo["imported"]:
            raise Problem("尚无导入结果，请先导入答卷或填写业务结论。")
        conclusion = memo["report"]
        result["delivery"] = {"department": p["department"], "linked": memo["linked"], "pending": memo["pending"]}
    set_progress(
        db, p, who.uid, event, received, valid, public(text(form.get("note"), 500)), conclusion, url or ""
    )
    return result


def warnings(p, history, now):
    if p["status"] == "done":
        return []
    result = []
    if p["due_date"] and p["due_date"] < (now + timedelta(hours=8)).date():
        result.append("已超期")
    if p["status"] != "active":
        return result
    if history and history[0]["event_type"] == "sync_error":
        return result + ["同步异常"]
    if p["kind"] == "问卷" and p["valid_count"] < p["target_count"] and history:
        if now - history[0]["recorded_at"] > timedelta(hours=25):
            return result + ["进度待更新"]

        def previous(days):
            return next(
                (
                    x["received_count"]
                    for x in history
                    if x["recorded_at"] <= now - timedelta(days=days) and x["event_type"] != "sync_error"
                ),
                None,
            )

        yesterday, baseline = previous(1), previous(4)
        if yesterday is not None:
            delta = p["received_count"] - yesterday
            if delta == 0:
                result.append("24 小时无新增")
            elif (
                baseline is not None and yesterday - baseline >= 15 and 0 < delta < (yesterday - baseline) / 6
            ):
                result.append("收集速度下降")
    return result


def iso(row):
    return {
        k: v.isoformat() + "Z"
        if isinstance(v, datetime)
        else v.isoformat()
        if isinstance(v, date)
        else str(v)
        if isinstance(v, Decimal)
        else v
        for k, v in row.items()
    }


def ledger(db, who):
    allowed = sorted(x for x in IDS if who.sees(x))
    if not allowed:
        return []
    where = "department IN (" + ",".join(["%s"] * len(allowed)) + ")"
    rows = db.all(
        f"SELECT {PROJECT_COLUMNS} FROM dbo.research_projects WHERE {where} ORDER BY created_at DESC",
        *allowed,
    )
    history = {}
    for row in db.all(
        f"""SELECT h.project_id,h.event_type,h.recorded_at,h.received_count FROM dbo.research_progress h
            JOIN dbo.research_projects p ON p.id=h.project_id WHERE p.status='active' AND {where}
            AND h.recorded_at>=DATEADD(day,-5,SYSUTCDATETIME()) ORDER BY h.id DESC""",
        *allowed,
    ):
        history.setdefault(row["project_id"], []).append(row)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return [iso(dict(p, alerts=warnings(p, history.get(p["id"], []), now))) for p in rows]


def terms(value):
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", value.lower())
    return {word[i : i + 2] for word in words for i in range(len(word) - 1)} - {
        "调研",
        "问卷",
        "用户",
        "研究",
        "深访",
    }


def rank(rows, query, limit=3):
    wanted = terms(query)
    matches = []
    for p in rows:
        candidates = terms(" ".join(p.get(k) or "" for k in ("title", "details", "audience", "conclusion")))
        common = wanted & candidates
        if common:
            matches.append(dict(p, score=round(100 * len(common) / len(wanted)), overlaps=sorted(common)[:6]))
    return sorted(matches, key=lambda x: -x["score"])[:limit]
