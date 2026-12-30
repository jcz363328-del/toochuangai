"""Upgrade the default research management grant without changing custom or disabled grants."""
import pytds

from secret_settings import sql_server_config


MANAGEMENT_DEPARTMENTS = "AI部；流程与AI部；用户体验与运营部"


def seed_private_columns(cursor):
    """Register an empty individual grant. Never grant by name or replace existing decisions."""
    cursor.execute("""
        IF NOT EXISTS (SELECT 1 FROM dbo.quanxian WITH (UPDLOCK, HOLDLOCK)
                       WHERE GongNeng=N'user_research_private_columns')
            INSERT INTO dbo.quanxian
                (GongNeng, YongHu, BuMen, FuJiGongNeng, MingCheng, MiaoShu, QiYong, GengXinShiJian, BeiZhu)
            VALUES (N'user_research_private_columns', N'', N'', N'', N'用研用户保密列只读',
                    N'仅限按飞书账号单独授权，在用户管理中查看当前保密字段及联系方式，不含其他经办权限。',
                    1, SYSDATETIME(), N'图创AI')
    """)


def seed_permissions():
    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        for key, title, parent, description, departments in [
            ("user_research", "用研智能体", "ai_dept", "用研智能体试运行，带原文出处的需求分析", "AI部"),
            ("user_research_manage", "用研资料管理", "user_research", "管理研究资料、导出和资料权限", MANAGEMENT_DEPARTMENTS),
        ]:
            cursor.execute("""IF NOT EXISTS (SELECT 1 FROM dbo.quanxian WHERE GongNeng=%s)
                INSERT INTO dbo.quanxian (GongNeng,YongHu,BuMen,FuJiGongNeng,MingCheng,MiaoShu,QiYong,GengXinShiJian)
                VALUES (%s,N'',%s,%s,%s,%s,1,SYSDATETIME())""", (key, key, departments, parent, title, description))
        # Only upgrade the original department list. Keep custom grants and disabled rows intact.
        cursor.execute("""UPDATE dbo.quanxian SET BuMen=%s, GengXinShiJian=SYSDATETIME()
            WHERE GongNeng=N'user_research_manage' AND LTRIM(RTRIM(BuMen)) IN (N'AI部',N'AI部；流程与AI部')
              AND NULLIF(LTRIM(RTRIM(YongHu)),N'') IS NULL
              AND (QiYong=1 OR QiYong IS NULL)""", (MANAGEMENT_DEPARTMENTS,))
        if cursor.rowcount > 1:
            raise RuntimeError("存在重复的用研管理权限记录，已取消更新。")
        seed_private_columns(cursor)
        connection.commit()


if __name__ == "__main__":
    seed_permissions()
    print("已核对用户体验与运营部和流程与AI部的用研管理权限。")
