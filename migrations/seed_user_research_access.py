"""Bind the requested people and classify sources before widening the research entry permission.

Run after deploying the server-side project policy. No Feishu documents are edited.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json

import pytds

from secret_settings import relocate_storage_path, sql_server_config
from department_permissions import permission_manager
from Department.流程与AI部.research_knowledge import KnowledgeStore
from Department.流程与AI部.research_access import ResearchAccess, DEFAULT_PEOPLE
from Department.流程与AI部.research_feishu import FeishuResearchReader


def seed(*, open_entry=False):
    knowledge = KnowledgeStore(relocate_storage_path('D:/tuchuangai/user-research/knowledge.sqlite3'))
    policy = ResearchAccess(knowledge)
    with knowledge.connect() as db:
        seeded = db.execute("SELECT 1 FROM research_access_settings WHERE key='people_seeded'").fetchone()
    if not seeded:
        bindings = []
        with pytds.connect(**sql_server_config()) as db:
            cursor = db.cursor()
            for name, group in DEFAULT_PEOPLE.items():
                cursor.execute("""SELECT DISTINCT LTRIM(RTRIM(FeiShu_ID)) FROM dbo.feishu_id
                    WHERE LTRIM(RTRIM(YONGHU))=%s AND LEFT(LTRIM(FeiShu_ID),3) IN (N'ou_',N'ou-')""", (name,))
                matches = cursor.fetchall()
                if len(matches) != 1:
                    raise RuntimeError(f'{name} 未匹配到唯一账号，请在控制台确认后再初始化；未扩大入口权限。')
                bindings.append((name, group, matches[0][0]))
        existing = {rule['subject_key'] for rule in policy.rules() if rule['subject_type'] == 'user'}
        for name, group, user_id in bindings:
            if user_id not in existing:
                policy.set_rule('user', user_id, name, group, 'initial-policy')
        with knowledge.connect() as db:
            db.execute("INSERT OR IGNORE INTO research_access_settings VALUES ('people_seeded','1')")

    def token():
        with contextlib.redirect_stdout(io.StringIO()):
            return permission_manager.get_access_token()

    entries = FeishuResearchReader(token).catalog()
    policy.sync_groups(entries, 'initial-directory-policy')
    if open_entry:
        with pytds.connect(**sql_server_config()) as db:
            cursor = db.cursor()
            cursor.execute("""UPDATE dbo.quanxian SET BuMen=N'all',FuJiGongNeng=N'',QiYong=1,
                MiaoShu=N'按 LKK、TK、普通项目组权限查看、检索研究资料',GengXinShiJian=SYSDATETIME()
                WHERE GongNeng='user_research'""")
            if cursor.rowcount != 1:
                raise RuntimeError('用研入口权限未初始化，请先运行 seed_user_research_permissions。')
            db.commit()
    groups = policy.source_groups()
    summary = {group: sum(item['group'] == group for item in groups.values()) for group in ('LKK', 'TK', 'COMMON', 'UNCLASSIFIED')}
    print(json.dumps({'rules': len(policy.rules()), 'source_groups': summary, 'entry_opened': open_entry}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--open-entry', action='store_true', help='在项目组权限后端已部署后，开放用研入口给所有登录用户')
    seed(open_entry=parser.parse_args().open_entry)
