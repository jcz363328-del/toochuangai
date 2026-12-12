"""Place existing workspace links without altering their access rules."""

from __future__ import annotations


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
        if isinstance(keys, (list, tuple)):
            valid = [key for key in keys if isinstance(key, str) and key in destinations]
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
