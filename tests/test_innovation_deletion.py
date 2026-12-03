"""Deletion regressions; SQL integration uses only connection-local temp tables.

Run the SQL tests explicitly with INNOVATION_DELETE_SQL_TEST=1.
"""

import os
import re
import unittest
from unittest.mock import patch, Mock

from flask import Flask, jsonify, request
from innovation import deletion
from innovation.home_snapshots import EXTENSION, invalidate_snapshots
from Department.流程与AI部 import innovation_admin_routes as admin


class DeleteRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)

    def test_old_proposal_request_remains_compatible(self):
        with self.app.test_request_context('/', json={'project_id': '2988'}), patch.object(admin, 'delete_innovation', return_value={'proposal_count': 1}) as delete:
            response = admin.api_ai_delete_innovation_project(jsonify=jsonify, request=request)
            self.assertTrue(response.json['success'])
            delete.assert_called_once_with('proposal', '2988', special_number=True, expected_proposal_ids=None)

    def test_special_preview_and_delete_preserve_confirmed_identity(self):
        with self.app.test_request_context('/?project_id=003&target_type=special'), patch.object(admin, 'preview_deletion', return_value={'target_id': 42, 'proposal_count': 3}) as preview:
            self.assertEqual(admin.api_ai_innovation_project_preview(jsonify=jsonify, request=request).json['data']['target_id'], 42)
            preview.assert_called_once_with('special', '003', special_number=True)
        data = {'project_id': '003', 'target_type': 'special', 'target_id': 42, 'proposal_ids': [1, 2, 3]}
        with self.app.test_request_context('/', json=data), patch.object(admin, 'delete_innovation', return_value={'proposal_count': 3}) as delete:
            self.assertTrue(admin.api_ai_delete_innovation_project(jsonify=jsonify, request=request).json['success'])
            delete.assert_called_once_with('special', 42, special_number=False, expected_proposal_ids=[1, 2, 3])

    def test_invalid_and_missing_targets_return_errors(self):
        for error, status in [(ValueError('changed'), 400), (LookupError('missing'), 404), (RuntimeError('failed'), 500)]:
            with self.subTest(status=status), self.app.test_request_context('/', json={'project_id': '3'}), patch.object(admin, 'delete_innovation', side_effect=error):
                self.assertEqual(admin.api_ai_delete_innovation_project(jsonify=jsonify, request=request)[1], status)

    def test_invalid_identifier_never_opens_connection(self):
        for kind, value in [('other', 1), ('proposal', '1 OR 1=1'), ('special', -1), ('special', 0), ('proposal', '9999999999999999999')]:
            with self.subTest(value=value), patch.object(deletion, '_connect') as connect:
                with self.assertRaises(ValueError):
                    deletion.delete_innovation(kind, value)
                connect.assert_not_called()

    def test_invalidation_prevents_inflight_snapshot_repopulation(self):
        import sys
        from datetime import datetime
        from types import SimpleNamespace
        from innovation.home_snapshots import warm_snapshots, SHANGHAI
        def handler():
            invalidate_snapshots()
            return jsonify(success=True)
        fake_web = SimpleNamespace(get_dashboard_data=handler, get_statistics=handler)
        self.app.extensions[EXTENSION] = {'old': True}
        with patch.dict(sys.modules, {'innovation.web_app': fake_web}):
            warm_snapshots(self.app, datetime.now(SHANGHAI))
        self.assertNotIn(EXTENSION, self.app.extensions)


