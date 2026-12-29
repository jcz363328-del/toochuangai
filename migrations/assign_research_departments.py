"""Bind existing Feishu sources once. No text, snapshots or old grants are rewritten.

Run from the application root with python -m migrations.assign_research_departments
and add --apply to persist the reviewed mappings.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

from Department.流程与AI部.research_access import ResearchAccess
from Department.流程与AI部.research_agent import reader
from Department.流程与AI部.research_departments import ROOTS
from Department.流程与AI部.research_knowledge import KnowledgeStore
from secret_settings import relocate_storage_path


def plan(entries, keys):
    # A historical name match is valid only for that row and its original
    # requester. It must never become a permanent rule for a person's future work.
    bindings = json.loads(Path(__file__).with_name("research_owner_bindings.json").read_text(encoding="utf-8"))
    for item in entries:
        key = item["source_id"]
        if key not in keys:
            continue
        department = item["department"]
        basis = "飞书目录" if department else "待确认"
        saved = bindings.get(key)
        if not department and saved and saved[1] == item["catalog_key"] and saved[0] in ROOTS:
            department, basis = ROOTS[saved[0]], "历史需求方核对"
        yield key, department, basis, item["catalog_key"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    path = Path(relocate_storage_path("D:/tuchuangai/user-research/knowledge.sqlite3")).resolve()
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        keys = {r[0] for r in db.execute("SELECT id FROM sources WHERE origin LIKE 'catalog:%'")}
    finally:
        db.close()
    rows = list(plan(reader().catalog(), keys))
    print("已核对的目录记录", len(rows), "目录未返回", len(keys) - len(rows))
    print(dict(Counter(name or "待确认" for _, name, _, _ in rows)))
    if not args.apply:
        return
    policy = ResearchAccess(KnowledgeStore(path))
    count = 0
    with policy.knowledge.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for key, department, basis, fingerprint in rows:
            owner = db.execute("SELECT * FROM research_source_owners WHERE source_id=?", (key,)).fetchone()
            if owner and not (owner["basis"] == "待确认" and owner["updated_by"] == "feishu-sync"
                              and owner["catalog_key"] == fingerprint and department):
                continue
            policy.write_owner(db, key, department, basis, "research-dept-migration", fingerprint)
            count += 1
    print("已写入", count)


if __name__ == "__main__":
    main()
