"""管理员维护店铺授权、到货通知、计算机登记及业务参数。查询和写入均使用主站数据库。"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import re

import pytds

from core.permissions import shop_departments
from core.permissions.portal_management import ManagementError, _check_version, _version
from secret_settings import sql_server_config


def _text(value, label, limit=None, *, required=False, trim=True):
    if not isinstance(value, str) or '\0' in value:
        raise ManagementError(f'请检查{label}。')
    if trim:
        value = value.strip()
    if required and not value:
        raise ManagementError(f'请填写{label}。')
    # SQL Server 的 nvarchar(n) 按 UTF-16 码元限制长度。
    if limit and len(value.encode('utf-16-le')) > limit * 2:
        raise ManagementError(f'{label}不能超过 {limit} 个字符。')
    return value


def _number(value, label, minimum=1):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value.strip()):
        value = int(value)
    if type(value) is not int or not minimum <= value <= 2147483647:
        raise ManagementError(f'请输入有效的{label}。')
    return value


def _edited_text(original, value, label, limit=None):
    # 浏览器会把多行文本统一为 LF，空字段也可能来自数据库中的 NULL。
    # 只编辑其他字段时，保留原有换行和 NULL。
    submitted = _text(value, label, limit, trim=False)
    displayed = (original or '').replace('\r\n', '\n').replace('\r', '\n')
    return original if submitted == displayed else submitted


def _operator(value):
    return _text(value, '运营姓名', 5, required=True)


def _operator_rows(cursor, operator, *, lock=False):
    hint = ' WITH (UPDLOCK, HOLDLOCK)' if lock else ''
    cursor.execute('SELECT ID, Dian, YunYing, LeiXing FROM dbo.DianQuanXian' + hint +
                   ' WHERE YunYing=%s ORDER BY LeiXing, Dian, ID', (operator,))
    return cursor.fetchall()


def _shops(cursor, data):
    operator = _text(data.get('operator', ''), '运营姓名', 5)
    shop = data.get('shop', '')
    if operator and shop != '':
        raise ManagementError('运营和店铺只能选一项查询。')
    if operator:
        rows = _operator_rows(cursor, operator)
    elif shop != '':
        cursor.execute("""SELECT ID, Dian, YunYing, LeiXing FROM dbo.DianQuanXian
                          WHERE Dian=%s ORDER BY LeiXing, YunYing, ID""",
                       (_number(shop, '店铺编号', 0),))
        rows = cursor.fetchall()
    else:
        cursor.execute("""SELECT ID, Dian, YunYing, LeiXing FROM dbo.DianQuanXian
                          ORDER BY Dian, LeiXing, YunYing, ID""")
        rows = cursor.fetchall()
    return dict(rows=[dict(shop=shop_id, operator=name, kind=kind) for _, shop_id, name, kind in rows],
                version=_version(rows) if operator else None)


def _shop_kind(value):
    kind = _number(value, '权限类型')
    if kind not in (1, 2):
        raise ManagementError('请选择类型 1 或 2。')
    return kind


def _shop_kinds(values):
    if not isinstance(values, list) or not values:
        raise ManagementError('请至少选择一种权限类型。')
    return sorted({_shop_kind(value) for value in values})


def _shop_numbers(value):
    raw = _text(value, '店铺编号', required=True)
    # 逗号两侧可有空白，连续逗号仍视为缺少编号。
    items = re.split(r'\s*[,，]\s*|\s+', raw)
    shops = list(dict.fromkeys(_number(item, '店铺编号', 0) for item in items))
    if len(shops) > 1000:
        raise ManagementError('每次最多处理 1000 家店铺。')
    return shops


def _existing_shops(cursor, operator, kind):
    cursor.execute("""SELECT Dian FROM dbo.DianQuanXian WITH (UPDLOCK, HOLDLOCK)
                      WHERE YunYing=%s AND LeiXing=%s""", (operator, kind))
    return Counter(row[0] for row in cursor.fetchall())


def _grant_shops(cursor, operator, kind, shops):
    existing = _existing_shops(cursor, operator, kind)
    added = [shop for shop in shops if shop not in existing]
    if added:
        placeholders = ','.join(['(%s)'] * len(added))
        cursor.execute(f"""INSERT INTO dbo.DianQuanXian (YunYing, LeiXing, Dian)
                           SELECT %s, %s, v.Dian FROM (VALUES {placeholders}) AS v(Dian)""",
                       (operator, kind, *added))
    return dict(operator=operator, kind=kind, added=added,
                existing=[shop for shop in shops if shop in existing])


def _add_shops(cursor, data):
    names = data.get('operators', [data.get('operator')])
    if not isinstance(names, list) or not names:
        raise ManagementError('请至少选择一位运营。')
    # 一次校验整批，按固定顺序加锁，所有组合共用同一事务。
    operators = sorted({_operator(name) for name in names})
    kinds = _shop_kinds(data.get('kinds', [data.get('kind')]))
    shops = _shop_numbers(data.get('shops'))
    groups = [_grant_shops(cursor, operator, kind, shops) for operator in operators for kind in kinds]
    changed = sum(len(group['added']) for group in groups)
    if 'operators' not in data and 'kinds' not in data:
        # 兼容旧版单选表单的逐店返回格式。
        existing = set(groups[0]['existing'])
        results = [dict(shop=shop, result='已存在' if shop in existing else '已添加') for shop in shops]
        return dict(results=results, changed=changed)
    return dict(groups=groups, shop_count=len(shops), changed=changed)


def _department_preview(data):
    shops = _shop_numbers(data.get('shops'))
    kinds = _shop_kinds(data.get('kinds'))
    selected = data.get('departments')
    include_children = data.get('include_children', False)
    paths, people = shop_departments.roster(selected, include_children)
    # DianQuanXian 只能按姓名授权。不同飞书账号同名时不能把权限授给其中一人。
    operators, excluded = [], []
    for name, count in sorted(Counter(people.values()).items()):
        if count > 1:
            excluded.append(f'{name}（多个账号同名）')
        elif len(name.encode('utf-16-le')) > 10:
            excluded.append(f'{name}（姓名超过 5 个字符）')
        else:
            operators.append(name)
    if not operators:
        raise ManagementError('没有可授权的成员。已排除：' + '、'.join(excluded))
    version = _version([sorted(set(selected)), include_children, paths, sorted(people.items()), shops, kinds])
    return dict(paths=paths, operators=operators, excluded=excluded, shops=shops, kinds=kinds, version=version)


def _delete_shops(cursor, data):
    operator = _operator(data.get('operator'))
    kind = _shop_kind(data.get('kind'))
    shops = _shop_numbers(data.get('shops'))
    existing = _existing_shops(cursor, operator, kind)
    changed = [shop for shop in shops if shop in existing]
    if changed:
        placeholders = ','.join(['%s'] * len(changed))
        cursor.execute(f"""DELETE FROM dbo.DianQuanXian WHERE YunYing=%s AND LeiXing=%s
                           AND Dian IN ({placeholders})""", (operator, kind, *changed))
    results = []
    for shop in shops:
        result = f'已删除 {existing[shop]} 条' if existing[shop] else '未找到权限'
        results.append(dict(shop=shop, result=result))
    return dict(results=results, changed=len(changed))


def _clear_shops(cursor, data):
    operator = _operator(data.get('operator'))
    rows = _operator_rows(cursor, operator, lock=True)
    _check_version(data.get('version'), _version(rows))
    if not rows or data.get('confirm') != operator:
        raise ManagementError('请核对要清空店铺权限的运营姓名。')
    cursor.execute('DELETE FROM dbo.DianQuanXian WHERE YunYing=%s', (operator,))
    return dict(deleted=len(rows))


_COMPUTERS = """SELECT CNID, CName, UName, D_Number, BeiZhu, BuMen, YouXiang, ShiFouLiZhi
                FROM dbo.ComputerName"""
_PARAMS = 'SELECT ID, ShiXiang, ShouJianRen, BeiZhu FROM dbo.YouJianTongZhi'


def _record(row, fields):
    return dict(zip(fields, row), version=_version(row))


_ARRIVALS = 'SELECT Dian, UName, QiYong FROM dbo.DianPuTongZhiRen'
_ARRIVAL_SCOPE = " WHERE TongZhiLeiXing=N'到货通知'"
_ARRIVAL_KEY = _ARRIVAL_SCOPE + ' AND Dian=%s AND UName=%s'


def _arrivals(cursor, data):
    name = _text(data.get('name', ''), '接收人姓名', 50)
    shop = data.get('shop', '')
    if name and shop != '':
        raise ManagementError('接收人和店铺只能选一项查询。')
    sql = _ARRIVALS + _ARRIVAL_SCOPE
    if name:
        cursor.execute(sql + ' AND UName=%s ORDER BY Dian', (name,))
    elif shop != '':
        cursor.execute(sql + ' AND Dian=%s ORDER BY UName', (_number(shop, '店铺代号', 0),))
    else:
        cursor.execute(sql + ' ORDER BY Dian, UName')
    return dict(rows=[_record(row, ('shop', 'name', 'enabled')) for row in cursor.fetchall()])


def _locked_arrival(cursor, key):
    cursor.execute(_ARRIVALS + ' WITH (UPDLOCK, HOLDLOCK)' + _ARRIVAL_KEY, key)
    return cursor.fetchone()


def _save_arrival(cursor, data):
    shop = _number(data.get('shop'), '店铺代号', 0)
    name = _text(data.get('name'), '接收人姓名', 50, required=True)
    key = (shop, name)
    if data['action'] == 'add':
        current = _locked_arrival(cursor, key)
        if not current:
            cursor.execute("""INSERT INTO dbo.DianPuTongZhiRen (Dian, TongZhiLeiXing, UName, QiYong)
                              VALUES (%s, N'到货通知', %s, 1)""", key)
        elif not current[2]:
            cursor.execute('UPDATE dbo.DianPuTongZhiRen SET QiYong=1' + _ARRIVAL_KEY, key)
        return dict(shop=shop, name=name, changed=not current or not current[2])

    enabled = data.get('enabled')
    if type(enabled) is not bool:
        raise ManagementError('请选择到货通知的启用状态。')
    original = (_number(data.get('original_shop'), '原店铺代号', 0),
                _text(data.get('original_name'), '原接收人姓名', 50, required=True))
    current = _locked_arrival(cursor, original)
    _check_version(data.get('version'), _version(current) if current else None)
    if key != original:
        target = _locked_arrival(cursor, key)
        if target and target != current:
            raise ManagementError('该店铺已有这位接收人的到货通知权限，请在列表中修改已有记录。', 409)
    cursor.execute('UPDATE dbo.DianPuTongZhiRen SET Dian=%s, UName=%s, QiYong=%s' + _ARRIVAL_KEY,
                   (shop, name, enabled, *original))
    return dict(shop=shop, name=name)


def _computers(cursor, data):
    user = _text(data.get('user', ''), '用户名', 50)
    cnid = data.get('cnid', '')
    multiple = data.get('multiple', False)
    if type(multiple) is not bool or sum((bool(user), cnid != '', multiple)) > 1:
        raise ManagementError('请按用户名、CNID 或多部门分别查询。')
    if multiple:
        cursor.execute(_COMPUTERS + """
            WHERE UName IN (SELECT UName FROM dbo.ComputerName GROUP BY UName
                            HAVING COUNT(DISTINCT BuMen)>1) ORDER BY UName, CNID""")
    elif cnid != '':
        cursor.execute(_COMPUTERS + ' WHERE CNID=%s', (_number(cnid, 'CNID'),))
    elif user:
        cursor.execute(_COMPUTERS + ' WHERE CHARINDEX(%s, UName)>0 ORDER BY CNID', (user,))
    else:
        cursor.execute(_COMPUTERS + ' ORDER BY CNID')
    fields = ('id', 'computer', 'user', 'serial', 'note', 'department', 'email', 'left')
    return dict(rows=[_record(row, fields) for row in cursor.fetchall()])


def _last_used(cursor, data):
    cursor.execute('SELECT CName FROM dbo.ComputerName WHERE CNID=%s', (_number(data.get('id'), 'CNID'),))
    row = cursor.fetchone()
    if not row or not (row[0] or '').strip():
        raise ManagementError('找不到该计算机，请刷新后重试。', 404)
    cursor.execute("""SELECT CONVERT(varchar(19), MAX([Time]), 120) FROM dbo.CaiDanShiYongJiLu
                      WHERE CHARINDEX(%s, UserName)>0""", (row[0],))
    return dict(computer=row[0], last_used=cursor.fetchone()[0])


def _locked_row(cursor, query, key, row_id, version):
    cursor.execute(query + f' WITH (UPDLOCK, HOLDLOCK) WHERE {key}=%s', (row_id,))
    row = cursor.fetchone()
    _check_version(version, _version(row) if row else None)
    return row


def _edit_computer(cursor, data):
    cnid = _number(data.get('id'), 'CNID')
    original = _locked_row(cursor, _COMPUTERS, 'CNID', cnid, data.get('version'))
    if data['action'] == 'delete':
        cursor.execute('DELETE FROM dbo.ComputerName WHERE CNID=%s', (cnid,))
    else:
        computer = _text(data.get('computer'), '计算机名', 50, required=True)
        user = _text(data.get('user'), '用户名', 50)
        serial = _text(data.get('serial'), 'C 盘序列号', 20)
        if serial and not serial.upper().startswith('C'):
            serial = _text('C' + serial, 'C 盘序列号', 20)
        department = _text(data.get('department'), '部门', 12)
        email = _text(data.get('email'), '邮箱', 100)
        note = _edited_text(original[4], data.get('note'), '备注', 500)
        cursor.execute("""UPDATE dbo.ComputerName SET CName=%s, UName=%s, D_Number=%s,
                          BeiZhu=%s, BuMen=%s, YouXiang=%s WHERE CNID=%s""",
                       (computer, user, serial, note, department, email, cnid))
    return dict(id=cnid)


def _virtual(cursor, data):
    user = _text(data.get('user'), '用户名', 50, required=True)
    department = _text(data.get('department'), '部门', 12, required=True)
    left = data.get('left')
    if left not in ('Y', 'N'):
        raise ManagementError('请选择是否离职。')
    cursor.execute('SELECT TOP 1 CNID FROM dbo.ComputerName WITH (UPDLOCK, HOLDLOCK) WHERE UName=%s',
                   (user,))
    if cursor.fetchone():
        raise ManagementError('该用户名已有登记，请按用户名查询，不能重复新增虚拟电脑。', 409)
    cursor.execute('SELECT TOP 1 CNID FROM dbo.ComputerName WHERE BuMen=%s', (department,))
    if not cursor.fetchone() and data.get('confirm_department') != department:
        return dict(confirm_department=department)
    # 沿用原登记工具的虚拟电脑占位信息，不向该地址发送邮件。
    cursor.execute("""
        INSERT INTO dbo.ComputerName (CName, UName, D_Number, BeiZhu, BuMen, YouXiang, ShiFouLiZhi)
        OUTPUT INSERTED.CNID
        VALUES (%s, %s, N'C123456', CONVERT(nvarchar(10), GETDATE(), 23)+N'：新增加的虚拟电脑',
                %s, N'bijc@jimire.com', %s)
    """, (user, user, department, left))
    return dict(id=cursor.fetchone()[0])


def _parameters(cursor, data):
    cursor.execute(_PARAMS + ' ORDER BY ID')
    fields = ('id', 'name', 'value', 'note')
    return dict(rows=[_record(row, fields) for row in cursor.fetchall()])


def _edit_parameter(cursor, data):
    action = data['action']
    if action != 'add':
        row_id = _number(data.get('id'), '参数 ID')
        original = _locked_row(cursor, _PARAMS, 'ID', row_id, data.get('version'))
        if action == 'delete':
            cursor.execute('DELETE FROM dbo.YouJianTongZhi WHERE ID=%s', (row_id,))
            return dict(id=row_id)
        value = _edited_text(original[2], data.get('value'), '参数值')
        note = _edited_text(original[3], data.get('note'), '说明', 500)
        cursor.execute('UPDATE dbo.YouJianTongZhi SET ShouJianRen=%s, BeiZhu=%s WHERE ID=%s',
                       (value, note, row_id))
    else:
        name = _text(data.get('name'), '参数名', 100, required=True)
        value = _text(data.get('value'), '参数值', trim=False)
        note = _text(data.get('note'), '说明', 500, trim=False)
        cursor.execute('SELECT ID FROM dbo.YouJianTongZhi WITH (UPDLOCK, HOLDLOCK) WHERE ShiXiang=%s', (name,))
        if cursor.fetchone():
            raise ManagementError('参数名已存在，请在列表中选择该参数进行编辑。', 409)
        cursor.execute("""INSERT INTO dbo.YouJianTongZhi (ShiXiang, ShouJianRen, BeiZhu)
                          OUTPUT INSERTED.ID VALUES (%s,%s,%s)""", (name, value, note))
        row_id = cursor.fetchone()[0]
    return dict(id=row_id)


_ACTIONS = {
    'shops': {'list': _shops, 'add': _add_shops, 'delete': _delete_shops, 'clear': _clear_shops},
    'arrivals': {'list': _arrivals, 'add': _save_arrival, 'update': _save_arrival},
    'computers': {'list': _computers, 'last_used': _last_used, 'virtual': _virtual,
                  'update': _edit_computer, 'delete': _edit_computer},
    'parameters': {'list': _parameters, 'add': _edit_parameter,
                   'update': _edit_parameter, 'delete': _edit_parameter},
}


def execute(section, data):
    action = data.get('action')
    # 飞书查询在数据库事务前完成。确认时重新取名单，只向服务端解析出的成员授权。
    if section == 'shops' and action == 'departments':
        return dict(departments=shop_departments.choices())
    if section == 'shops' and action in ('preview_departments', 'add_departments'):
        preview = _department_preview(data)
        if action == 'preview_departments':
            return preview
        if data.get('version') != preview['version']:
            raise ManagementError('部门名单或授权范围已变化，请返回修改并重新预览。', 409)
        action = 'add'
        data = dict(action=action, operators=preview['operators'], kinds=preview['kinds'], shops=data['shops'])
    if not isinstance(action, str) or action not in _ACTIONS.get(section, {}):
        raise ManagementError('请选择有效的管理操作。')
    with closing(pytds.connect(**sql_server_config())) as db:
        try:
            result = _ACTIONS[section][action](db.cursor(), data)
            if action not in ('list', 'last_used') and 'confirm_department' not in result:
                db.commit()
            return result
        except Exception:
            db.rollback()
            raise
