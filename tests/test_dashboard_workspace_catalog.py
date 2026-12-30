import unittest
from unittest.mock import patch
from functools import wraps
from pathlib import Path
from types import SimpleNamespace

from core.utils.dashboard_workspace import extract_features, template_catalog_context, feature_anchor
from core.utils.dashboard_workspace import view_permission_keys
from core.workspace_routes import dashboard_workspace_catalog
from core.workspace_layout import apply_placements

from flask import Flask, jsonify, session
from jinja2 import Environment, FileSystemLoader


class WorkspaceCatalogTests(unittest.TestCase):
    def setUp(self):
        self.placements = self.enterContext(patch('core.workspace_layout.load_placements', return_value={}))
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.rendered = []

        def render(template, **context):
            self.rendered.append(context['dept_id'])
            return '<div></div>'

        namespace = {'app': self.app, 'session': session, 'jsonify': jsonify,
                     '_can_access_ai_workspace': lambda: True,
                     'permission_manager': SimpleNamespace(get_user_accessible_functions=lambda user: [{'function_name': 'tk_dashboard_88'}], get_permission_records=lambda: {'tk_dashboard_88': {}}),
                     '_permission_debug_effective_state': lambda: {},
                     '_OPERATION_DEPT_FUNCTIONS': {'operation_dept_1', 'operation_dept_6'},
                     '_normalize_dashboard_functions': lambda items: [], 'render_template': render,
                     'url_for': lambda endpoint, **values: '/' + endpoint}
        self.namespace = namespace

    def catalog(self, accessible=None, *, management=False):
        return dashboard_workspace_catalog(accessible, management=management, **self.namespace)

    def test_only_configured_links_move_and_unknown_destinations_are_ignored(self):
        first = {'href': '/report', 'menu': '报告', 'allowed': True, 'required_permissions': ['reports']}
        second = dict(first, menu='报告别名', allowed=False, required_permissions=['admin'])
        original = [{'key': 'one', 'items': [first]}, {'key': 'two', 'items': [second]},
                    {'key': 'three', 'items': [], 'unavailable_reason': '暂无入口'}]
        moved = apply_placements(original, {'/report': ['two', 'two', 'three', 'missing'],
                                            '/unknown': ['one']})
        self.assertEqual([len(group['items']) for group in moved], [0, 1, 1])
        self.assertEqual(moved[2]['unavailable_reason'], '')
        for group in moved[1:]:
            item = group['items'][0]
            self.assertFalse(item['allowed'])
            self.assertEqual(item['required_permissions'], ['reports', 'admin'])
        self.assertEqual(original[0]['items'], [first])
        self.assertTrue(first['allowed'])
        for invalid in ([], ['unknown'], 'two'):
            self.assertEqual(apply_placements(original, {'/report': invalid}), original)

    def test_management_returns_default_groups_and_overview_sources_without_loading_overrides(self):
        self.configure_full_catalog()
        self.namespace['_can_access_ai_workspace'] = lambda: False
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            payload = self.catalog([], management=True).get_json()
        self.placements.assert_not_called()
        self.assertIn('ai_dept', {group['key'] for group in payload['groups']})
        items = {item['menu']: item for item in payload['available_items']}
        self.assertEqual(items['创新提案管理']['required_permissions'], ['innovation_proposals'])
        self.assertEqual(items['360价值评价']['required_permissions'], ['value_evaluation'])
        self.assertTrue(items['培训视频']['allowed'])

    def test_moved_ai_cards_keep_function_grant_and_ai_only_tools_remain_restricted(self):
        self.configure_full_catalog()
        self.namespace['_can_access_ai_workspace'] = lambda: False
        self.placements.return_value = {
            '/daily_replenishment.page': ['finance_dept', 'operations'],
            '/lunch_push_page': ['operations'],
            '/value_evaluation.page': ['finance_dept'],
            '/innovation_proposals.innovation_proposals': ['warehouse_group'],
            '/listing_agent_v2.index': ['operations'],
        }
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            for permissions in ([], ['daily_replenishment', 'value_evaluation']):
                body = self.catalog([{'function_name': p} for p in permissions]).get_json()
                self.assertNotIn('available_items', body)
                groups = {g['key']: {i['href']: i for i in g['items']} for g in body['groups']}
                self.assertNotIn('ai_dept', groups)
                self.assertFalse(groups['operations']['/lunch_push_page']['allowed'])
                self.assertFalse(groups['operations']['/listing_agent_v2.index']['allowed'])
                self.assertEqual(groups['finance_dept']['/value_evaluation.page']['allowed'], bool(permissions))
                self.assertFalse(groups['supply_chain']['/innovation_proposals.innovation_proposals']['allowed'])
                for key in ('finance_dept', 'operations'):
                    self.assertEqual(groups[key]['/daily_replenishment.page']['allowed'], bool(permissions))

    def test_login_required(self):
        with self.app.test_request_context():
            self.assertEqual(self.catalog()[1], 401)

    def test_developer_sales_entry_allows_ai_members_and_yang_yue(self):
        for name, ai_member, expected in [
            ('杨悦', False, True), ('AI成员', True, True), ('普通用户', False, False),
        ]:
            with self.subTest(name=name), self.app.test_request_context():
                session.update(feishu_user_id='member', feishu_user_name=name)
                self.namespace['_can_access_ai_workspace'] = lambda: ai_member
                body = self.catalog([]).get_json()
                operations = next(group for group in body['groups'] if group['key'] == 'operations')
                item = next(item for item in operations['items'] if item['menu'] == '我开发的产品销售')
                self.assertEqual(item['allowed'], expected)

    def test_developer_sales_entry_uses_switched_identity(self):
        self.namespace['_can_access_ai_workspace'] = lambda: False
        self.namespace['_permission_debug_effective_state'] = lambda: {'user_name': '普通用户'}
        with self.app.test_request_context():
            session.update(feishu_user_id='real', feishu_user_name='杨悦')
            body = self.catalog([]).get_json()
            operations = next(group for group in body['groups'] if group['key'] == 'operations')
            item = next(item for item in operations['items'] if item['menu'] == '我开发的产品销售')
            self.assertFalse(item['allowed'])

    def test_nested_permission_decorators_still_require_every_permission(self):
        def require(function_name):
            def decorate(view):
                @wraps(view)
                def wrapped():
                    return function_name, view()
                return wrapped
            return decorate

        @require('outer_tool')
        @require('inner_tool')
        def tool():
            return 'ok'

        self.app.add_url_rule('/nested-tool', view_func=tool)
        self.assertEqual(view_permission_keys(tool), ['outer_tool', 'inner_tool'])
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            denied = self.catalog([{'function_name': 'outer_tool'}]).get_json()
            permitted = self.catalog([{'function_name': 'outer_tool'}, {'function_name': 'inner_tool'}]).get_json()
        self.assertFalse(next(route for route in denied['routes'] if route['path'] == '/nested-tool')['allowed'])
        self.assertTrue(next(route for route in permitted['routes'] if route['path'] == '/nested-tool')['allowed'])

    def test_operations_include_newcomer_without_department_permission(self):
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            body = self.catalog().get_json()
            self.assertTrue(body['success'])
            self.assertIn('newcomer_group', self.rendered)
            self.assertEqual(len(self.rendered), 3)
            operations = next(group for group in body['groups'] if group['key'] == 'operations')
            self.assertIn('items', operations)
            self.assertNotIn('pages', operations)
            self.assertEqual(operations['name'], '亚马逊运营部')

    def test_extracts_all_links(self):
        html = '<div class="module-card"><h3>Listing</h3><a href="/listing">Open</a><a href="/rank">Rank</a></div>'
        self.assertEqual([item['href'] for item in extract_features(html, '/ai')], ['/listing', '/rank'])

    def test_distinct_features_with_same_address_are_preserved(self):
        html = '<div class="module-card"><h3>Analysis</h3><a href="/tool">Open</a></div><div class="module-card"><h3>Ranking</h3><a href="/tool">Open</a></div>'
        self.assertEqual([item['menu'] for item in extract_features(html, '/ai')], ['Analysis', 'Ranking'])

    def test_permission_scope_and_inline_actions(self):
        denied = '<div data-permission="admin_functions" data-allowed="false"><div class="module-card"><h3>Delete</h3><button onclick="remove()">Remove</button></div></div>'
        self.assertEqual(extract_features(denied, '/ai'), [])
        permitted = denied.replace('data-allowed="false"', 'data-allowed="true"')
        item = extract_features(permitted, '/ai')[0]
        self.assertEqual(item['scopePermission'], 'admin_functions')
        self.assertEqual(item['href'], '/ai#' + feature_anchor('Delete'))

    def test_full_ai_template_retains_tools_and_inline_actions(self):
        environment = Environment(loader=FileSystemLoader(Path(__file__).resolve().parents[1] / 'templates'))
        environment.globals['url_for'] = lambda endpoint, **values: '/' + endpoint
        flags = {name: True for name in ['can_ai_dept', 'can_ai_full', 'can_daily_replenishment', 'can_daily_replenishment_operation', 'can_group_performance', 'can_business_analysis', 'can_ads_monitor', 'can_video_claw', 'can_value_evaluation', 'can_value_evaluation_admin', 'can_historical_sales']}
        html = environment.get_template('流程与AI部/ai_modules.html').render(**flags)
        names = {item['menu'] for item in extract_features(html, '/ai_modules')}
        self.assertTrue({'日常补货', '组别经营数据', '版本更新通知', '创新项目删除', '权限身份切换（测试）', 'Listing 生成工作台 V2', 'ABA 排名导入与分析'}.issubset(names))

    def test_button_features_and_deduplication(self):
        html = '''<div class="module-card"><h3>Import</h3><input type="file"><button onclick="upload()">Upload</button></div>
        <div class="quick-card" data-menu="Shipping" data-href="/shipping?source=one"><h3>Shipping</h3></div>
        <div class="quick-card" data-menu="Shipping" data-href="/shipping?source=two"><h3>Shipping</h3></div>'''
        items = extract_features(html, '/finance')
        self.assertEqual([item['href'] for item in items], ['/finance#' + feature_anchor('Import'), '/shipping'])
        self.assertEqual(items[1]['menu'], 'Shipping')

    def configure_full_catalog(self):
        self.app.jinja_loader = FileSystemLoader(Path(__file__).resolve().parents[1] / 'templates')
        self.app.jinja_env.globals['url_for'] = self.namespace['url_for']
        self.namespace['render_template'] = lambda template, **context: self.app.jinja_env.get_template(template).render(**context)
        groups = ['tk_project_group', 'ai_dept', 'finance_dept', 'hr_admin_dept', 'warehouse_group', 'tech_dept', 'visual_design_dept', 'photography_dept', 'procurement_dept', 'general_office', 'rd_dept', 'shenzhen_dept']
        self.namespace['_normalize_dashboard_functions'] = lambda items: [{'function_name': key, 'name': key} for key in groups]

    def test_all_department_templates_render_without_errors(self):
        self.configure_full_catalog()
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            body = self.catalog(management=True).get_json()
        self.assertEqual({g['name'] for g in body['groups'] if not g['items']},
                         {'总经办', '彩妆品类事业部', '新业务拓展部', '独立站运营部'})
        for group in body['groups']:
            self.assertEqual(group['errors'], [], group['key'])
            ids = [item['id'] for item in group['items']]
            self.assertEqual(len(ids), len(set(ids)), group['key'])

    def test_complete_catalog_independent_of_user_permissions(self):
        self.configure_full_catalog()
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            denied = self.catalog([]).get_json()
            full_permissions = [{'function_name': key} for key in ['admin_functions', 'historical_sales', 'daily_replenishment', 'daily_replenishment_operation', 'ai_dept', 'tk_joint_dashboard_all']]
            permitted = self.catalog(full_permissions).get_json()
        for first, second in zip(denied['groups'], permitted['groups']):
            self.assertEqual([item['id'] for item in first['items']], [item['id'] for item in second['items']])
        ai = next(group for group in denied['groups'] if group['key'] == 'ai_dept')
        self.assertTrue(any(item['menu'] == '日常补货' and not item['allowed'] for item in ai['items']))
        ai = next(group for group in permitted['groups'] if group['key'] == 'ai_dept')
        self.assertTrue(any(item['menu'] == '日常补货' and item['allowed'] for item in ai['items']))

    def test_template_memberships_and_flags_are_discovered(self):
        source = "{% set has_tool = 'future_tool' in ns.fnames %}{% if can_future_tool %}Future{% endif %}"
        flags, permissions = template_catalog_context(source)
        self.assertTrue(flags['can_future_tool'])
        self.assertIn('future_tool', permissions)

    def test_business_analysis_is_only_in_board_and_keeps_its_own_permission(self):
        self.configure_full_catalog()
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            for grants in ([], [{'function_name': 'business_analysis'}]):
                groups = self.catalog(grants).get_json()['groups']
                self.assertNotIn('general_office', {g['key'] for g in groups})
                (group, item), = [(g, i) for g in groups for i in g['items'] if i['href'] == '/business_analysis']
                self.assertEqual(group['name'], '董事会')
                self.assertEqual(group['items'], [item])
                self.assertEqual(item['required_permissions'], ['business_analysis'])
                self.assertEqual(item['allowed'], bool(grants))

    def test_departments_appear_and_disappear_after_placing_their_only_card(self):
        self.configure_full_catalog()
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            for targets in ([], ['independent_site'], []):
                self.placements.return_value = {'/walmart_replenishment.page': targets}
                groups = {g['key']: g['items'] for g in self.catalog([]).get_json()['groups']}
                self.assertTrue(all(groups.values()))
                self.assertEqual('independent_site' in groups, bool(targets))
                self.assertEqual('walmart_operations' in groups, not targets)
                destination = 'independent_site' if targets else 'walmart_operations'
                self.assertEqual([item['href'] for item in groups[destination]], ['/walmart_replenishment.page'])
                self.assertFalse(groups[destination][0]['allowed'])

    def test_operations_detail_pages_show_business_analysis_only_when_granted(self):
        self.configure_full_catalog()
        template = self.app.jinja_env.get_template('主站/operation_dept.html')
        for dept in ('operation_dept_1', 'operation_dept_2', 'operation_dept_3', 'operation_dept_6', 'operation_dept_7'):
            for granted in (False, True):
                with self.subTest(department=dept, granted=granted):
                    html = template.render(dept_id=dept, dept_name=dept, can_business_analysis=granted)
                    self.assertEqual('<h3 class="text-center mb-3">经营分析</h3>' in html, granted)

    def test_tk_and_finance_dashboards_keep_original_permissions(self):
        self.configure_full_catalog()
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            denied = self.catalog([]).get_json()
            permitted = self.catalog([{'function_name': p} for p in ['tk_total_dashboard', 'tk_dashboard_full']]).get_json()
        self.assertFalse({'tk_overall_dashboard', 'shenzhen_dashboard'} & {g['key'] for g in denied['groups']})
        for key, name, permission in [('tk_operations', 'TK整体看板', 'tk_dashboard_full'),
                                      ('finance_dept', '深圳看板', 'tk_total_dashboard')]:
            group = next(g for g in denied['groups'] if g['key'] == key)
            item = next(i for i in group['items'] if i['menu'] == name)
            self.assertFalse(item['allowed'])
            self.assertEqual(item['required_permissions'], [permission])
            allowed_group = next(g for g in permitted['groups'] if g['key'] == key)
            self.assertTrue(next(i for i in allowed_group['items'] if i['menu'] == name)['allowed'])

    def test_action_anchor_does_not_change_when_other_cards_are_hidden(self):
        first = '<div class="module-card"><h3>First</h3><a href="/first">Open</a></div>'
        action = '<div class="module-card"><h3>版本通知</h3><button onclick="notify()">Send</button></div>'
        self.assertEqual(extract_features(first + action, '/ai')[-1]['href'], extract_features(action, '/ai')[0]['href'])

    def test_explicit_feature_permission_is_separate_from_group_permission(self):
        html = '<div data-permission="admin_functions"><div class="module-card"><h3>Monitor</h3><a href="/monitor">Open</a></div></div>'
        item = extract_features(html, '/ai')[0]
        self.assertEqual(item['permission'], '')
        self.assertEqual(item['scopePermission'], 'admin_functions')

    def test_child_permission_does_not_require_department_permission(self):
        self.configure_full_catalog()

        function_name = 'daily_replenishment'

        def protected_page():
            return function_name

        self.app.add_url_rule('/daily_replenishment.page', endpoint='test_daily', view_func=protected_page)
        with self.app.test_request_context():
            session['feishu_user_id'] = 'member'
            body = self.catalog([{'function_name': 'daily_replenishment'}]).get_json()
        ai = next(group for group in body['groups'] if group['key'] == 'ai_dept')
        replenishment = next(item for item in ai['items'] if item['menu'] == '日常补货')
        self.assertTrue(replenishment['allowed'])
        self.assertEqual(replenishment['required_permissions'], ['daily_replenishment'])


if __name__ == '__main__':
    unittest.main()
