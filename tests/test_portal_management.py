"""Exercise permission management without touching an application database."""

import json
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask, session

from core.permissions import portal_management as portal


class PortalManagementTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.secret_key = 'test-only'
        self.app = app
        context = app.test_request_context('/permission_management')
        context.push()
        self.addCleanup(context.pop)
        session.update(feishu_user_id='ou_operator', feishu_user_name='测试管理员')

        connect = patch('pytds.connect')
        self.connection = connect.start().return_value
        self.addCleanup(connect.stop)
        self.cursor = self.connection.cursor.return_value
        self.cursor.rowcount = 1
        self.manager = MagicMock()
        self.row = (26, 'review_analysis', '差评分析系统', '测试', '研发部', '张三', True, '2026-12-12T01:00:00')

    def rule_data(self, row=None, **overrides):
        self.cursor.fetchall.return_value = [row or self.row]
        rule, = portal.read_rules().values()
        return {**rule, **overrides}

    def test_write_requires_real_identity_session_token_and_json_object(self):
        action = MagicMock(return_value={'success': True})
        self.app.add_url_rule('/settings', 'settings', portal.protected(action), methods=['GET', 'POST'])
        client = self.app.test_client()
        self.assertEqual(client.get('/settings').headers['Cache-Control'], 'no-store')
        with client.session_transaction() as state:
            headers = {'X-Permission-CSRF': state['permission_csrf']}
        self.assertEqual(client.post('/settings', json={}).status_code, 403)
        self.assertEqual(client.post('/settings', json=[], headers=headers).status_code, 400)
        self.assertEqual(client.post('/settings', json={}, headers=headers).status_code, 200)
        with client.session_transaction() as state:
            state['permission_debug_user_open_id'] = 'ou_simulated'
        self.assertEqual(client.post('/settings', json={}, headers=headers).status_code, 403)
        self.assertEqual(action.call_count, 2)

    def test_catalog_selects_only_app_scope_and_includes_disabled_rules_for_reactivation(self):
        self.cursor.fetchall.return_value = [
            self.row, (59, '*', '开发者', '', '', '', True, ''),
            (60, 'second', '测试功能', '', '研发部，财务部；研发部', '@department_leader', False, ''),
        ]
        rules = portal.read_rules()
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('BeiZhu', sql)
        self.assertEqual(params, ('图创AI',))
        self.assertEqual(set(rules), {'review_analysis', 'second'})
        self.assertFalse(rules['second']['enabled'])
        self.assertEqual(rules['second']['departments'], ['研发部', '财务部'])
        self.assertEqual(rules['second']['users'], ['@department_leader'])

    def test_permission_read_failure_cannot_reenable_disabled_rows(self):
        manager = portal.FeishuPermissionManager()
        self.cursor.execute.side_effect = OSError('连接中断')
        with self.assertRaises(OSError):
            manager._fetch_permission_records_from_db()
        self.cursor.execute.assert_called_once()

    def test_admin_override_failure_does_not_fall_back_to_department_grant(self):
        manager = portal.FeishuPermissionManager()
        manager.get_permission_records = MagicMock(return_value={
            'admin_functions': {'function_name': 'admin_functions', 'bumen': '技术部'},
        })
        manager._permission_context = MagicMock(return_value={'valid_departments': ['技术部']})
        manager.get_user_permission_overrides = MagicMock(side_effect=OSError('暂时不可用'))
        with patch('core.permissions.department_permissions.is_local_superadmin', return_value=False):
            self.assertFalse(manager.check_user_permission('ou_operator', 'admin_functions')[0])

    def test_admin_guard_runs_before_access_to_the_catalog_or_member_directory(self):
        import app as site
        with (patch.object(site.permission_manager, 'check_user_permission', return_value=(False, '未授权')),
              patch.object(portal, 'settings') as view):
            for method in ('GET', 'POST'):
                with site.app.test_request_context('/api/admin/portal_settings', method=method):
                    session['feishu_user_id'] = 'ou_test'
                    response = site.app.make_response(site.portal_settings())
                    self.assertEqual(response.status_code, 403)
            view.assert_not_called()

    def test_saving_changes_only_scoped_grant_fields_and_invalidates_cache(self):
        payload = self.rule_data(departments=[' 财务部 ', '研发部', '财务部'],
                                 users=['欧阳', 'ou_user', '欧阳'], enabled=False)
        updated = (*self.row[:4], '财务部；研发部', '欧阳；ou_user', False, '2026-12-12T01:01:00')
        self.cursor.fetchone.side_effect = [self.row, self.row, updated]
        result = portal.save_rule(payload, self.manager)
        updates = [call.args for call in self.cursor.execute.call_args_list
                   if call.args[0].strip().startswith('UPDATE')]
        (sql, params), = updates
        self.assertEqual(params, ('财务部；研发部', '欧阳；ou_user', False, '图创AI', 26, 'review_analysis'))
        self.assertIn('BeiZhu', sql.split('WHERE')[1])
        self.assertIn('ID=%s', sql.split('WHERE')[1])
        self.assertNotIn('FuJiGongNeng', sql)
        self.assertNotIn('BeiZhu', sql.split('WHERE')[0])
        self.assertFalse(result['enabled'])
        self.assertNotEqual(result['version'], payload['version'])
        self.connection.commit.assert_called_once()
        self.manager.clear_cache.assert_called_once()

    def test_public_access_and_dynamic_leader_are_preserved_as_runtime_tokens(self):
        payload = self.rule_data(departments=['全体已登录用户'], users=['@department_leader'])
        updated = (*self.row[:4], 'all', '@department_leader', True, '2026-12-12T01:01:00')
        self.cursor.fetchone.side_effect = [self.row, self.row, updated]
        result = portal.save_rule(payload, self.manager)
        self.assertEqual(result['departments'], ['all'])
        self.assertEqual(result['users'], ['@department_leader'])
        self.assertEqual(self.cursor.execute.call_args_list[-2].args[1][:2], ('all', '@department_leader'))

    def test_wrong_scope_developer_and_mid_save_conflicts_cannot_write(self):
        payload = self.rule_data()
        other_edit = (*self.row[:4], '运营部', *self.row[5:])
        for lookup, status in [
            ([None], 404), ([(59, '*', '开发者', '', '', '', True, '')], 404),
            ([other_edit], 409), ([self.row, other_edit], 409), ([self.row, None], 409),
        ]:
            with self.subTest(lookup=lookup):
                self.cursor.fetchone.side_effect = lookup
                with self.assertRaises(portal.ManagementError) as error:
                    portal.save_rule(payload, self.manager)
                self.assertEqual(error.exception.status, status)
        self.assertFalse(any(call.args[0].strip().startswith('UPDATE')
                             for call in self.cursor.execute.call_args_list))
        self.connection.commit.assert_not_called()
        self.manager.clear_cache.assert_not_called()

    def test_admin_rule_cannot_be_disabled_made_public_or_lock_out_current_operator(self):
        admin = (56, 'admin_functions', '管理员功能', '', '流程与AI部', '', True, '')
        self.cursor.fetchone.return_value = admin
        self.manager.get_user_permission_overrides.return_value = {}
        self.manager.get_permission_record.return_value = None
        self.manager._check_direct_permission_row.return_value = (False, '')
        for change in [{'enabled': False}, {'departments': ['all']},
                       {'departments': []}, {'departments': ['研发部']}]:
            with self.subTest(change=change), self.assertRaises(portal.ManagementError):
                portal.save_rule(self.rule_data(admin, **change), self.manager)
        self.connection.commit.assert_not_called()

    def test_reject_incomplete_or_ambiguous_changes_without_writing(self):
        current = self.rule_data()
        for change in [
            {'enabled': 'false'}, {'users': '张三'}, {'departments': '研发部'},
            {'users': [None]}, {'departments': ['研发部；all']},
            {'users': ['张三；李四']}, {'id': True}, {'users': ['*']},
            {'users': ['@unknown']}, {'departments': ['研发部', 'all']},
        ]:
            with self.subTest(change=change):
                with self.assertRaises(portal.ManagementError):
                    portal.save_rule({**current, **change}, self.manager)
        self.cursor.fetchone.assert_not_called()
        self.connection.commit.assert_not_called()
        self.manager.clear_cache.assert_not_called()

    def catalog(self, placements=None):
        def group(key, name, items):
            return {'key': key, 'name': name, 'items': items, 'errors': []}

        card = {'menu': '差评分析系统', 'href': '/review_analysis', 'permission': 'review_analysis',
                'required_permissions': ['review_analysis'], 'iconClass': 'fas fa-chart-line',
                'allowed': True, 'id': '差评分析系统::/review_analysis'}
        workspace = {'groups': [
            group('operations', '亚马逊运营部', [card]),
            group('lash_division', '睫毛品类事业部', [dict(card)]),
            group('ai_dept', '流程与AI部', []),
            group('brand_center', '品牌中心', []),
            group('supply_chain', '供应链中心', []),
            group('independent_site', '独立站运营部', []),
        ], 'available_items': []}
        rules = {'review_analysis': {
            'id': 26, 'name': '差评分析系统', 'function_name': 'review_analysis', 'enabled': True,
            'departments': ['研发部'], 'users': [], 'description': '测试', 'version': 'v1',
        }}
        return portal.build_catalog(workspace, rules, placements or {})

    def test_unregistered_destinations_and_external_links_are_never_saved(self):
        catalog = self.catalog()
        version = catalog['cards'][0]['version']
        for href, groups in [
            ('https://other.invalid/review_analysis', ['ai_dept']),
            ('/not-a-workspace-link', ['ai_dept']),
            ('/review_analysis', ['ai_dept', 'unknown']),
            ('/review_analysis', 'ai_dept'),
            ('/review_analysis', [None]),
        ]:
            with self.subTest(href=href, groups=groups):
                with self.assertRaises(portal.ManagementError):
                    portal.save_placement({'href': href, 'groups': groups, 'version': version}, catalog)
        self.cursor.execute.assert_not_called()
        self.connection.commit.assert_not_called()

    def test_custom_placement_merges_duplicate_sources_and_restores_defaults(self):
        catalog = self.catalog()
        card, = catalog['cards']
        self.assertEqual(card['defaults'], ['operations', 'lash_division'])
        self.cursor.fetchone.return_value = None
        saved = portal.save_placement(dict(card, groups=['ai_dept', 'ai_dept']), catalog)
        self.assertEqual(saved['groups'], ['ai_dept'])
        self.assertTrue(saved['custom'])
        self.assertNotEqual(saved['version'], card['version'])
        params = self.cursor.execute.call_args.args[1]
        self.assertEqual(params[:2], ('图创AI', '/review_analysis'))
        self.assertEqual(json.loads(params[2]), ['ai_dept'])
        self.assertEqual(params[3], 'ou_operator')
        self.cursor.fetchone.return_value = (params[2],)
        restored = portal.save_placement(dict(saved, groups=[]), self.catalog({card['href']: ['ai_dept']}))
        self.assertEqual(restored['groups'], card['defaults'])
        self.assertFalse(restored['custom'])
        self.assertIn('DELETE FROM dbo.PortalCardPlacements', self.cursor.execute.call_args.args[0])
        self.assertFalse(any('quanxian' in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_old_placements_merge_on_read_and_keep_the_saved_version_until_edited(self):
        href = '/review_analysis'
        old = ['tech_dept', 'photography_dept', 'procurement_dept', 'warehouse_group']
        catalog = self.catalog({href: old})
        card, = catalog['cards']
        self.assertEqual(card['groups'], ['brand_center', 'supply_chain'])
        self.assertTrue(card['custom'])
        self.cursor.execute.assert_not_called()
        self.cursor.fetchone.return_value = (json.dumps(old),)
        saved = portal.save_placement(dict(card, groups=['independent_site']), catalog)
        self.assertEqual(saved['groups'], ['independent_site'])
        self.assertEqual(json.loads(self.cursor.execute.call_args.args[1][2]), ['independent_site'])

    def test_concurrent_layout_change_is_not_overwritten(self):
        catalog = self.catalog()
        self.cursor.fetchone.return_value = ('["rd_dept"]',)
        with self.assertRaises(portal.ManagementError) as error:
            portal.save_placement(dict(catalog['cards'][0], groups=['ai_dept']), catalog)
        self.assertEqual(error.exception.status, 409)
        self.connection.commit.assert_not_called()

    def test_dashboard_reads_only_its_own_layout_and_does_not_create_tables(self):
        self.cursor.fetchone.return_value = (None,)
        self.assertEqual(portal.load_placements(), {})
        self.cursor.fetchone.return_value = (112,)
        self.cursor.fetchall.return_value = [('/review_analysis', '["ai_dept"]')]
        self.assertEqual(portal.load_placements(), {'/review_analysis': ['ai_dept']})
        self.assertEqual(self.cursor.execute.call_args.args[1], ('图创AI',))
        self.assertTrue(all(call.args[0].lstrip().startswith('SELECT')
                            for call in self.cursor.execute.call_args_list))

    def test_layout_outage_preserves_default_workspace_but_blocks_admin_update(self):
        self.cursor.execute.side_effect = OSError('存储不可用')
        self.assertEqual(portal.load_placements(), {})
        with self.assertRaises(portal.ManagementError) as error:
            portal.load_placements(strict=True)
        self.assertEqual(error.exception.status, 503)
        self.connection.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
