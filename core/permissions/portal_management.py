"""图创AI 的功能授权和工作台卡片配置。两种设置独立保存。"""
from __future__ import annotations

from contextlib import closing
from functools import wraps
import hashlib
import json
import re
import secrets

import pytds
from flask import current_app, g, jsonify, make_response, request, session, has_app_context

from core.permissions.department_permissions import FeishuPermissionManager, is_local_superadmin
from core.workspace_layout import placement_groups
from secret_settings import sql_server_config

SCOPE = '图创AI'
PUBLIC = {'all', '*', '全部', '登录用户', '全体已登录用户'}
_RULE_COLUMNS = """
    SELECT ID, GongNeng, MingCheng, MiaoShu, BuMen, YongHu, QiYong,
           CONVERT(varchar(33), GengXinShiJian, 126)
    FROM dbo.quanxian
"""
_RULE_SCOPE = """ WHERE LTRIM(RTRIM(BeiZhu))=%s
    AND LTRIM(RTRIM(GongNeng)) NOT IN (N'', N'*') """


class ManagementError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def protected(view):
    """Apply in addition to the normal admin_functions permission check."""
    @wraps(view)
    def manage(*args, **kwargs):
        if (getattr(g, 'permission_debug_state', None) or session.get('permission_debug_departments')
                or session.get('permission_debug_user_open_id') or session.get('permission_debug_user_name')):
            return jsonify(success=False, message='请先退出模拟身份，再使用权限管理。'), 403
        if request.method == 'POST':
            supplied = request.headers.get('X-Permission-CSRF', '')
            expected = session.get('permission_csrf')
            if not expected or not secrets.compare_digest(supplied.encode(), expected.encode()):
                return jsonify(success=False, message='页面验证已过期，请刷新后重试。'), 403
            if (request.content_length or 0) > 131072 or not isinstance(request.get_json(silent=True), dict):
                return jsonify(success=False, message='提交的设置格式不正确。'), 400
        else:
            session.setdefault('permission_csrf', secrets.token_urlsafe(32))
        try:
            response = make_response(view(*args, **kwargs))
        except ManagementError as exc:
            response = make_response(jsonify(success=False, message=str(exc)), exc.status)
        except Exception as exc:
            current_app.logger.error('权限管理操作失败 %s (%s)', request.endpoint, type(exc).__name__)
            response = make_response(jsonify(success=False, message='权限管理服务暂时不可用，请稍后重试。'), 500)
        response.headers['Cache-Control'] = 'no-store'
        return response
    return manage


def _version(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, default=str).encode()).hexdigest()


def _rule(row):
    key = str(row[1] or '').strip()
    return dict(id=row[0], function_name=key, name=str(row[2] or '').strip() or f'未命名功能（{row[0]}）',
                description=str(row[3] or '').strip(),
                departments=FeishuPermissionManager._split_permission_values(row[4]),
                users=FeishuPermissionManager._split_permission_values(row[5]),
                enabled=row[6] is None or bool(row[6]), version=_version(list(row)))


def read_rules():
    """管理目录不依赖只含启用项的运行时权限缓存。"""
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        cursor.execute(_RULE_COLUMNS + _RULE_SCOPE + ' ORDER BY ID', (SCOPE,))
        rules = [_rule(row) for row in cursor.fetchall()]
    return {rule['function_name']: rule for rule in rules if rule['function_name'] not in ('', '*')}


def read_members():
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        cursor.execute("""
            SELECT DISTINCT LTRIM(RTRIM(FeiShu_ID)), LTRIM(RTRIM(YongHu))
            FROM dbo.feishu_id WHERE LEFT(FeiShu_ID, 3) IN (N'ou_', N'ou-')
              AND LTRIM(RTRIM(YongHu)) <> N'' ORDER BY 2, 1
        """)
        return [{'id': row[0], 'name': row[1]} for row in cursor.fetchall()]


def _values(values):
    if not isinstance(values, list) or len(values) > 1000:
        raise ManagementError('请检查所选的部门或成员。')
    out = []
    for item in values:
        if (not isinstance(item, str) or not item.strip() or len(item) > 200
                or re.search(r'[；;,，、\x00-\x1f]', item)):
            raise ManagementError('部门或成员名称无效，请逐项选择。')
        if item.strip() not in out:
            out.append(item.strip())
    return out


