"""Feishu identities shared by research projects and library permission rules."""
from __future__ import annotations

from dataclasses import dataclass, field

from department_permissions import permission_manager

TEAM = "用户体验与运营部"
AI = "流程与AI部"
CHANNELS = {"TK运营部", "亚马逊运营部", "沃尔玛运营部", "独立站运营部"}
RESTRICTED = {"彩妆品类事业部", "新业务拓展部"}
FULL = RESTRICTED | {TEAM, AI, "品牌中心", "董事会", "财经管理部", "人力资源与行政部"}
LIMITED = CHANNELS | {"睫毛品类事业部", "内容生产工厂", "供应链中心"}

# Submission is independent of read/admin rights. The nearest mapped Feishu
# department wins, including for the research team under 品牌中心.
SUBMITTERS = frozenset({
    "睫毛品类事业部", "彩妆品类事业部", "新业务拓展部", "内容生产工厂",
    "TK运营部", "亚马逊运营部", "沃尔玛运营部", "独立站运营部", "供应链中心",
    "品牌中心", "总经办", "董事会", "财经管理部", "人力资源与行政部", AI,
})

# Stable open_department_id values from the login app. Bind only the business
# roots. Descendants follow Feishu parent IDs, including identically named teams.
ROOTS = {
    "od-a8a7ada04580ed434b2764b2a6515eec": "彩妆品类事业部",
    "od-1e9c0310dd66537d4758c2493e1aabf8": "睫毛品类事业部",
    "od-26194a196fa0507b7e546050fefceb23": "新业务拓展部",
    "od-3a5fdfc4a7c8a87f5f35b297dce74113": "TK运营部",
    "od-9fca123ccde5fe9b2e8705d01365e754": "亚马逊运营部",
    "od-fff327b7d88809776b5e40c292e790cc": "沃尔玛运营部",
    "od-2ecce4360b33f85b8ff630aa44c33868": "独立站运营部",
    "od-c560effca33bf715c15f79a0670fe6ba": "内容生产工厂",
    "od-268c7ab2f3bd4e4419ed91a866e10498": "供应链中心",
    "od-e0e76c979cf6307c50169c547f2bdda0": "品牌中心",
    "od-302bffb958f657016239dcbc0086412c": TEAM,
    "od-e7b5654df37bd9375225e8fce462a408": "财经管理部",
    "od-f400f2b1de53f7303b589420f14b6c5a": "人力资源与行政部",
    "od-f652a036dd421ff38d25b92e423026df": AI,
    "od-d02fe48ba9d23ce63099a7bfb7fae02e": "总经办",
    "od-44dc61c250f0246d8d91bb606828cc15": "董事会",
}
IDS = {name: key for key, name in ROOTS.items()}
ALIASES = {
    "彩妆事业部": "彩妆品类事业部", "睫毛事业部": "睫毛品类事业部",
    "新品类拓展部": "新业务拓展部", "内容工厂": "内容生产工厂", "供应链": "供应链中心",
    "财经": "财经管理部", "人力": "人力资源与行政部", "流程与AI": AI, "AI部": AI,
}


def canonical(name):
    name = str(name or "").strip()
    return ALIASES.get(name, name)


def visibility(departments, admin=False):
    if admin or FULL.intersection(departments):
        return "FULL"
    return "SHARED" if LIMITED.intersection(departments) else "NONE"


def can_read(level, department):
    return level == "FULL" or (level == "SHARED" and department in IDS and department not in RESTRICTED)


def _active(row):
    status = row.get("status")
    if isinstance(status, dict):
        return not status.get("is_deleted")
    return status not in ("invalid", "unmapped", "deleted")


def _lineage(key, row):
    seen = set()
    while key.startswith("od-") and key not in seen and len(seen) < 16:
        seen.add(key)
        root = ROOTS.get(key)
        if root:
            yield key, root
        # The research team also inherits the parent brand's library rules.
        if root and root != TEAM:
            return
        if not row.get("parent_department_id"):
            row = permission_manager.get_department_info(key) or {}
        if not row or not _active(row) or row.get("open_department_id", key) != key:
            return
        if not root:
            yield key, None
        key, row = str(row.get("parent_department_id") or ""), {}


@dataclass
class Membership:
    workbench: dict[str, str] = field(default_factory=dict)
    library_keys: set[str] = field(default_factory=set)
    names: list[str] = field(default_factory=list)
    primary_department: str = ""


def resolve(rows):
    result = Membership()
    # Use the first active membership until Feishu explicitly marks a primary one.
    first = True
    for row in rows:
        if not isinstance(row, dict) or not _active(row) or row.get("source") == "session_fallback":
            continue
        key = str(row.get("open_department_id") or row.get("department_id") or row.get("id") or "").strip()
        if key.startswith("session:"):
            continue
        primary = first or row.get("is_primary_dept") is True
        first = False
        if primary:
            # An unmapped primary department must not fall back to a secondary one.
            result.primary_department = ""
        name = ROOTS.get(key) or str(row.get("name") or "").strip()
        if name and name not in result.names:
            result.names.append(name)
        if not key.startswith("od-"):
            # Compatibility for legacy name-based identities and local previews.
            root = canonical(name)
            result.library_keys.add(root)
            if key and root in IDS and not (
                row.get("source") == "local_dev_session" and root in (AI, TEAM)
            ):
                result.workbench[root] = key
                if primary:
                    result.primary_department = root
            continue
        assigned = False
        for ancestor, root in _lineage(key, row):
            result.library_keys.add(ancestor)
            if root:
                result.library_keys.add(root)
                if not assigned and root in IDS:
                    result.workbench.setdefault(root, key)
                    if primary:
                        result.primary_department = root
                    assigned = True
    return result


def directory_choices():
    """Use the same live, paginated Feishu directory as the permissions console."""
    from core.permissions.shop_departments import choices

    items = choices()
    for item in items:
        root = ROOTS.get(item["id"])
        aliases = [alias for alias, name in ALIASES.items() if root == name]
        if root in CHANNELS:
            aliases.append("渠道")
        item["aliases"] = aliases
    return items