# Every dbo table accessed by the service is replaced with a temporary table.
# Unknown tables abort before SQL is sent, so this harness cannot delete real data.
SCHEMA = {
    'chuangxin_zhuanxiang': 'zhuanxiang_id bigint PRIMARY KEY, zhuanxiang_bianhao nvarchar(50), biaoti nvarchar(200), nanti_miaoshu nvarchar(max), zhuangtai varchar(20)',
    'chuangxin_tibao1': '编号 int PRIMARY KEY, 标题 nvarchar(200), 内容 nvarchar(max), zhuanxiang_id bigint, zhuanxiang_fafang_jifen int',
    'chuangxin_liuzhuan1': '项目编号 int, 分数 int',
    'chuangxin_dianzan': '编号 int',
    'chuangxin_shoucang': 'bianhao nvarchar(50)',
    'chuangxin_fuzeren': 'BianHao nvarchar(50)',
    'ChuangXinXing': 'TiAnBianHao nvarchar(50)',
    'InnovationInitiatorDepartments': 'proposal_id int',
    'chuangxin_xiangliang': 'bianhao nvarchar(50), ' + ', '.join(f'xiangsi{i}_bianhao nvarchar(50), xiangsi{i}_fenshu float' for i in range(1, 4)) + ', xiangsi_top3_json nvarchar(max), xiangsi_gengxin_shijian datetime2',
}


class TempCursor:
    def __init__(self, conn):
        self.conn = conn
        self.cursor = conn.real.cursor()
        self.schema_rows = None

    def execute(self, sql, params=None):
        self.schema_rows = None
        if 'FROM INFORMATION_SCHEMA.COLUMNS' in sql:
            self.schema_rows = [(t, part.strip().split()[0]) for t, fields in SCHEMA.items() for part in fields.split(',')]
            return
        def replace(match):
            table = match.group(1) or match.group(2)
            if table not in SCHEMA:
                raise AssertionError('Unsafe table: ' + table)
            return '#audit_' + table
        sql = re.sub(r'dbo\.(?:\[([^]]+)\]|([A-Za-z_][A-Za-z_0-9]*))', replace, sql)
        if re.search(r'\bdbo\s*\.', sql, re.I):
            raise AssertionError('Unmapped table')
        if self.conn.fail_at and self.conn.fail_at in sql:
            raise RuntimeError('Injected mid-delete failure')
        self.cursor.execute(sql, params)

    def executemany(self, sql, params):
        assert sql.startswith('INSERT INTO #delete_proposals ')
        self.cursor.executemany(sql, params)

    def fetchall(self):
        return self.schema_rows if self.schema_rows is not None else self.cursor.fetchall()

    def fetchone(self):
        return self.cursor.fetchone()


class TempConnection:
    def __init__(self, real):
        self.real = real
        self.fail_at = None
        self.commits = 0

    def cursor(self):
        return TempCursor(self)

    def commit(self):
        self.real.commit()
        self.commits += 1

    def rollback(self):
        self.real.rollback()

    def close(self):
        pass  # The test owns this connection and inspects the result before closing.


