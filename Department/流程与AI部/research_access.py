"""Server-side project-group policy for every research data access path."""
from __future__ import annotations

import hashlib
import json
from time import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .research_departments import IDS, ROOTS, RESTRICTED, canonical, can_read
from . import research_controls as controls
from .research_knowledge import now

GROUPS = {"COMMON", "TK", "LKK"}
RANK = {"COMMON": 0, "TK": 1, "LKK": 2}
LABELS = {"COMMON": "普通组", "TK": "TK", "LKK": "LKK"}
DEFAULT_DEPARTMENTS = {
    "董事会": "LKK", "用户体验与运营部": "LKK", "流程与AI部": "LKK",
    "新业务拓展部": "TK", "内容生产工厂": "TK", "TK运营部": "TK",
}
DEFAULT_PEOPLE = {"孙洁": "LKK", "侯梁": "LKK", "王奕宁": "LKK", "宋亚倩": "TK", "张莉": "TK"}


def directory_people(cursor, query, *, legacy=False):
    """Open IDs belong to one Feishu app. Only migration may consult the old app."""
    table = "dbo.feishu_id" if legacy else "dbo.feishu_id_tc"
    cursor.execute(f"""SELECT DISTINCT TOP 20 LTRIM(RTRIM(FeiShu_ID)),LTRIM(RTRIM(YONGHU))
        FROM {table} WHERE (LTRIM(RTRIM(YONGHU))=%s OR LTRIM(RTRIM(FeiShu_ID))=%s)
        AND LEFT(LTRIM(FeiShu_ID),3) IN (N'ou_',N'ou-') ORDER BY 2,1""", (query, query))
    return [{"user_id": row[0], "name": row[1]} for row in cursor.fetchall()]


def catalog_group(value):
    text = str(value or "").strip().upper().replace(" ", "")
    if not text:
        return "COMMON"
    if text in {"LKK", "LKK项目", "LKK项目组"}:
        return "LKK"
    if text in {"TK", "TK项目", "TK项目组"}:
        return "TK"
    # An unrecognised value must never silently publish a restricted document.
    return "UNCLASSIFIED"


def canonical_url(value):
    parsed = urlsplit(value or "")
    query = urlencode(sorted((key, value) for key, value in parse_qsl(parsed.query) if key == "table"))
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), query, ""))


