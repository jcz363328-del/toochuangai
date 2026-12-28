"""只添加缺失的创新兑换权限，保留管理员设置的范围和启用状态。"""
from contextlib import closing

import pytds

from core.permissions.permission_seed_data import INNOVATION_REWARD_RULES
from secret_settings import sql_server_config


def insert_missing_rule(cursor, row):
    cursor.execute("""
        IF NOT EXISTS (
            SELECT 1 FROM dbo.quanxian WITH (UPDLOCK, HOLDLOCK)
            WHERE LTRIM(RTRIM(GongNeng))=%s
        )
        INSERT INTO dbo.quanxian
            (GongNeng, MingCheng, YongHu, BuMen, FuJiGongNeng, MiaoShu, BeiZhu, QiYong, GengXinShiJian)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 1, SYSDATETIME())
    """, (row['gongneng'], row['gongneng'], row['mingcheng'], row['yonghu'], row['bumen'],
          row['fujigongneng'], row['miaoshu'], row['beizhu']))


if __name__ == '__main__':
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        for rule in INNOVATION_REWARD_RULES:
            insert_missing_rule(cursor, rule)
        db.commit()
    print('已检查新年兑换和奖品管理权限。')