def _check_version(provided, latest):
    if not provided or provided != latest:
        raise ManagementError('其他管理员已修改此项，请刷新后重新编辑。', 409)


def _guard_admin(manager, departments, users, enabled):
    if not enabled or not (departments or users):
        raise ManagementError('管理员功能必须保持启用，并保留管理员。')
    if any(name.lower() in PUBLIC for name in departments):
        raise ManagementError('管理员功能不能设为全员开放，请选择指定部门或成员。')
    if is_local_superadmin():
        return
    user_id = session['feishu_user_id']
    context = manager._permission_context(user_id)
    proposed = {'function_name': 'admin_functions', 'bumen': '；'.join(departments), 'yonghu': '；'.join(users)}
    override = manager.get_user_permission_overrides(user_id).get('admin_functions')
    wildcard = manager.get_permission_record('*')
    if not ((override and override['is_allowed']) or manager._check_direct_permission_row(proposed, context)[0]
            or (wildcard and manager._check_direct_permission_row(wildcard, context)[0])):
        raise ManagementError('请保留你自己的管理员权限，避免保存后无法进入。')


def save_rule(data, manager):
    rule_id = data.get('id')
    enabled = data.get('enabled')
    if type(rule_id) is not int or rule_id < 1 or type(enabled) is not bool:
        raise ManagementError('请选择有效的功能和启用状态。')
    departments, users = _values(data.get('departments')), _values(data.get('users'))
    if any(name.lower() in PUBLIC for name in departments):
        if len(departments) > 1:
            raise ManagementError('全员开放和指定部门不能同时选择。')
        departments = ['all']
    if any(item == '*' or (item.startswith('@') and item != '@department_leader') for item in users):
        raise ManagementError('请选择有效的成员。')
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        cursor.execute(_RULE_COLUMNS + _RULE_SCOPE + ' AND ID=%s', (SCOPE, rule_id))
        row = cursor.fetchone()
        if not row or str(row[1] or '').strip() in ('', '*'):
            raise ManagementError('此功能不在图创AI管理范围内。', 404)
        current = _rule(row)
        _check_version(data.get('version'), current['version'])
        if current['function_name'] == 'admin_functions':
            _guard_admin(manager, departments, users, enabled)
        # Lock and compare again after any external identity lookups.
        cursor.execute(_RULE_COLUMNS + ' WITH (UPDLOCK, HOLDLOCK)' + _RULE_SCOPE + ' AND ID=%s', (SCOPE, rule_id))
        latest = cursor.fetchone()
        _check_version(current['version'], _rule(latest)['version'] if latest else None)
        cursor.execute("""
            UPDATE dbo.quanxian SET BuMen=%s, YongHu=%s, QiYong=%s, GengXinShiJian=SYSDATETIME()
        """ + _RULE_SCOPE + ' AND ID=%s AND GongNeng=%s',
                       ('；'.join(departments), '；'.join(users), enabled, SCOPE, rule_id, row[1]))
        if cursor.rowcount == 0:
            raise ManagementError('此功能已变更，请刷新后重试。', 409)
        cursor.execute(_RULE_COLUMNS + _RULE_SCOPE + ' AND ID=%s', (SCOPE, rule_id))
        result = _rule(cursor.fetchone())
        db.commit()
    manager.clear_cache()
    return result


def _placements(cursor):
    cursor.execute("SELECT OBJECT_ID(N'dbo.PortalCardPlacements', N'U')")
    if not cursor.fetchone()[0]:
        return {}
    cursor.execute('SELECT CardHref, GroupKeys FROM dbo.PortalCardPlacements WHERE ScopeName=%s', (SCOPE,))
    return {href: json.loads(keys) for href, keys in cursor.fetchall()}


def load_placements(*, strict=False):
    try:
        with closing(pytds.connect(**sql_server_config())) as db:
            return _placements(db.cursor())
    except (pytds.Error, OSError, ValueError, TypeError):
        if strict:
            raise ManagementError('暂时无法读取部门卡片设置，请稍后重试。', 503)
        # A layout outage must not make the normal workspace unavailable.
        if has_app_context():
            current_app.logger.warning('暂时无法读取部门卡片设置，已使用默认位置')
        return {}


