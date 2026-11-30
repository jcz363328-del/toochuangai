"""Migrate historical innovation departments. Roll back unless --apply is supplied."""

import argparse
import importlib.util
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytds
import requests

from innovation.config import DEPARTMENTS, RENAMED_DEPARTMENTS
from innovation.grouped_todos import ARCHIVED_FLOW, GROUP_PENDING, active_flow_predicate
from secret_settings import sql_server_config


RECEIVER_MAPPING = {
    **RENAMED_DEPARTMENTS,
    **dict.fromkeys(('运营一部', '运营二部', '运营三部', '运营六部', '运营七部', '运营'), '亚马逊运营部'),
    '财务部': '财经管理部',
    **dict.fromkeys(('采购部', '仓储部', '仓库', '质检'), '供应链中心'),
    **dict.fromkeys(('技术部', '视觉设计部', '摄影部'), '品牌中心'),
    **dict.fromkeys(('研发部', '研发'), '睫毛品类事业部'),
    'TK项目': '内容生产工厂',
}


def load_people():
    root = Path(__file__).resolve().parents[1]
    script = root / 'scripts' / '导出飞书配置' / 'sync_feishu_jiagou.py'
    spec = importlib.util.spec_from_file_location('innovation_feishu_org_sync', script)
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    by_id, by_name = defaultdict(set), defaultdict(set)
    with requests.Session() as session:
        token = sync._get_tenant_access_token(session)
        roots = {
            item['name']: item['open_department_id']
            for item in sync._list_department_children(session, token, '0', 'department_id')
            if item.get('open_department_id')
        }
        missing = set(DEPARTMENTS) - roots.keys()
        if missing:
            raise RuntimeError(f'飞书未返回部门：{sorted(missing)}')
    def department_people(name):
        people = []
        with requests.Session() as session:
            pending, seen = [roots[name]], set()
            while pending:
                department_id = pending.pop()
                if department_id in seen:
                    continue
                seen.add(department_id)
                for person in sync._list_department_users(session, token, department_id):
                    people.append((person['飞书用户OpenId'], person['姓名'].strip()))
                pending.extend(
                    item['open_department_id']
                    for item in sync._list_department_children(session, token, department_id, 'open_department_id')
                    if item.get('open_department_id') and not (item.get('status') or {}).get('is_deleted')
                )
        return name, people

    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, people in pool.map(department_people, DEPARTMENTS):
            for user_id, person_name in people:
                by_id[user_id].add(name)
                by_name[person_name].add(user_id)
    return by_id, by_name


def person_department(by_id, by_name, name, user_id):
    name, user_id = str(name or '').strip(), str(user_id or '').strip()
    ids = {user_id} if user_id.startswith('ou_') else by_name.get(name, set())
    if len(ids) == 1:
        departments = by_id.get(next(iter(ids)), set())
        if len(departments) == 1:
            return next(iter(departments))


