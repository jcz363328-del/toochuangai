"""按飞书当前部门成员生成店铺授权名单，不使用离线组织架构快照。"""
from __future__ import annotations

from collections import defaultdict

import requests

from core.permissions.department_permissions import permission_manager
from core.permissions.portal_management import ManagementError


def _contacts(token, path, **params):
    """任何一页失败都中止，避免把部分名单当作整个部门。"""
    if not token:
        raise ManagementError('暂时无法连接飞书通讯录，请稍后重试。', 503)
    params.update(department_id_type='open_department_id', user_id_type='open_id', page_size=50)
    seen = set()
    while True:
        try:
            response = permission_manager._feishu_request(
                'GET', 'https://open.feishu.cn/open-apis/contact/v3/' + path,
                headers={'Authorization': 'Bearer ' + token}, params=params.copy())
            payload = response.json()
            if response.status_code != 200 or payload.get('code') != 0:
                raise ValueError
            data = payload['data']
            items = data.get('items') or []
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError
            yield from items
            page = data.get('page_token')
            if not page and not data.get('has_more'):
                return
            if not page or page in seen:
                raise ValueError
            seen.add(page)
            params['page_token'] = page
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ManagementError('未能完整读取飞书通讯录，请稍后重试。', 503) from exc


def _directory(token):
    departments = {}
    for item in _contacts(token, 'departments/0/children', fetch_child='true'):
        if (item.get('status') or {}).get('is_deleted'):
            continue
        key = item.get('open_department_id')
        name = (item.get('name') or '').strip()
        if key and name:
            departments[key] = (name, item.get('parent_department_id'))
    if not departments:
        raise ManagementError('未找到可选的飞书部门，请检查通讯录权限。', 503)
    return departments


def _path(departments, key):
    parts, seen = [], set()
    while key in departments and key not in seen:
        seen.add(key)
        name, key = departments[key]
        parts.append(name)
    return ' / '.join(reversed(parts))


def choices():
    departments = _directory(permission_manager.get_access_token())
    return sorted((dict(id=key, path=_path(departments, key)) for key in departments),
                  key=lambda item: item['path'])


def roster(selected, include_children):
    if (not isinstance(selected, list) or not selected
            or not all(isinstance(key, str) and key for key in selected)):
        raise ManagementError('请至少选择一个部门。')
    if type(include_children) is not bool:
        raise ManagementError('请检查是否包含子部门。')
    token = permission_manager.get_access_token()
    departments = _directory(token)
    scope = set(selected)
    if scope.difference(departments):
        raise ManagementError('所选部门已变更，请重新打开按部门授权。', 409)
    if include_children:
        children = defaultdict(list)
        for key, (_, parent) in departments.items():
            children[parent].append(key)
        pending = list(scope)
        while pending:
            for child in children[pending.pop()]:
                if child not in scope:
                    scope.add(child)
                    pending.append(child)

    people = {}
    for key in sorted(scope):
        for user in _contacts(token, 'users', department_id=key):
            status = user.get('status') or {}
            if any(status.get(flag) for flag in ('is_resigned', 'is_exited', 'is_frozen', 'is_unjoin')):
                continue
            if status.get('is_activated') is False:
                continue
            uid = user.get('open_id')
            name = (user.get('name') or '').strip()
            if not uid or not name or status.get('is_resigned') is not False:
                raise ManagementError('飞书成员信息不完整，请核对通讯录后重试。', 503)
            if uid in people and people[uid] != name:
                raise ManagementError('飞书成员姓名已变更，请重新预览。', 409)
            people[uid] = name
    if not people:
        if not include_children and any(parent in scope for _, parent in departments.values()):
            raise ManagementError('所选部门没有可授权的直属在职成员。如需授权给下级部门，请勾选“包含子部门”。')
        raise ManagementError('所选部门没有可授权的在职成员，请检查部门范围。')
    paths = sorted(_path(departments, key) for key in scope)
    return paths, people
