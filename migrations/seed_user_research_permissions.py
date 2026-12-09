"""Create only the two research grants; preserve any existing administrator policy."""
import pytds

from secret_settings import sql_server_config


def seed_permissions():
    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        for key, title, parent, description in [
            ("user_research", "用研智能体", "ai_dept", "用研智能体试运行，带原文出处的需求分析"),
            ("user_research_manage", "用研资料管理", "user_research", "同步、导入和移除研究资料"),
        ]:
            cursor.execute("""IF NOT EXISTS (SELECT 1 FROM dbo.quanxian WHERE GongNeng=%s)
                INSERT INTO dbo.quanxian (GongNeng,YongHu,BuMen,FuJiGongNeng,MingCheng,MiaoShu,QiYong,GengXinShiJian)
                VALUES (%s,N'',N'AI部',%s,%s,%s,1,SYSDATETIME())""", (key, key, parent, title, description))
        connection.commit()


if __name__ == "__main__":
    seed_permissions()
    print("用研智能体权限已初始化；保留已有授权设置。")