def migrate(cursor, by_id, by_name):
    cursor.execute("SELECT OBJECT_DEFINITION(OBJECT_ID(N'dbo.v_QuanYuanChuangXin'))")
    definition = cursor.fetchone()[0]
    if not definition or 'ISNULL(bumen,' not in definition or 'cn on tb.发起人=cn.UName' not in definition:
        raise RuntimeError('创新统计视图定义与迁移预期不同，或已迁移')
    cursor.execute("""
        CREATE TABLE dbo.InnovationInitiatorDepartments (
            proposal_id int NOT NULL PRIMARY KEY,
            department nvarchar(100) NOT NULL
        );
        CREATE TABLE dbo.InnovationDepartmentMigrationHistory (
            record_type varchar(12) NOT NULL,
            row_id int NOT NULL,
            old_receiver nvarchar(100) NULL,
            old_publisher_department nvarchar(100) NULL,
            archived_flow bit NOT NULL DEFAULT 0,
            PRIMARY KEY (record_type, row_id)
        );
        CREATE TABLE #receiver_map (
            old_name nvarchar(100) COLLATE DATABASE_DEFAULT PRIMARY KEY,
            new_name nvarchar(100) COLLATE DATABASE_DEFAULT NOT NULL
        );
    """)
    cursor.executemany('INSERT INTO #receiver_map VALUES (%s,%s)', list(RECEIVER_MAPPING.items()))
    cursor.execute('SELECT 编号,发起人,tijiao_user_id FROM dbo.ChuangXin_TiBao1')
    proposals = [
        (row_id, department) for row_id, name, user_id in cursor.fetchall()
        if (department := person_department(by_id, by_name, name, user_id))
    ]
    if proposals:
        cursor.executemany('INSERT INTO dbo.InnovationInitiatorDepartments VALUES (%s,%s)', proposals)
    cursor.execute('SELECT zhuanxiang_id, fabu_user_name, fabu_user_id, fabu_bumen FROM dbo.chuangxin_zhuanxiang')
    publisher_updates = [
        (row_id, department) for row_id, name, user_id, old_department in cursor.fetchall()
        if (department := person_department(by_id, by_name, name, user_id)) and department != old_department
    ]
    cursor.execute('CREATE TABLE #publishers (row_id int PRIMARY KEY, department nvarchar(100) NOT NULL)')
    if publisher_updates:
        cursor.executemany('INSERT INTO #publishers VALUES (%s,%s)', publisher_updates)

    cursor.execute(f"""
        SET NOCOUNT ON;
        SELECT 流转ID,状态,分数,委员会打分,处理备注
        INTO #original_flow_values
        FROM dbo.ChuangXin_LiuZhuan1 WITH (UPDLOCK,HOLDLOCK);

        SELECT f.流转ID, m.new_name
        INTO #flow_updates
        FROM dbo.ChuangXin_LiuZhuan1 f WITH (UPDLOCK,HOLDLOCK)
        JOIN #receiver_map m
          ON m.old_name = LTRIM(RTRIM(REPLACE(REPLACE(REPLACE(f.承接人,NCHAR(13),N''),NCHAR(10),N''),NCHAR(9),N'')));

        INSERT INTO dbo.InnovationDepartmentMigrationHistory (record_type,row_id,old_receiver)
        SELECT 'flow',f.流转ID,f.承接人
        FROM dbo.ChuangXin_LiuZhuan1 f JOIN #flow_updates u ON u.流转ID=f.流转ID;

        UPDATE f SET 承接人=u.new_name
        FROM dbo.ChuangXin_LiuZhuan1 f JOIN #flow_updates u ON u.流转ID=f.流转ID;

        SELECT f.项目编号,f.承接人,MIN(f.流转时间) AS earliest
        INTO #duplicates
        FROM dbo.ChuangXin_LiuZhuan1 f
        LEFT JOIN #flow_updates u ON u.流转ID=f.流转ID
        WHERE ISNULL(LTRIM(RTRIM(f.状态)),N'') IN (N'待承接',N'')
        GROUP BY f.项目编号,f.承接人
        HAVING COUNT(*)>1 AND COUNT(u.流转ID)>0;

        IF EXISTS (
            SELECT 1 FROM dbo.ChuangXin_LiuZhuan1 f
            JOIN #duplicates d ON d.项目编号=f.项目编号 AND d.承接人=f.承接人
            WHERE ISNULL(LTRIM(RTRIM(f.状态)),N'') IN (N'待承接',N'')
              AND f.liuzhuan_leixing IS NOT NULL
        ) THROW 51043,N'重复待办包含已有流转类型，迁移已停止',1;

        UPDATE h SET archived_flow=1
        FROM dbo.InnovationDepartmentMigrationHistory h
        JOIN dbo.ChuangXin_LiuZhuan1 f ON h.record_type='flow' AND h.row_id=f.流转ID
        JOIN #duplicates d ON d.项目编号=f.项目编号 AND d.承接人=f.承接人
        WHERE ISNULL(LTRIM(RTRIM(f.状态)),N'') IN (N'待承接',N'');

        INSERT INTO dbo.InnovationDepartmentMigrationHistory (record_type,row_id,old_receiver,archived_flow)
        SELECT 'flow',f.流转ID,f.承接人,1
        FROM dbo.ChuangXin_LiuZhuan1 f
        JOIN #duplicates d ON d.项目编号=f.项目编号 AND d.承接人=f.承接人
        LEFT JOIN #flow_updates u ON u.流转ID=f.流转ID
        WHERE u.流转ID IS NULL AND ISNULL(LTRIM(RTRIM(f.状态)),N'') IN (N'待承接',N'');

        UPDATE f SET liuzhuan_leixing='{ARCHIVED_FLOW}'
        FROM dbo.ChuangXin_LiuZhuan1 f
        JOIN dbo.InnovationDepartmentMigrationHistory h ON h.record_type='flow' AND h.row_id=f.流转ID
        WHERE h.archived_flow=1;

        INSERT INTO dbo.ChuangXin_LiuZhuan1
            (项目编号, 发起人, 承接人, 流转次数, 流转时间, 状态, liuzhuan_leixing)
        SELECT d.项目编号,p.发起人,d.承接人,
            seq.last_flow+ROW_NUMBER() OVER(PARTITION BY d.项目编号 ORDER BY d.承接人),
            d.earliest,N'待承接','{GROUP_PENDING}'
        FROM #duplicates d
        JOIN dbo.ChuangXin_TiBao1 p ON p.编号=d.项目编号
        CROSS APPLY (SELECT MAX(f.流转次数) AS last_flow FROM dbo.ChuangXin_LiuZhuan1 f WHERE f.项目编号=d.项目编号) seq;

        IF @@ROWCOUNT<>(SELECT COUNT(*) FROM #duplicates)
            THROW 51044,N'合并待办数量与预演不一致',1;

        IF EXISTS (
            SELECT 流转ID,状态,分数,委员会打分,处理备注 FROM #original_flow_values
            EXCEPT
            SELECT 流转ID,状态,分数,委员会打分,处理备注 FROM dbo.ChuangXin_LiuZhuan1
        ) THROW 51045,N'历史流转状态、评分或备注发生变化',1;

        IF EXISTS (
            SELECT d.项目编号,d.承接人
            FROM #duplicates d JOIN dbo.ChuangXin_LiuZhuan1 f
                ON f.项目编号=d.项目编号 AND f.承接人=d.承接人
            WHERE ISNULL(LTRIM(RTRIM(f.状态)),N'') IN (N'待承接',N'')
                AND {active_flow_predicate('f')}
            GROUP BY d.项目编号,d.承接人
            HAVING COUNT(*)<>1
        ) THROW 51046,N'合并后仍存在多条待办',1;

        INSERT INTO dbo.InnovationDepartmentMigrationHistory (record_type,row_id,old_receiver,old_publisher_department)
        SELECT 'special',s.zhuanxiang_id,s.chengjie_bumen,s.fabu_bumen
        FROM dbo.chuangxin_zhuanxiang s
        LEFT JOIN #receiver_map m ON m.old_name=s.chengjie_bumen
        LEFT JOIN #publishers p ON p.row_id=s.zhuanxiang_id
        WHERE m.new_name IS NOT NULL OR p.row_id IS NOT NULL;

        UPDATE s SET chengjie_bumen=COALESCE(m.new_name,s.chengjie_bumen),
                     fabu_bumen=COALESCE(p.department,s.fabu_bumen)
        FROM dbo.chuangxin_zhuanxiang s
        LEFT JOIN #receiver_map m ON m.old_name=s.chengjie_bumen
        LEFT JOIN #publishers p ON p.row_id=s.zhuanxiang_id
        WHERE m.new_name IS NOT NULL OR p.row_id IS NOT NULL;

        SELECT (SELECT COUNT(*) FROM #flow_updates), (SELECT COUNT(*) FROM #duplicates);
    """)
    while cursor.description is None:
        if not cursor.nextset():
            raise RuntimeError('迁移未返回核对结果')
    counts = cursor.fetchone()
    definition = re.sub(r'\bCREATE\s+VIEW\b', 'ALTER VIEW', definition, count=1, flags=re.I)
    definition = definition.replace('ISNULL(bumen,', 'COALESCE(ini.department,bumen,', 1)
    definition = definition.replace('from ChuangXin_TiBao1 tb',
        'from ChuangXin_TiBao1 tb LEFT JOIN dbo.InnovationInitiatorDepartments ini ON ini.proposal_id=tb.编号', 1)
    definition = definition.replace('cn on tb.发起人=cn.UName',
        'cn on tb.发起人=cn.UName AND ini.proposal_id IS NULL', 1)
    cursor.execute(definition)
    cursor.execute("""SELECT COUNT(*) FROM dbo.InnovationInitiatorDepartments i
        JOIN dbo.v_QuanYuanChuangXin v ON v.编号=i.proposal_id AND v.部门=i.department""")
    if cursor.fetchone()[0] != len(proposals):
        raise RuntimeError('创新统计视图发起人部门校验失败')
    return dict(flows=counts[0], groups=counts[1], initiators=len(proposals), special_publishers=len(publisher_updates))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    by_id, by_name = load_people()
    with pytds.connect(**sql_server_config(), login_timeout=6, timeout=25) as connection:
        try:
            result = migrate(connection.cursor(), by_id, by_name)
            if args.apply:
                connection.commit()
            else:
                connection.rollback()
            print('applied' if args.apply else 'rolled back', result)
        except Exception:
            connection.rollback()
            raise


if __name__ == '__main__':
    main()
