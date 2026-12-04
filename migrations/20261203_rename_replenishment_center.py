"""Rename the shared replenishment entry without changing access grants."""

import sys
from pathlib import Path

import pytds

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secret_settings import sql_server_config


def apply_migration():
    connection = pytds.connect(**sql_server_config())
    try:
        cursor = connection.cursor()
        cursor.execute(
            'UPDATE dbo.quanxian SET MingCheng=%s, GengXinShiJian=SYSDATETIME() '
            'WHERE LTRIM(RTRIM(GongNeng))=%s',
            ('智能补货中心', 'daily_replenishment_operation'),
        )
        if cursor.rowcount == 0:
            raise LookupError('daily_replenishment_operation permission is missing')
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == '__main__':
    apply_migration()
    print('replenishment_center_name=updated')
