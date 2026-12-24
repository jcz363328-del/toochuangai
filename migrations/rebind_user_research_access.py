"""Rebind existing research rules to the login app's open IDs. Dry run by default."""
import argparse
import contextlib
import hashlib
import io
import re

import pytds

from department_permissions import permission_manager
from secret_settings import relocate_storage_path, sql_server_config
from Department.流程与AI部.research_access import ResearchAccess, directory_people
from Department.流程与AI部.research_feishu import FeishuResearchReader
from Department.流程与AI部.research_knowledge import KnowledgeStore, now


def plan_rebind(rules, cursor, reader):
    """Require unique forward and reverse matches. Never grant based on name at login."""
    changes = []
    for row in rules:
        if row["subject_type"] != "user":
            continue
        name, old = row["name"], row["subject_key"]
        matches = directory_people(cursor, name)
        if len(matches) != 1 or matches[0]["name"] != name:
            raise ValueError(f"{name} 在当前应用没有唯一账号")
        uid = matches[0]["user_id"]
        if uid == old:
            continue
        legacy = [{"name": name, "user_id": old}]
        if (directory_people(cursor, name, legacy=True) != legacy
                or directory_people(cursor, old, legacy=True) != legacy
                or directory_people(cursor, old)
                or directory_people(cursor, uid) != matches
                or not re.fullmatch(r"ou_[a-zA-Z0-9]+", uid)):
            raise ValueError(f"{name} 的新旧账号映射存在冲突")
        user = reader.get("/contact/v3/users/" + uid, {"user_id_type": "open_id"}).get("user") or {}
        status = user.get("status") or {}
        if (user.get("open_id") != uid or user.get("name") != name
                or status.get("is_activated") is not True
                or any(status.get(k) is not False for k in ("is_frozen", "is_resigned", "is_exited", "is_unjoin"))):
            raise ValueError(f"{name} 未通过当前飞书应用的在职账号核验")
        changes.append((row, uid))
    return changes


def apply_rebind(policy, changes):
    # Keep the whole batch, audit and cache revision in one transaction.
    actor = "research-login-app-migration"
    with policy.knowledge.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for before, uid in changes:
            current = db.execute("SELECT * FROM research_access_rules WHERE id=?", (before["id"],)).fetchone()
            if not current or dict(current) != before or before["subject_type"] != "user":
                raise ValueError("授权规则已变更，请重新核验")
            key = hashlib.sha256(("user:" + uid).encode()).hexdigest()[:24]
            after = dict(before, id=key, subject_key=uid, updated_at=now(), updated_by=actor)
            db.execute("""UPDATE research_access_rules SET id=?,subject_key=?,updated_at=?,updated_by=?
                          WHERE id=?""", (key, uid, after["updated_at"], actor, before["id"]))
            policy._audit(db, actor, "rebind_user", key, before, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    policy = ResearchAccess(KnowledgeStore(relocate_storage_path("D:/tuchuangai/user-research/knowledge.sqlite3")))
    with contextlib.redirect_stdout(io.StringIO()):
        reader = FeishuResearchReader(permission_manager.get_access_token)
        with pytds.connect(**sql_server_config()) as cn:
            changes = plan_rebind(policy.rules(), cn.cursor(), reader)
    if args.apply:
        apply_rebind(policy, changes)
    print("已更新" if args.apply else "待更新", len(changes), "条个人授权")
    for row, _ in changes:
        print(row["name"], row["access_group"])


if __name__ == "__main__":
    main()
