"""Permission maintenance tests with a mocked SQL Server connection."""

import unittest
from unittest.mock import patch

from flask import session

from core.permissions import portal_records as records
from core.permissions.portal_management import ManagementError, _version


class PortalRecordTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch.object(records.pytds, 'connect'))
        self.db = self.connect.return_value
        self.cursor = self.db.cursor.return_value

    def run_action(self, section, action, **data):
        return records.execute(section, dict(action=action, **data))

    def test_new_endpoints_require_admin_real_identity_and_token(self):
        import app as site
        with (patch.object(site.permission_manager, 'check_user_permission') as check,
              patch.object(records, 'execute', return_value={'rows': []}) as execute):
            def call(section, token='', simulated=False):
                with site.app.test_request_context('/api/admin/portal_records/' + section, method='POST',
                                                   json={'action': 'list'}, headers={'X-Permission-CSRF': token}):
                    session.update(feishu_user_id='ou_test', permission_csrf='fixture')
                    if simulated:
                        session['permission_debug_user_open_id'] = 'ou_debug'
                    return site.app.make_response(site.portal_records(section))

            for key in ('shops', 'arrivals', 'computers', 'parameters'):
                check.return_value = (False, '未授权')
                self.assertEqual(call(key, 'fixture').status_code, 403)
                check.assert_called_with('ou_test', 'admin_functions')
                check.return_value = (True, '')
                self.assertEqual(call(key).status_code, 403)
                self.assertEqual(call(key, 'fixture', simulated=True).status_code, 403)
                execute.assert_not_called()
            response = call('shops', 'fixture')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertTrue(response.get_json()['success'])
            execute.assert_called_once_with('shops', {'action': 'list'})

    def test_queries_use_exact_operator_or_store_including_zero(self):
        self.cursor.fetchall.return_value = [(3, 0, '张三', 1)]
        self.assertIsNone(self.run_action('shops', 'list')['version'])
        by_store = self.run_action('shops', 'list', shop='0')
        self.assertEqual(self.cursor.execute.call_args.args[1], (0,))
        self.assertEqual(by_store['rows'][0], dict(shop=0, operator='张三', kind=1))
        self.assertTrue(self.run_action('shops', 'list', operator=' 张三 ')['version'])
        self.assertEqual(self.cursor.execute.call_args.args[1], ('张三',))
        self.db.commit.assert_not_called()

    def test_arrivals_list_is_scoped_and_filterable_by_shop_or_recipient(self):
        row = (0, '陈小乐', False)
        self.cursor.fetchall.return_value = [row]
        for criteria, params in [({}, ()), ({'shop': '0'}, (0,)), ({'name': ' 陈小乐 '}, ('陈小乐',))]:
            result, = self.run_action('arrivals', 'list', **criteria)['rows']
            self.assertEqual(result, dict(shop=0, name='陈小乐', enabled=False, version=_version(row)))
            sql, *args = self.cursor.execute.call_args.args
            self.assertIn("FROM dbo.DianPuTongZhiRen WHERE TongZhiLeiXing=N'到货通知'", sql)
            self.assertEqual(args[0] if args else (), params)
        self.db.commit.assert_not_called()

    def test_add_arrival_uses_supplied_shop_and_name_and_reactivates_without_duplicates(self):
        key = (73, "O'Neil")
        self.cursor.fetchone.side_effect = [None, (*key, False), (*key, True)]
        for changed in (True, True, False):
            result = self.run_action('arrivals', 'add', shop='73', name=" O'Neil ", enabled=False, kind='其他通知')
            self.assertEqual(result, dict(shop=73, name=key[1], changed=changed))
        queries = [call.args for call in self.cursor.execute.call_args_list]
        self.assertEqual(len(queries), 5)
        for sql, params in queries:
            self.assertIn("N'到货通知'", sql)
            self.assertNotIn(key[1], sql)
            self.assertEqual(params, key)
            if sql.startswith('SELECT'):
                self.assertIn('UPDLOCK, HOLDLOCK', sql)
        self.assertIn('INSERT INTO dbo.DianPuTongZhiRen (Dian, TongZhiLeiXing, UName, QiYong)', queries[1][0])
        self.assertIn("VALUES (%s, N'到货通知', %s, 1)", queries[1][0])
        self.assertIn('SET QiYong=1 WHERE', queries[3][0])
        self.assertEqual(self.db.commit.call_count, 3)

    def test_arrival_edit_checks_original_and_never_overwrites_another_recipient(self):
        row = (17, '陈乐', True)
        data = dict(original_shop=17, original_name='陈乐', version=_version(row),
                    shop='56', name='李华', enabled=False)
        self.cursor.fetchone.side_effect = [(17, '陈乐', False), row, (56, '李华', True), row, None]
        for message in ('其他管理员', '已有'):
            with self.assertRaisesRegex(ManagementError, message) as error:
                self.run_action('arrivals', 'update', **data)
            self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.db.rollback.call_count, 2)
        self.db.commit.assert_not_called()
        self.run_action('arrivals', 'update', **data)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('UPDATE dbo.DianPuTongZhiRen SET Dian=%s, UName=%s, QiYong=%s', sql)
        self.assertIn("WHERE TongZhiLeiXing=N'到货通知' AND Dian=%s AND UName=%s", sql)
        self.assertEqual(params, (56, '李华', False, 17, '陈乐'))
        self.db.commit.assert_called_once()

    def test_invalid_input_never_executes_a_mutation(self):
        values = dict(operator='王五', shops='0,1', kind=2)
        for changes in [{'shops': ''}, {'operator': ''}, {'operator': '超过五个字符'}, {'shops': '1,,2'},
                        {'kind': True}, {'kind': 3}, {'shops': '3,4.5'}, {'shops': '-1'},
                        {'shops': '1,2147483648'}, {'shops': '1,2; DROP TABLE x'}]:
            with self.subTest(changes=changes), self.assertRaises(ManagementError):
                self.run_action('shops', 'add', **{**values, **changes})
        for section, action, data in [
            ('other', 'list', {}), ('shops', [], {}), ('computers', 'delete', {'id': 0}),
            ('shops', 'list', {'operator': '张三', 'shop': 0}),
            ('arrivals', 'list', {'name': '李华', 'shop': 0}),
            ('arrivals', 'add', {'name': ' ', 'shop': 12}),
            ('arrivals', 'add', {'name': '张' * 51, 'shop': 12}),
            ('arrivals', 'add', {'name': '李华', 'shop': '-1'}),
            ('arrivals', 'add', {'name': '李华', 'shop': '1,2'}),
            ('arrivals', 'update', {'name': '李华', 'shop': 12, 'enabled': 'false'}),
            ('arrivals', 'delete', {'name': '李华', 'shop': 12}),
            ('computers', 'list', {'user': '张三', 'cnid': '12'}),
            ('computers', 'virtual', {'user': '张三', 'department': '运营部', 'left': '否'}),
            ('parameters', 'add', {'name': ' ', 'value': '', 'note': ''}),
        ]:
            with self.subTest(data=data), self.assertRaises(ManagementError):
                self.run_action(section, action, **data)
        self.cursor.execute.assert_not_called()
        self.db.commit.assert_not_called()

    def test_batch_add_and_delete_are_atomic_and_report_each_distinct_shop(self):
        self.cursor.fetchall.return_value = [(3,), (3,)]
        data = dict(operator="O'Ne", shops='3, 4，0  4', kind='1')
        added = self.run_action('shops', 'add', **data)
        self.assertIn('UPDLOCK, HOLDLOCK', self.cursor.execute.call_args_list[0].args[0])
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('INSERT INTO dbo.DianQuanXian', sql)
        self.assertNotIn(data['operator'], sql)
        self.assertEqual(params, ("O'Ne", 1, 4, 0))
        self.assertEqual([item['result'] for item in added['results']], ['已存在', '已添加', '已添加'])
        self.assertEqual(added['changed'], 2)
        self.db.commit.assert_called_once()
        deleted = self.run_action('shops', 'delete', **data)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('DELETE FROM dbo.DianQuanXian WHERE YunYing=%s AND LeiXing=%s', sql)
        self.assertEqual(params, ("O'Ne", 1, 3))
        self.assertEqual([item['result'] for item in deleted['results']], ['已删除 2 条', '未找到权限', '未找到权限'])

    def test_grants_all_distinct_combinations_once_and_skips_only_matching_permissions(self):
        self.cursor.fetchall.side_effect = [[(3,), (3,), (98,)], [(3,), (4,), (0,), (5,)], [], [(5,)]]
        result = self.run_action('shops', 'add', operators=['王五', ' 小李 ', '小李'], kinds=['2', 1, 2],
                                 shops=' 3  4 ,\t0\u300004，\n 5\n3\t5 ')
        self.assertEqual(result['shop_count'], 4)
        self.assertEqual(result['changed'], 10)
        self.assertEqual(result['groups'], [
            dict(operator='小李', kind=1, added=[4, 0, 5], existing=[3]),
            dict(operator='小李', kind=2, added=[], existing=[3, 4, 0, 5]),
            dict(operator='王五', kind=1, added=[3, 4, 0, 5], existing=[]),
            dict(operator='王五', kind=2, added=[3, 4, 0], existing=[5]),
        ])
        inserts = [call.args[1] for call in self.cursor.execute.call_args_list if 'INSERT' in call.args[0]]
        self.assertEqual(inserts, [('小李', 1, 4, 0, 5), ('王五', 1, 3, 4, 0, 5), ('王五', 2, 3, 4, 0)])
        self.db.commit.assert_called_once()

    def test_grants_validate_all_selections_before_writing(self):
        values = dict(operators=['小李'], kinds=[1], shops='2 26 59')
        for changes in [
            {'operators': []}, {'operators': '小李'}, {'operators': ['小李', ' ']},
            {'operators': ['小李', '超过五个字符']}, {'kinds': []}, {'kinds': '1'},
            {'kinds': [1, True]}, {'kinds': [1, 3]}, {'shops': '2, ，26'},
            {'shops': '2 x 26'}, {'shops': ' '.join(map(str, range(1001)))},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ManagementError):
                self.run_action('shops', 'add', **{**values, **changes})
        with self.assertRaises(ManagementError):
            self.run_action('shops', 'delete', **values)
        self.cursor.execute.assert_not_called()
        self.db.commit.assert_not_called()

    def test_failure_on_later_grant_rolls_back_the_whole_batch(self):
        self.cursor.fetchall.return_value = []
        self.cursor.execute.side_effect = [None, None, None, OSError('第二次写入失败')]
        with self.assertRaises(OSError):
            self.run_action('shops', 'add', operators=['小李', '王五'], kinds=[1, 2], shops='2 26 59')
        self.db.rollback.assert_called_once()
        self.db.commit.assert_not_called()

    def test_clear_requires_matching_name_and_latest_full_result(self):
        self.cursor.fetchall.return_value = [(4, 1, '小李', 1), (5, 1, '小李', 2)]
        version = self.run_action('shops', 'list', operator='小李')['version']
        for confirmation, supplied in [('小王', version), ('小李', 'stale')]:
            with self.assertRaises(ManagementError):
                self.run_action('shops', 'clear', operator='小李', confirm=confirmation, version=supplied)
        self.db.commit.assert_not_called()
        result = self.run_action('shops', 'clear', operator='小李', confirm='小李', version=version)
        self.assertEqual(result['deleted'], 2)
        self.assertEqual(self.cursor.execute.call_args.args, ('DELETE FROM dbo.DianQuanXian WHERE YunYing=%s', ('小李',)))

    def test_search_computers_multi_department_and_last_use(self):
        self.cursor.fetchall.return_value = [(42, 'PC_01', '小李', '123', None, '研发部', None, 'N')]
        self.run_action('computers', 'list', user='小%')
        self.assertIn('CHARINDEX', self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1], ('小%',))
        self.run_action('computers', 'list', multiple=True)
        self.assertIn('COUNT(DISTINCT BuMen)>1', self.cursor.execute.call_args.args[0])
        row, = self.run_action('computers', 'list', cnid='42')['rows']
        self.assertEqual(row['left'], 'N')
        self.assertEqual(row['id'], 42)
        self.cursor.fetchone.side_effect = [('PC_01',), ('2026-12-19 09:30:00',)]
        used = self.run_action('computers', 'last_used', id=42)
        self.assertIn('MAX([Time])', self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1], ('PC_01',))
        self.assertEqual(used['last_used'], '2026-12-19 09:30:00')
        self.db.commit.assert_not_called()

    def test_edit_computer_updates_six_fields_and_preserves_resignation_status(self):
        original = (42, 'PC', '小李', '123', '', '测试部', '', 'N')
        self.cursor.fetchone.return_value = original
        info = dict(id=42, version=_version(original))
        self.run_action('computers', 'update', **info, computer='PC2', user='小李',
                        serial='123', department='运营部', note="a'b", email='', left='Y')
        sql, params = self.cursor.execute.call_args.args
        self.assertNotIn('ShiFouLiZhi', sql)
        self.assertEqual(params, ('PC2', '小李', 'C123', "a'b", '运营部', '', 42))
        self.run_action('computers', 'delete', **info)
        self.assertEqual(self.cursor.execute.call_args.args, ('DELETE FROM dbo.ComputerName WHERE CNID=%s', (42,)))

    def test_virtual_registration_blocks_existing_user_and_confirms_new_department(self):
        values = dict(user='小李', department='新部门', left='N')
        self.cursor.fetchone.side_effect = [(4,), None, None, None, None, (100,)]
        with self.assertRaisesRegex(ManagementError, '已有登记'):
            self.run_action('computers', 'virtual', **values)
        prompt = self.run_action('computers', 'virtual', **values, confirm_department='旧部门')
        self.assertEqual(prompt, {'confirm_department': '新部门'})
        self.db.commit.assert_not_called()
        result = self.run_action('computers', 'virtual', **values, confirm_department='新部门')
        self.assertEqual(result['id'], 100)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('C123456', sql)
        self.assertIn('OUTPUT INSERTED.CNID', sql)
        self.assertEqual(params, ('小李', '小李', '新部门', 'N'))
        self.db.commit.assert_called_once()

    def test_parameters_preserve_literal_values_and_never_overwrite_duplicate_names(self):
        row = (2, '测试', "  邮件'地址  ", '备注')
        self.cursor.fetchall.return_value = [row]
        item, = self.run_action('parameters', 'list')['rows']
        self.assertEqual(item['value'], row[2])
        self.cursor.fetchone.side_effect = [(2,), None, (3,), row, row]
        with self.assertRaisesRegex(ManagementError, '已存在'):
            self.run_action('parameters', 'add', **item)
        self.assertEqual(self.run_action('parameters', 'add', **dict(item, name='新参数')), {'id': 3})
        self.assertEqual(self.cursor.execute.call_args.args[1], ('新参数', row[2], row[3]))
        self.run_action('parameters', 'update', **item)
        self.assertEqual(self.cursor.execute.call_args.args[1], (row[2], row[3], 2))
        self.run_action('parameters', 'delete', **item)
        self.assertEqual(self.cursor.execute.call_args.args, ('DELETE FROM dbo.YouJianTongZhi WHERE ID=%s', (2,)))

    def test_editing_note_only_preserves_original_parameter_newlines_and_null(self):
        for original in ('第一行\r\n第二行', None):
            row = (9, '测试参数', original, '旧说明')
            self.cursor.fetchone.return_value = row
            self.run_action('parameters', 'update', id=9, version=_version(row),
                            value=(original or '').replace('\r\n', '\n'), note='新说明')
            self.assertEqual(self.cursor.execute.call_args.args[1], (original, '新说明', 9))

    def test_stale_records_and_failed_writes_roll_back(self):
        self.cursor.fetchone.return_value = (1, 'changed')
        for section in ('parameters', 'computers'):
            for action in ('update', 'delete'):
                with self.assertRaises(ManagementError) as error:
                    self.run_action(section, action, id=1, version='stale')
                self.assertEqual(error.exception.status, 409)
        self.cursor.execute.side_effect = [None, OSError('SQL failed')]
        with self.assertRaises(OSError):
            self.run_action('shops', 'add', operator='小李', kind=1, shops='33,45')
        self.assertEqual(self.db.rollback.call_count, 5)
        self.db.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
