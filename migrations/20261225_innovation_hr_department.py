"""统一创新统计、会议抽签和人力菜单名称。默认预演并回滚，--apply 提交。"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import pytds

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secret_settings import sql_server_config


OLD = '人力行政部'
NEW = '人力资源与行政部'


def update_view(cursor):
    cursor.execute("SELECT OBJECT_DEFINITION(OBJECT_ID(N'dbo.v_QuanYuanChuangXin'))")
    definition = cursor.fetchone()[0] or ''
    # 仅更改创新视图中 ComputerName 的回退规则，保留其他部门映射与发起人归属。
    old_rule = f"when '人力' then '{OLD}'"
    new_rule = f"when '人力' then N'{NEW}' when N'{OLD}' then N'{NEW}'"
    if new_rule in definition:
        return False
    if definition.count(old_rule) != 1 or 'COALESCE(ini.department,bumen,' not in definition:
        raise RuntimeError('创新统计视图已变化，请先检查部门回退规则')
    definition, count = re.subn(
        r'^\s*(?:CREATE|ALTER)\s+VIEW\s+(?:dbo\.)?v_QuanYuanChuangXin\b',
        'ALTER VIEW dbo.v_QuanYuanChuangXin', definition, flags=re.I,
    )
    if count != 1:
        raise RuntimeError('创新统计视图名称不符合预期')
    cursor.execute(definition.replace(old_rule, new_rule))
    return True


def snapshot(cursor):
    cursor.execute("SELECT 编号, 最高分, 是否通过, 部门 FROM dbo.v_QuanYuanChuangXin")
    proposals = cursor.fetchall()
    cursor.execute("""SELECT id, meeting_type, round_number, draw_batch, selected_at, selected_by, department
                      FROM dbo.innovation_meeting_draws""")
    return proposals, cursor.fetchall()


def migrate(cursor):
    cursor.execute('SET LOCK_TIMEOUT 5000; SET ANSI_NULLS ON; SET QUOTED_IDENTIFIER ON;')
    before = snapshot(cursor)
    changed = update_view(cursor)
    cursor.execute("UPDATE dbo.InnovationInitiatorDepartments SET department=%s WHERE department=%s", (NEW, OLD))
    # 同轮若已有新名，唯一索引会中止事务，不删除或合并任何一次抽签。
    cursor.execute("UPDATE dbo.innovation_meeting_draws SET department=%s WHERE department=%s", (NEW, OLD))
    cursor.execute("""
        UPDATE dbo.quanxian
        SET MingCheng=REPLACE(MingCheng, %s, %s), MiaoShu=REPLACE(MiaoShu, %s, %s),
            GengXinShiJian=SYSDATETIME()
        WHERE GongNeng='hr_admin_dept' AND (MingCheng LIKE %s OR MiaoShu LIKE %s)
    """, (OLD, NEW, OLD, NEW, f'%{OLD}%', f'%{OLD}%'))
    result = {'view_updated': changed, 'menu_updated': cursor.rowcount}
    after = snapshot(cursor)
    for key, original, actual in zip(('proposals', 'draws'), before, after):
        expected = Counter((*row[:-1], NEW if row[-1] == OLD else row[-1]) for row in original)
        if Counter(actual) != expected:
            raise RuntimeError(f'{key} 核对失败，已停止更改')
        result[key] = dict(total=len(actual), renamed=sum(r[-1] == OLD for r in original),
                           current=sum(r[-1] == NEW for r in actual))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with pytds.connect(**sql_server_config(), login_timeout=6, timeout=15) as db:
        try:
            result = migrate(db.cursor())
            if args.apply:
                db.commit()
            else:
                db.rollback()
            print('applied' if args.apply else 'rolled back', result)
        except Exception:
            db.rollback()
            raise
