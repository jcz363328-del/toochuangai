"""Place existing workspace links without altering their access rules."""

from __future__ import annotations

from core.organization import BUSINESS_DEPARTMENTS


# 原模板、已保存的卡片位置和旧工作台会话仍使用这些分组键。
LEGACY_GROUPS = {
    'tech_dept': 'brand_center',
    'visual_design_dept': 'brand_center',
    'photography_dept': 'brand_center',
    'warehouse_group': 'supply_chain',
    'procurement_dept': 'supply_chain',
    'rd_dept': 'lash_division',
    'shenzhen_dept': 'finance_dept',
}


def department_groups():
    return {
        key: dict(key=key, name=name, items=[], errors=[], unavailable_reason='',
                  legacy_keys=[old for old, current in LEGACY_GROUPS.items() if current == key])
        for key, name in BUSINESS_DEPARTMENTS.items()
    }


def placement_groups(keys, destinations):
    """Resolve historical placements without rewriting their stored version."""
    if not isinstance(keys, (list, tuple)):
        return []
    selected = {LEGACY_GROUPS.get(key, key) for key in keys if isinstance(key, str)}
    return [key for key in destinations if key in selected]


def load_placements():
    # Imported lazily because the management page also builds the default catalog.
    from core.permissions.portal_management import load_placements as read_placements
    return read_placements()


def apply_placements(groups, placements, available_items=()):
    """Return a new catalog with each configured link once per chosen department.

    A saved location can only refer to a known card and existing departments.
    Empty or obsolete assignments keep the original layout. Cards sharing a URL
    preserve their original aliases until an administrator moves that link.
    """
    destinations = {group['key'] for group in groups}
    targets = {}
    for href, keys in placements.items():
        valid = placement_groups(keys, destinations)
        if valid:
            targets[href] = set(valid)

    moved = {}
    result = []
    for group in groups:
        kept = []
        for item in group['items']:
            href = item['href']
            if href not in targets:
                kept.append(item)
                continue
            if href not in moved:
                moved[href] = dict(item, assigned=True)
            else:
                # Aliases must never allow a weaker check to replace a stricter one.
                current = moved[href]
                current['allowed'] = current['allowed'] and item['allowed']
                current['required_permissions'] = list(dict.fromkeys([
                    *current.get('required_permissions', ()), *item.get('required_permissions', ())]))
        result.append(dict(group, items=kept))

    for item in available_items:
        if item['href'] in targets and item['href'] not in moved:
            moved[item['href']] = dict(item, assigned=True)
    for group in result:
        for href, item in moved.items():
            if group['key'] in targets[href]:
                group['items'].append(dict(item))
        if group['items'] and group.get('unavailable_reason'):
            group['unavailable_reason'] = ''
    return result
