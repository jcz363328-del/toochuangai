"""Versioned console settings in the same store as source ownership and its audit trail."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from flask import current_app, g, has_app_context

from secret_settings import relocate_storage_path
from . import research_departments as org


def empty():
    return {"version": 0, "field_revision": 0, "departments": {}, "fields": {}, "readers": {}}


def read(db):
    row = db.execute("SELECT value FROM research_access_settings WHERE key='console'").fetchone()
    return json.loads(row[0]) if row else empty()


def current():
    """One immutable snapshot per workbench request, including directory projections."""
    if not has_app_context():
        return empty()
    if not hasattr(g, "research_controls"):
        path = Path(current_app.config.get("RESEARCH_KNOWLEDGE_PATH") or
                    relocate_storage_path("D:/tuchuangai/user-research/knowledge.sqlite3"))
        # Standalone workbench installations may predate the knowledge library.
        if not path.exists():
            return empty()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_access_settings'").fetchone()
            g.research_controls = read(db) if exists else empty()
    return g.research_controls


def department(name, rules):
    return rules.get("departments", {}).get(name) or {
        "level": org.visibility([name]), "owners": [], "can_submit": name in org.SUBMITTERS,
    }


def scope(names, rules, local=False):
    """Return a union over assigned business roots. Only FULL includes unassigned material."""
    if local:
        return "FULL", sorted(org.IDS)
    owners = set()
    shared = org.IDS.keys() - org.RESTRICTED
    for name in set(names).intersection(org.IDS):
        row = department(name, rules)
        if row["level"] == "FULL":
            return "FULL", sorted(org.IDS)
        if row["level"] == "SHARED":
            owners.update(shared)
        if row["level"] == "CUSTOM":
            owners.update(set(row["owners"]).intersection(org.IDS))
    return ("SHARED" if owners == shared else "CUSTOM" if owners else "NONE"), sorted(owners)


def tier(level, owners, revision=0):
    # Workbench citations are reused only under a compatible field policy and scope.
    if level == "NONE":
        return ""
    name = level.lower()
    if level == "CUSTOM":
        name += "-" + hashlib.sha256("|".join(sorted(owners)).encode()).hexdigest()[:24]
    return name + (f".v{revision}" if revision else "")


def permits(key, active):
    if not active or not key.startswith("wb:"):
        return False
    previous = key.split(":", 2)[1]
    return previous == active or (active.startswith("full") and previous == active.replace("full", "shared", 1))


def validate(action, data, tags, accounts):
    if action == "department":
        name = org.ROOTS.get(str(data.get("id")))
        level, submit, owners = data.get("level"), data.get("can_submit"), data.get("owners", [])
        if not name or level not in ("FULL", "SHARED", "NONE", "CUSTOM") or type(submit) is not bool:
            raise ValueError("请检查部门、查看范围和提报权限")
        if level == "CUSTOM" and (not isinstance(owners, list) or not owners or
                                  any(not isinstance(k, str) or k not in org.IDS for k in owners)):
            raise ValueError("请至少选择一个有效的提报部门")
        return "departments", name, {"level": level, "can_submit": submit,
                                     "owners": sorted(set(owners)) if level == "CUSTOM" else []}
    if action == "fields":
        changes = data.get("changes")
        if not isinstance(changes, dict) or not changes or any(
                k not in tags or type(v) is not bool or v == bool(tags[k]["is_private"]) for k, v in changes.items()):
            raise ValueError("请重新核对需要调整的保密字段")
        return "fields", "用户画像", changes
    if action == "reader":
        uid, mode = data.get("user_id"), data.get("mode")
        if not isinstance(uid, str) or not uid.startswith(("ou_", "ou-")) or mode not in ("all", "selected", "none", "default"):
            raise ValueError("请选择有效的飞书账号及查看权限")
        if mode == "default":
            return "readers", uid, None
        if len(accounts) != 1 or accounts[0]["user_id"] != uid:
            raise ValueError("无法唯一确认飞书账号，请重新查找")
        codes = data.get("codes", [])
        if mode == "selected" and (not isinstance(codes, list) or not codes or
                 any(not isinstance(k, str) or k not in tags or not tags[k]["is_private"] for k in codes)):
            raise ValueError("请至少选择一个当前保密字段")
        return "readers", uid, {"name": accounts[0]["name"], "mode": mode,
                                "codes": sorted(set(codes)) if mode == "selected" else []}
    raise ValueError("不支持的权限设置")


class Conflict(ValueError):
    pass


def save(policy, actor, version, change):
    section, target, value = change
    with policy.knowledge.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rules = read(db)
        if type(version) is not int or version != rules["version"]:
            raise Conflict("权限设置已更新，请刷新后重新核对")
        if section == "fields":
            before = {k: not v for k, v in value.items()}
            rules["fields"].update(value)
            rules["field_revision"] += 1
            # Reclassifying a previously public field must not silently revive a selective grant.
            for row in rules["readers"].values():
                row["codes"] = [k for k in row["codes"] if value.get(k, True)]
        elif section == "departments":
            before = department(target, rules)
            rules[section][target] = value
        else:
            before = rules[section].pop(target, None)
            if value:
                rules[section][target] = value
        rules["version"] += 1
        db.execute("INSERT OR REPLACE INTO research_access_settings(key,value) VALUES ('console',?)",
                   (json.dumps(rules, ensure_ascii=False),))
        policy._audit(db, actor, "set_" + section, target, before, value)
    if has_app_context():
        g.research_controls = rules
    return rules


def default_readers():
    """Resolve inherited staff access separately from explicit console overrides."""
    from core.permissions.shop_departments import roster
    from .research_workbench import Actor, PRIVATE_COLUMNS_PERMISSION, permission_manager, transaction

    inherited, warnings = {}, []
    if current_app.config.get("RESEARCH_KNOWLEDGE_PATH") and "research_workbench_db" not in current_app.extensions:
        return inherited, ["当前资料库未连接用户工作台。"]
    for dep in (org.TEAM, org.AI):
        try:
            _, members = roster([org.IDS[dep]], True)
            for uid, name in members.items():
                if Actor(uid, {dep: org.IDS[dep]}).operator:
                    inherited[uid] = {"name": name, "basis": dep}
        except Exception:
            warnings.append(dep + "成员暂未获取，名单可能不完整。")
    try:
        if permission_manager.is_permission_enabled(PRIVATE_COLUMNS_PERMISSION):
            with transaction() as db:
                for row in db.all("""SELECT UserID AS uid, UserName AS name FROM dbo.UserPermissionOverrides
                                  WHERE FunctionName=%s AND IsAllowed=1""", PRIVATE_COLUMNS_PERMISSION):
                    inherited.setdefault(row["uid"], {"name": row["name"], "basis": "主站个人授权"})
    except Exception:
        warnings.append("暂时无法读取主站个人授权。")
    return inherited, warnings


def readers(rules):
    inherited, warnings = default_readers()
    rows = []
    for uid in sorted(set(inherited) | set(rules["readers"])):
        base = inherited.get(uid, {})
        override = rules["readers"].get(uid, {})
        rows.append({"user_id": uid, "name": base.get("name") or override.get("name") or uid,
                     "basis": base.get("basis", ""), "mode": override.get("mode", "default"),
                     "codes": override.get("codes", [])})
    return rows, warnings