@unittest.skipUnless(os.environ.get('INNOVATION_DELETE_SQL_TEST') == '1', 'Explicit opt-in required for temporary-table SQL tests')
class SqlDeletionTests(unittest.TestCase):
    def setUp(self):
        self.real = deletion._connect()
        self.addCleanup(self.real.close)
        cur = self.real.cursor()
        for table, fields in SCHEMA.items():
            cur.execute(f'CREATE TABLE #audit_{table} ({fields})')
        cur.execute("INSERT INTO #audit_chuangxin_zhuanxiang VALUES (42,N'003',N'已删除测试专项',N'测试','yishanchu'),(43,N'004',N'保留专项',N'保留','yifabu'),(44,N'005',N'空专项',N'空','caogao')")
        cur.execute("INSERT INTO #audit_chuangxin_tibao1 VALUES (101,N'测试一',N'内容',42,20),(102,N'测试二',N'内容',42,0),(103,N'保留',N'内容',43,30)")
        cur.execute('INSERT INTO #audit_chuangxin_liuzhuan1 VALUES (101,20),(102,10),(103,30)')
        for table, column in [('chuangxin_dianzan','编号'),('chuangxin_shoucang','bianhao'),('chuangxin_fuzeren','BianHao'),('ChuangXinXing','TiAnBianHao'),('InnovationInitiatorDepartments','proposal_id')]:
            cur.execute(f'INSERT INTO #audit_{table} ({column}) VALUES (101),(102),(103)')
        cur.execute("INSERT INTO #audit_chuangxin_xiangliang (bianhao,xiangsi1_bianhao,xiangsi1_fenshu,xiangsi_top3_json) VALUES ('101','103',0.8,'[]'),('102','103',0.9,'[]'),('103','101',0.8,'[]')")
        self.real.commit()
        self.conn = TempConnection(self.real)
        self.patch = patch.object(deletion, '_connect', return_value=self.conn)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.app = Flask(__name__)

    def rows(self, table, fields):
        cur = self.real.cursor()
        cur.execute(f'SELECT {fields} FROM #audit_{table}')
        return cur.fetchall()

    def test_delete_old_soft_deleted_special_and_related_records(self):
        preview = deletion.preview_deletion('special', '003', special_number=True)
        self.assertEqual(preview['target_id'], 42)
        self.assertTrue(preview['already_deleted'])
        self.assertEqual(preview['proposal_ids'], [101, 102])
        with self.app.app_context():
            self.app.extensions[EXTENSION] = {'old': True}
            deletion.delete_innovation('special', 42, expected_proposal_ids=[101, 102])
            self.assertNotIn(EXTENSION, self.app.extensions)
        self.assertEqual(self.rows('chuangxin_tibao1', '编号,zhuanxiang_fafang_jifen'), [(103,30)])
        self.assertEqual(self.rows('chuangxin_liuzhuan1', '项目编号,分数'), [(103,30)])
        self.assertEqual(set(self.rows('chuangxin_zhuanxiang', 'zhuanxiang_id')), {(43,),(44,)})
        for table, column in [('chuangxin_dianzan','编号'),('chuangxin_shoucang','bianhao'),('chuangxin_fuzeren','BianHao'),('ChuangXinXing','TiAnBianHao'),('InnovationInitiatorDepartments','proposal_id')]:
            self.assertEqual([int(row[0]) for row in self.rows(table,column)], [103])
        self.assertEqual(self.rows('chuangxin_xiangliang', 'bianhao,xiangsi1_bianhao,xiangsi_top3_json'), [('103',None,None)])
        self.assertEqual(self.conn.commits, 1)

    def test_single_proposal_retains_siblings_and_special(self):
        deletion.delete_innovation('proposal', 101)
        self.assertEqual(set(self.rows('chuangxin_tibao1', '编号')), {(102,),(103,)})
        self.assertEqual(len(self.rows('chuangxin_zhuanxiang', 'zhuanxiang_id')), 3)

    def test_failure_rolls_back_related_deletes_and_keeps_snapshot(self):
        self.conn.fail_at = 'DELETE FROM #audit_chuangxin_tibao1'
        with self.app.app_context():
            self.app.extensions[EXTENSION] = {'old': True}
            with self.assertRaises(RuntimeError):
                deletion.delete_innovation('special', 42)
            self.assertEqual(self.app.extensions[EXTENSION], {'old': True})
        self.assertEqual(len(self.rows('chuangxin_liuzhuan1', '项目编号')), 3)
        self.assertEqual(len(self.rows('chuangxin_shoucang', 'bianhao')), 3)
        self.assertEqual(len(self.rows('chuangxin_tibao1', '编号')), 3)
        self.assertEqual(self.conn.commits, 0)

    def test_empty_special(self):
        self.assertEqual(deletion.delete_innovation('special',44)['proposal_count'],0)
        self.assertEqual(len(self.rows('chuangxin_tibao1','编号')),3)

    def test_changed_preview_and_missing_target_leave_data_untouched(self):
        with self.assertRaises(ValueError):
            deletion.delete_innovation('special',42,expected_proposal_ids=[101])
        with self.assertRaises(LookupError):
            deletion.delete_innovation('proposal',999)
        self.assertEqual(len(self.rows('chuangxin_tibao1','编号')),3)
        self.assertEqual(self.conn.commits,0)
