"""Seed research permissions and recognize the renamed AI department on the legacy grant."""
import pytds

from secret_settings import sql_server_config


MANAGEMENT_DEPARTMENTS = "AI部；流程与AI部"


def seed_permissions():
    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        for key, title, parent, description, departments in [
            ("user_research", "用研智能体", "ai_dept", "用研智能体试运行，带原文出处的需求分析", "AI部"),
            ("user_research_manage", "用研资料管理", "user_research", "同步、导入和移除研究资料", MANAGEMENT_DEPARTMENTS),
        ]:
            cursor.execute("""IF NOT EXISTS (SELECT 1 FROM dbo.quanxian WHERE GongNeng=%s)
                INSERT INTO dbo.quanxian (GongNeng,YongHu,BuMen,FuJiGongNeng,MingCheng,MiaoShu,QiYong,GengXinShiJian)
                VALUES (%s,N'',%s,%s,%s,%s,1,SYSDATETIME())""", (key, key, departments, parent, title, description))
        # Only upgrade the original department list. Keep custom grants and disabled rows intact.
        cursor.execute("""UPDATE dbo.quanxian SET BuMen=%s, GengXinShiJian=SYSDATETIME()
            WHERE GongNeng=N'user_research_manage' AND LTRIM(RTRIM(BuMen))=N'AI部'
              AND (QiYong=1 OR QiYong IS NULL)""", (MANAGEMENT_DEPARTMENTS,))
        if cursor.rowcount > 1:
            raise RuntimeError("存在重复的用研管理权限记录，已取消更新。")
        connection.commit()


if __name__ == "__main__":
    seed_permissions()
    print("已检查用研权限及流程与AI部的部门更名。")
