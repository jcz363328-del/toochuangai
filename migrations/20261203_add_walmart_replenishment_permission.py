"""Register Walmart replenishment and grant the process/AI department access."""

from __future__ import annotations

import sys
from pathlib import Path

import pytds

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.permissions.department_permissions import FeishuPermissionManager
from secret_settings import sql_server_config


FUNCTION = 'walmart_replenishment'
DEPARTMENT = '流程与AI部'


def apply_migration():
    connection = pytds.connect(**sql_server_config())
    try:
        cursor = connection.cursor()
        cursor.execute(
            'SELECT ID, BuMen FROM dbo.quanxian WITH (UPDLOCK, HOLDLOCK) '
            'WHERE LTRIM(RTRIM(GongNeng))=%s', (FUNCTION,),
        )
        rows = cursor.fetchall()
        if rows:
            for row_id, departments in rows:
                names = FeishuPermissionManager._split_permission_values(departments)
                value = str(departments or '').strip()
                if DEPARTMENT not in names:
                    value = value + ('；' if value else '') + DEPARTMENT
                cursor.execute(
                    'UPDATE dbo.quanxian SET BuMen=%s, QiYong=1, '
                    'GengXinShiJian=SYSDATETIME() WHERE ID=%s', (value, row_id),
                )
        else:
            cursor.execute(
                'INSERT INTO dbo.quanxian '
                '(GongNeng, MingCheng, YongHu, BuMen, FuJiGongNeng, MiaoShu, QiYong, GengXinShiJian) '
                'VALUES (%s, %s, %s, %s, %s, %s, 1, SYSDATETIME())',
                (FUNCTION, '智能补货中心-沃尔玛', '', DEPARTMENT, 'ai_dept',
                 '沃尔玛库存、销量及补货建议工作台，向流程与AI部开放。'),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == '__main__':
    apply_migration()
    print('walmart_replenishment_permission=applied; department=' + DEPARTMENT)