def build_catalog(workspace, rules, placements):
    """Use the server's actual registered links, never user-defined URLs or permission keys."""
    groups = {group['key']: group['name'] for group in workspace['groups']}
    cards = {}

    def collect(item, group=None):
        keys = item.get('required_permissions') or [item.get('permission')]
        matched = [key for key in keys if key in rules]
        if item['href'] == '/tk/dashboard_project':
            matched = [key for key in rules if key in ('tk_dashboard_full', 'tk_joint_dashboard_all')
                       or key.startswith('tk_joint_shop_')]
        if not matched and item.get('permission') in rules:
            matched = [item['permission']]
        if not matched:
            return
        href = item['href']
        card = cards.setdefault(href, dict(href=href, name=item['menu'], aliases=[], defaults=[], rules=[]))
        if item['menu'] != card['name'] and item['menu'] not in card['aliases']:
            card['aliases'].append(item['menu'])
        if group and group not in card['defaults']:
            card['defaults'].append(group)
        for key in matched:
            if key not in card['rules']:
                card['rules'].append(key)

    for group in workspace['groups']:
        if group.get('errors'):
            raise ManagementError('部分部门的功能目录加载失败，请刷新后重试。', 503)
        for item in group['items']:
            collect(item, group['key'])
    for item in workspace.get('available_items', []):
        collect(item)
    for href, card in cards.items():
        saved = placements.get(href, [])
        selected = placement_groups(saved, groups)
        card.update(groups=selected or card['defaults'], custom=bool(selected), version=_version(saved))
    return {'groups': [{'key': key, 'name': name} for key, name in groups.items()],
            'cards': list(cards.values())}


def save_placement(data, catalog):
    href = data.get('href')
    card = next((row for row in catalog['cards'] if row['href'] == href), None)
    if not card:
        raise ManagementError('请选择图创AI中的有效功能卡片。')
    selected = _values(data.get('groups'))
    group_keys = [group['key'] for group in catalog['groups']]
    if any(key not in group_keys for key in selected):
        raise ManagementError('所选部门卡片不存在。')
    selected = [key for key in group_keys if key in selected]
    if set(selected) == set(card['defaults']):
        selected = []
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        # Provision only on the first explicit layout save, never while viewing the dashboard.
        cursor.execute("""
            IF OBJECT_ID(N'dbo.PortalCardPlacements', N'U') IS NULL
            CREATE TABLE dbo.PortalCardPlacements (
                ScopeName NVARCHAR(20) NOT NULL, CardHref NVARCHAR(400) NOT NULL,
                GroupKeys NVARCHAR(2000) NOT NULL, UpdatedBy NVARCHAR(200) NOT NULL,
                UpdatedAt DATETIME2 NOT NULL, PRIMARY KEY (ScopeName, CardHref)
            )
        """)
        cursor.execute("""
            SELECT GroupKeys FROM dbo.PortalCardPlacements WITH (UPDLOCK, HOLDLOCK)
            WHERE ScopeName=%s AND CardHref=%s
        """, (SCOPE, href))
        old = cursor.fetchone()
        _check_version(data.get('version'), _version(json.loads(old[0]) if old else []))
        if old:
            cursor.execute('DELETE FROM dbo.PortalCardPlacements WHERE ScopeName=%s AND CardHref=%s', (SCOPE, href))
        if selected:
            cursor.execute("""
                INSERT INTO dbo.PortalCardPlacements (ScopeName, CardHref, GroupKeys, UpdatedBy, UpdatedAt)
                VALUES (%s, %s, %s, %s, SYSDATETIME())
            """, (SCOPE, href, json.dumps(selected), session['feishu_user_id']))
        db.commit()
    return dict(card, groups=selected or card['defaults'], custom=bool(selected), version=_version(selected))


def settings(manager, workspace):
    if request.method == 'POST' and request.json.get('type') == 'rule':
        rule = save_rule(request.json, manager)
        session.pop('preloaded_functions', None)
        session.pop('preload_time', None)
        return jsonify(success=True, rule=rule)
    rules = read_rules()
    directory = workspace([], management=True).get_json()
    catalog = build_catalog(directory, rules, load_placements(strict=True))
    if request.method == 'POST':
        if request.json.get('type') != 'placement':
            raise ManagementError('请选择要保存的设置。')
        return jsonify(success=True, card=save_placement(request.json, catalog))
    departments = set(manager.get_department_mapping_stats()['department_list'])
    for rule in rules.values():
        departments.update(name for name in rule['departments'] if name.lower() not in PUBLIC)
    return jsonify(success=True, data=dict(catalog, rules=list(rules.values()),
                                          departments=sorted(departments), members=read_members()))