class ResearchAccess:
    def __init__(self, knowledge):
        self.knowledge = knowledge
        with knowledge.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS research_access_settings (key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS research_access_rules (
                    id TEXT PRIMARY KEY,subject_type TEXT NOT NULL,subject_key TEXT NOT NULL,
                    name TEXT NOT NULL,access_group TEXT NOT NULL,updated_at TEXT NOT NULL,updated_by TEXT NOT NULL,
                    UNIQUE(subject_type,subject_key));
                CREATE TABLE IF NOT EXISTS research_source_groups (
                    source_id TEXT PRIMARY KEY,catalog_group TEXT NOT NULL DEFAULT 'UNCLASSIFIED',
                    override_group TEXT,updated_at TEXT NOT NULL,updated_by TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS research_access_audit (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,actor TEXT NOT NULL,action TEXT NOT NULL,
                    target TEXT NOT NULL,before_value TEXT,after_value TEXT,created_at TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM research_access_settings WHERE key='initialised'").fetchone():
                for name, group in DEFAULT_DEPARTMENTS.items():
                    rule_id = hashlib.sha256(('department:' + name).encode()).hexdigest()[:24]
                    db.execute("INSERT OR IGNORE INTO research_access_rules VALUES (?,?,?,?,?,?,?)",
                               (rule_id, "department", name, name, group, now(), "initial-policy"))
                db.execute("INSERT INTO research_access_settings VALUES ('initialised','1')")
                db.execute("INSERT INTO research_access_settings VALUES ('revision','1')")

    @staticmethod
    def _audit(db, actor, action, target, before, after):
        db.execute("INSERT INTO research_access_audit(actor,action,target,before_value,after_value,created_at) VALUES (?,?,?,?,?,?)",
                   (actor, action, target, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), now()))
        db.execute("UPDATE research_access_settings SET value=CAST(value AS INTEGER)+1 WHERE key='revision'")

    def revision(self):
        with self.knowledge.connect() as db:
            return int(db.execute("SELECT value FROM research_access_settings WHERE key='revision'").fetchone()[0])

    def rules(self):
        with self.knowledge.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM research_access_rules ORDER BY subject_type,name,id")]

    def set_rule(self, subject_type, subject_key, name, group, actor, *, rule_id=None):
        if not isinstance(subject_type, str) or subject_type not in {"user", "department"} or not isinstance(group, str) or group not in GROUPS:
            raise ValueError("请选择有效的人员、部门和项目组")
        if not isinstance(subject_key, str) or not 1 <= len(subject_key.strip()) <= 120:
            raise ValueError("请指定人员账号或部门名称")
        subject_key, name = subject_key.strip(), str(name or subject_key).strip()[:120]
        expected_id = hashlib.sha256((subject_type + ':' + subject_key).encode()).hexdigest()[:24]
        if rule_id and rule_id != expected_id:
            raise ValueError("规则对象不能修改，请删除后重新添加")
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM research_access_rules WHERE id=?", (expected_id,)).fetchone()
            if subject_type == "department" and not rule_id:
                target = ROOTS.get(subject_key, canonical(subject_key))
                for row in db.execute("SELECT subject_key FROM research_access_rules WHERE subject_type='department'"):
                    existing = row["subject_key"]
                    if ROOTS.get(existing, canonical(existing)) == target:
                        raise ValueError("该部门已配置权限，请编辑已有规则")
            db.execute("""INSERT INTO research_access_rules VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                       name=excluded.name,access_group=excluded.access_group,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
                       (expected_id, subject_type, subject_key, name, group, now(), actor))
            self._audit(db, actor, "set_rule", expected_id, dict(old) if old else None,
                        {"subject_type": subject_type, "subject_key": subject_key, "name": name, "access_group": group})
        return expected_id

    def delete_rule(self, rule_id, actor):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM research_access_rules WHERE id=?", (rule_id,)).fetchone()
            if not old:
                raise KeyError(rule_id)
            db.execute("DELETE FROM research_access_rules WHERE id=?", (rule_id,))
            self._audit(db, actor, "delete_rule", rule_id, dict(old), None)

    def legacy_principal(self, identity, department_matches=None):
        """For inspecting historical group assignments only, never used to serve a request."""
        rules = self.rules()
        user_id = str(identity.get("user_id") or "")
        personal = [rule for rule in rules if rule["subject_type"] == "user" and rule["subject_key"] == user_id]
        matches = personal
        if not matches:
            departments = identity.get("department_keys")
            if departments is None:
                departments = {canonical(name) for name in identity.get("department_names", [])}
            matches = [rule for rule in rules if rule["subject_type"] == "department" and
                       (canonical(rule["subject_key"]) in departments or
                        (department_matches and department_matches(rule["subject_key"])))]
        group = max((rule["access_group"] for rule in matches), key=RANK.get, default="COMMON")
        return {"user_id": user_id, "name": identity.get("name") or user_id, "group": group,
                "label": LABELS[group], "reason": "个人指定" if personal else "部门规则" if matches else "未单独指定，使用普通组",
                "matched_rules": [{"name": rule["name"], "group": rule["access_group"]} for rule in matches],
                "department_names": identity.get("department_names", []), "revision": self.revision()}

    def controls(self):
        with self.knowledge.connect() as db:
            return controls.read(db)

    def principal(self, identity, *, local=False, rules=None):
        departments = sorted({canonical(name) for name in identity.get("workbench_departments",
                             identity.get("department_names", [])) if canonical(name) in IDS})
        rules = self.controls() if rules is None else rules
        level, owners = controls.scope(departments, rules, local)
        labels = {"FULL": "全部调研", "SHARED": "部门可见调研", "CUSTOM": "自定义范围", "NONE": "无查看权限"}
        return {"user_id": identity["user_id"], "name": identity.get("name") or identity["user_id"],
                "group": level, "label": labels[level], "reason": "本地管理员" if local else "飞书部门",
                "owners": owners, "field_revision": rules["field_revision"],
                "department_names": departments, "revision": self.revision()}

    @staticmethod
    def write_owner(db, key, department, basis, actor, catalog_key=None):
        if not isinstance(department, str) or (department and department not in IDS):
            raise ValueError("请选择有效的用研提报部门")
        old = db.execute("SELECT * FROM research_source_owners WHERE source_id=?", (key,)).fetchone()
        if catalog_key is None:
            catalog_key = old["catalog_key"] if old else ""
        values = (IDS.get(department, ""), basis, catalog_key)
        if old and (old["department_id"], old["basis"], old["catalog_key"]) == values:
            return
        db.execute("""INSERT INTO research_source_owners VALUES (?,?,?,?,?,?)
                   ON CONFLICT(source_id) DO UPDATE SET department_id=excluded.department_id,
                   basis=excluded.basis,catalog_key=excluded.catalog_key,
                   updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
                   (key, *values, now(), actor))
        ResearchAccess._audit(db, actor, "assign_department", key,
                              {"department": ROOTS.get(old["department_id"], "")} if old else None,
                              {"department": department, "basis": basis})

    def assign(self, key, department, actor):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sources WHERE id=? AND origin NOT LIKE 'project:%'", (key,)).fetchone():
                raise KeyError(key)
            self.write_owner(db, key, department, "管理员确认" if department else "待确认", actor)

    def sync_groups(self, entries, actor="feishu-sync"):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for entry in entries:
                key, group = entry["source_id"], entry.get("project_group", "UNCLASSIFIED")
                if group not in GROUPS | {"UNCLASSIFIED"}:
                    raise ValueError("资料分组格式无效")
                old = db.execute("SELECT * FROM research_source_groups WHERE source_id=?", (key,)).fetchone()
                db.execute("""INSERT INTO research_source_groups(source_id,catalog_group,updated_at,updated_by) VALUES (?,?,?,?)
                           ON CONFLICT(source_id) DO UPDATE SET catalog_group=excluded.catalog_group,
                           updated_at=excluded.updated_at,updated_by=excluded.updated_by""", (key, group, now(), actor))
                if not old or old["catalog_group"] != group:
                    self._audit(db, actor, "sync_source_group", key, dict(old) if old else None, {"catalog_group": group})
                if "department" in entry:
                    owner = db.execute("SELECT * FROM research_source_owners WHERE source_id=?", (key,)).fetchone()
                    token = entry.get("catalog_key", entry["department"])
                    if owner and owner["catalog_key"] == token and (
                        owner["basis"] != "飞书目录" or ROOTS.get(owner["department_id"]) == entry["department"]
                    ):
                        continue  # Preserve the verified historical assignment on ordinary refreshes.
                    department = entry["department"]
                    if owner and ROOTS.get(owner["department_id"]) in RESTRICTED and department not in RESTRICTED:
                        department = ""  # Automatic reassignment cannot publish old restricted snapshots.
                    self.write_owner(db, key, department, "飞书目录" if department else "待确认", actor, token)

    def override_source(self, source_id, group, actor):
        if group is not None and (not isinstance(group, str) or group not in GROUPS):
            raise ValueError("资料分组格式无效")
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sources WHERE id=?", (source_id,)).fetchone():
                raise KeyError(source_id)
            old = db.execute("SELECT * FROM research_source_groups WHERE source_id=?", (source_id,)).fetchone()
            db.execute("""INSERT INTO research_source_groups(source_id,override_group,updated_at,updated_by) VALUES (?,?,?,?)
                       ON CONFLICT(source_id) DO UPDATE SET override_group=excluded.override_group,
                       updated_at=excluded.updated_at,updated_by=excluded.updated_by""", (source_id, group, now(), actor))
            self._audit(db, actor, "override_source_group", source_id, dict(old) if old else None, {"override_group": group})

    def source_groups(self):
        with self.knowledge.connect() as db:
            # Permissions do not need the full archive, submission counts or question statistics.
            sources = {row["id"]: dict(row) for row in db.execute("""
                SELECT id,url,origin,json_extract(metadata,'$.related_source_id') related FROM sources""")}
            stored = {row["source_id"]: dict(row) for row in db.execute("SELECT * FROM research_source_groups")}
            owners = {row["source_id"]: dict(row) for row in db.execute("SELECT * FROM research_source_owners")}
        by_url = {}
        for source in sources.values():
            if source["origin"].startswith("catalog:"):
                by_url.setdefault(canonical_url(source["url"]), []).append(source["id"])
        resolved = {}

        def resolve(key, trail):
            if key in resolved:
                return resolved[key]
            if key in trail:
                return {"group": "UNCLASSIFIED", "inherited_from": [], "departments": [""]}
            source, saved = sources.get(key, {}), stored.get(key, {})
            own = saved.get("override_group") or saved.get("catalog_group", "UNCLASSIFIED")
            parents = []
            if source and not source.get("origin", "").startswith("catalog:"):
                related = source.get("related")
                parents = ([related] if related else []) + by_url.get(canonical_url(source.get("url")), [])
                parents = sorted({parent for parent in parents if parent != key})
            parent_rows = [resolve(parent, trail | {key}) for parent in parents]
            inherited = [p["group"] for p in parent_rows]
            owner = owners.get(key, {})
            direct = ROOTS.get(owner.get("department_id"), "")
            departments = {name for p in parent_rows for name in p["departments"]}
            if owner or not parents:
                departments.add(direct)
            groups = inherited + ([own] if own != "UNCLASSIFIED" or not inherited else [])
            if source.get("origin", "").startswith("catalog:"):
                for peer in by_url.get(canonical_url(source.get("url")), []):
                    departments.add(ROOTS.get(owners.get(peer, {}).get("department_id"), ""))
                # Duplicate directory entries for the same resource cannot bypass its stricter classification.
                groups += [stored.get(peer, {}).get("override_group") or stored.get(peer, {}).get("catalog_group", "UNCLASSIFIED")
                           for peer in by_url.get(canonical_url(source.get("url")), []) if peer != key]
            group = max(groups, key=lambda item: RANK.get(item, 2), default="UNCLASSIFIED")
            resolved[key] = {"group": group, "catalog_group": saved.get("catalog_group", "UNCLASSIFIED"),
                             "department": direct, "departments": sorted(departments),
                             "basis": owner.get("basis") or ("跟随原资料" if parents else "待确认"),
                             "exists": bool(source),
                             "override_group": saved.get("override_group"), "inherited_from": parents}
            return resolved[key]

        for key in set(sources) | set(stored):
            resolve(key, set())
        return resolved

    def audit(self):
        with self.knowledge.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM research_access_audit ORDER BY sequence DESC LIMIT 100")]
        for row in rows:
            for field in ("before_value", "after_value"):
                row[field] = json.loads(row[field]) if row[field] else None
        return rows


class ScopedResearchStore:
    def __init__(self, knowledge, principal, policy=None):
        self.knowledge, self.principal = knowledge, principal
        self.policy = policy or ResearchAccess(knowledge)
        self.groups = self.policy.source_groups()

    def can_read(self, source_id):
        level = self.principal["group"]
        owners = self.principal.get("owners", [])
        if isinstance(source_id, str) and source_id.startswith("wb:"):
            return controls.permits(source_id, controls.tier(level, owners, self.principal.get("field_revision", 0)))
        row = self.groups.get(source_id)
        return bool(row and row["exists"] and row["departments"]
                    and all(name in owners if level == "CUSTOM" else can_read(level, name)
                            for name in row["departments"]))

    def sources(self):
        visible = [dict(source, departments=self.groups[source["id"]]["departments"])
                   for source in self.knowledge.sources() if self.can_read(source["id"])]
        # Reuse the existing related-source / canonical URL mapping. Only inherit from
        # an unambiguous, visible catalog row, leaving the imported evidence untouched.
        catalog = {s["id"]: s for s in visible if s["origin"].startswith("catalog:")}
        for source in visible:
            parents = self.groups.get(source["id"], {}).get("inherited_from", [])
            if len(parents) == 1 and parents[0] in catalog:
                parent = catalog[parents[0]]
                source.update(topic=parent["topic"], subtopic=parent["subtopic"])
        return visible

    def snapshot(self, source_id, digest=None):
        return self.knowledge.snapshot(source_id, digest) if self.can_read(source_id) else None

    def retrieve(self, question, *, kind="", source_ids=None, limit=14):
        # source_groups already covers the catalog. The SQL query below filters
        # ready sources, so retrieval needn't deserialize every survey's metadata.
        visible = [key for key in self.groups if self.can_read(key)]
        if source_ids:
            visible = [key for key in visible if key in source_ids]
        if not visible:
            return []  # Empty must not fall through to KnowledgeStore's unrestricted default.
        return self.knowledge.retrieve(question, kind=kind, source_ids=visible, limit=limit)

    def export_archive(self):
        archive = self.knowledge.export_archive()
        archive["sources"] = [source for source in archive["sources"] if self.can_read(source["id"])]
        archive["source_count"] = len(archive["sources"])
        archive["saved_source_count"] = sum(bool(source["versions"]) for source in archive["sources"])
        archive["snapshot_count"] = sum(len(source["versions"]) for source in archive["sources"])
        return archive

    def sanitize_answer(self, answer):
        if answer is None:
            return None
        referenced = []
        for part in (answer, answer.get("expanded") or {}):
            referenced.extend(item.get("source_id") for key in ("sources", "statistics") for item in part.get(key, []))
            referenced.extend(part.get("access_sources", []))
        if (any(not key or not self.can_read(key) for key in referenced)
                or (self.principal["group"] == "NONE" and answer.get("mode") != "access_changed")):
            return {"mode": "access_changed", "sources": [], "statistics": [], "findings": [], "actions": [],
                    "gaps": ["此回答引用的资料权限已变化，当前账号无法查看；请按当前可见资料重新分析。"]}
        visible = {k: v for k, v in answer.items() if k not in ("analysis_key", "access_sources", "advice")}
        if visible.get("expanded"):
            visible["expanded"] = self.sanitize_answer(visible["expanded"])
        if "expanding" in visible:
            visible["expanding"] = visible["expanding"] > time()
        return visible

    def sanitize_detail(self, detail):
        from .research_relevance import check_legacy_answer
        for turn in detail["turns"]:
            turn["answer"] = check_legacy_answer(turn, self.sanitize_answer(turn["answer"]))
            # Preserve the explicit scope so a retry cannot silently expand it to all visible sources.
        return detail
