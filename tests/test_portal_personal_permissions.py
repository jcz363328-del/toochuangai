"""个人权限管理的范围、并发与自锁保护。数据库、飞书请求均隔离。"""
import unittest
from unittest.mock import Mock, patch

from flask import Flask, jsonify, request, session

from core.permissions import admin_routes, department_permissions


class PersonalManagementTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.manager = department_permissions.FeishuPermissionManager()
        self.rules = {
            name: dict(id=number, function_name=name, name=label, departments=['all'],
                       users=[], description='', enabled=name != 'disabled')
            for number, (name, label) in enumerate([
                ('admin_functions', '管理员功能'), ('tools', '工具箱'),
                ('disabled', '已停用'), ('*', '开发者'),
            ], start=1)
        }
        self.read_rules = self.enterContext(patch('core.permissions.portal_management.read_rules',
                                                return_value=self.rules))
        self.manager._permission_override_storage_ready = True
        self.connect = self.enterContext(patch.object(department_permissions.pytds, 'connect'))
        self.connection = self.connect.return_value
        self.connection.autocommit = False
        self.cursor = self.connection.cursor.return_value
        self.cursor.fetchone.return_value = (2,)
        self.manager.clear_cache = Mock()

        for name in ('grant_permission', 'revoke_permission', 'reset_permission',
                     'permission_overview', 'search_user'):
            def view(action=name):
                params = {'permission_manager': self.manager, 'jsonify': jsonify}
                if action != 'permission_overview':
                    params['request'] = request
                if action in ('grant_permission', 'revoke_permission'):
                    params['session'] = session
                return getattr(admin_routes, action)(**params)

            self.app.add_url_rule('/' + name, name, view, methods=['POST'])
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state.update(feishu_user_id='operator', feishu_open_id='ou_operator',
                         feishu_user_name='管理员')

    def change(self, action, feature='tools', user='ou_target'):
        return self.client.post('/' + action + '_permission', json={
            'user_id': user, 'user_name': '测试用户', 'function_name': feature,
        })

    def test_foreign_disabled_and_wildcard_cannot_be_written(self):
        for action in ('grant', 'revoke', 'reset'):
            for feature in ('other_system', 'disabled', '*'):
                with self.subTest(action=action, feature=feature):
                    result = self.change(action, feature)
                    self.assertEqual(result.status_code, 400)
                    self.assertFalse(result.json['success'])
                    self.assertNotIn(feature, result.json['message'])
        self.connect.assert_not_called()

    def test_operator_cannot_revoke_or_reset_own_management_access(self):
        for action in ('revoke', 'reset'):
            for user in ('operator', ' OU_Operator '):
                with self.subTest(action=action, user=user):
                    result = self.change(action, ' admin_functions ', user)
                    self.assertEqual(result.status_code, 400)
                    self.assertIn('自己', result.json['message'])
        self.connect.assert_not_called()

    def test_change_between_catalog_read_and_transaction_rejects_write(self):
        self.cursor.fetchone.return_value = None
        for action in ('grant', 'revoke', 'reset'):
            with self.subTest(action=action):
                response = self.change(action)
                self.assertEqual(response.status_code, 400)
                self.assertIn('刷新', response.json['message'])
        for query in self.cursor.execute.call_args_list:
            self.assertIn('UPDLOCK', query.args[0])
            self.assertIn("LTRIM(RTRIM(BeiZhu))=N'图创AI'", query.args[0])
            self.assertEqual(query.args[1], (2, 'tools'))
        self.connection.commit.assert_not_called()
        self.manager.clear_cache.assert_not_called()

    def test_individual_grant_deny_reset_preserve_structure_and_invalidate_cache(self):
        for action in ('grant', 'revoke', 'reset'):
            with self.subTest(action=action):
                response = self.change(action)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json['function_display_name'], '工具箱')
                query, params = self.cursor.execute.call_args.args
                self.assertIn('dbo.UserPermissionOverrides', query)
                self.assertEqual(params[:2], ('ou_target', 'tools'))
                if action == 'reset':
                    self.assertIn('DELETE', query)
                else:
                    self.assertEqual(params[2:5], ('测试用户', action == 'grant', '管理员'))
                self.manager.clear_cache.assert_called_with('ou_target')
        self.assertEqual(self.connection.commit.call_count, 3)

    def test_summary_and_recent_are_scoped_before_count_and_limit(self):
        self.cursor.fetchone.return_value = (1, 1, 1, 0)
        self.cursor.fetchall.return_value = [
            ('target', '测试用户', 'tools', True, '管理员', None),
            ('another', '其他用户', 'foreign', False, '管理员', None),
        ]
        data = self.client.post('/permission_overview').json['data']
        self.assertEqual(data['summary']['function_count'], 2)
        self.assertEqual(data['summary']['override_count'], 1)
        self.assertEqual([item['function_name'] for item in data['recent']], ['tools'])
        self.assertEqual([item['function_name'] for item in data['catalog']], ['admin_functions', 'tools'])
        self.assertEqual(data['catalog'][1]['allowed_departments'], ['全员'])
        for query in self.cursor.execute.call_args_list:
            self.assertIn('WHERE FunctionName IN', query.args[0])
            self.assertEqual(query.args[1], ('admin_functions', 'tools'))

    def test_user_search_keeps_only_scoped_rules_and_human_readable_reasons(self):
        self.manager.search_user_by_id_or_email = Mock(return_value={
            'user_id': 'ou_target', 'name': '测试用户', 'email': '', 'departments': ['采购部']})
        self.manager.get_user_permission_overrides = Mock(return_value={
            'tools': {'is_allowed': False}, 'other_system': {'is_allowed': True}})
        self.manager.get_user_accessible_functions = Mock(return_value=[
            {'function_name': 'other_system'}, {'function_name': 'disabled'},
            {'function_name': 'admin_functions', 'is_parent_visibility': True,
             'reason': '由子功能 other_system 反向获得父级可见权限'}])
        data = self.client.post('/search_user', json={'search_value': '测试用户'}).json['data']
        self.assertEqual([item['function_name'] for item in data['permissions']], ['admin_functions', 'tools'])
        self.assertNotIn('other_system', str(data))
        self.assertEqual(data['permissions'][1]['override_state'], 'deny')
        self.assertFalse(data['permissions'][1]['has_permission'])
        self.connect.assert_not_called()

    def test_storage_failure_leaks_no_internal_exception(self):
        self.read_rules.side_effect = RuntimeError('private_storage_details')
        for response in (self.client.post('/permission_overview'), self.change('grant'),
                         self.change('revoke'), self.change('reset')):
            self.assertFalse(response.json['success'])
            self.assertNotIn('private_storage_details', response.json['message'])

    def test_local_superadmin_search_uses_target_rules_but_navigation_keeps_local_access(self):
        self.manager.get_permission_records = Mock(return_value={
            'tools': {'function_name': 'tools', 'bumen': 'all'},
            'admin_functions': {'function_name': 'admin_functions', 'bumen': '董事会'},
        })
        self.manager._permission_context = Mock(return_value={
            'user_id': 'ou_target', 'valid_departments': ['采购部'], 'user_departments': []})
        self.manager.get_user_permission_overrides = Mock(return_value={
            'tools': {'is_allowed': False}})
        self.manager._get_tree_inherited_departments = Mock(return_value=[])
        with (patch.object(department_permissions, 'is_local_superadmin', return_value=True),
              self.app.test_request_context('/')):
            session['feishu_user_id'] = 'operator'
            navigation = self.manager.get_user_accessible_functions('operator')
            target = self.manager.get_all_permissions_for_user('ou_target')
        self.assertEqual(len(navigation), 2)
        self.assertFalse(any(item['has_permission'] for item in target))
        self.assertEqual(target[1]['override_state'], 'deny')
        self.connect.assert_not_called()
