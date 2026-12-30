import html
import re
import unittest
from urllib.parse import urlsplit
from unittest.mock import patch

import app as site
from core.utils.dashboard_workspace import template_catalog_context
from department_permissions import PERMISSION_CONFIG
from innovation.config import DEPARTMENTS


class WorkspaceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.placements = self.enterContext(patch('core.workspace_layout.load_placements', return_value={}))

    def catalog(self, permissions, ai_member=True, *, management=False):
        with site.app.test_request_context('/dashboard'):
            site.session['feishu_user_id'] = 'dev_workspace_audit'
            site.session['feishu_user_name'] = 'Workspace audit'
            with patch.object(site.permission_manager, 'get_permission_records', return_value=PERMISSION_CONFIG), patch.object(site, '_can_access_ai_workspace', return_value=ai_member):
                return site.dashboard_workspace_catalog([{'function_name': permission} for permission in permissions],
                                                        management=management).get_json()

    def test_every_ai_source_card_has_a_catalog_entry(self):
        body = self.catalog([])
        group = next(group for group in body['groups'] if group['key'] == 'ai_dept')
        self.assertEqual(group['errors'], [])
        with site.app.test_request_context():
            source = site.app.jinja_env.loader.get_source(site.app.jinja_env, '流程与AI部/ai_modules.html')[0]
            flags, _ = template_catalog_context(source)
            rendered = site.render_template('流程与AI部/ai_modules.html', **flags)
        titles = re.findall(r'<div\b[^>]*class="module-card"[^>]*>.*?<h3[^>]*>(.*?)</h3>', rendered, re.S)
        expected = {html.unescape(re.sub('<[^>]+>', '', title)).strip() for title in titles}
        self.assertGreaterEqual(len(expected), 20)
        self.assertEqual(expected, {item['menu'] for item in group['items']})

    def test_content_and_store_tools_are_split_without_losing_any_source_card(self):
        body = self.catalog([])
        groups = {g['key']: {item['menu'] for item in g['items']} for g in body['groups']}
        with site.app.test_request_context():
            source = site.app.jinja_env.loader.get_source(site.app.jinja_env, '内容生产工厂/tk_project.html')[0]
            flags, names = template_catalog_context(source)
            rendered = site.render_template('内容生产工厂/tk_project.html', accessible_functions=[{'function_name': name} for name in names], **flags)
        expected = {html.unescape(title) for title in re.findall(r'data-menu="([^"]+)"', rendered)}
        factory, stores = groups['tk_project_group'], groups['tk_operations']
        self.assertFalse(factory & stores)
        self.assertEqual(expected | {'88号店看板', '90号店看板'}, factory | stores)
        self.assertTrue({'BD指标', '实时视频数据', '脚本生成器'} <= factory)
        self.assertTrue({'TK整体看板', '联营店铺看板', '深圳数据看板', '82号店看板'} <= stores)

    def test_every_catalog_target_is_registered_and_all_departments_render(self):
        body = self.catalog([], management=True)
        adapter = site.app.url_map.bind('localhost')
        self.assertEqual([group['name'] for group in body['groups']], DEPARTMENTS)
        self.assertEqual(len({g['key'] for g in body['groups']}), 15)
        self.assertEqual(self.catalog([])['groups'], [g for g in body['groups'] if g['items']])
        for group in body['groups']:
            self.assertEqual(group['errors'], [], group['key'])
            for item in group['items']:
                with self.subTest(group=group['key'], feature=item['menu']):
                    adapter.match(urlsplit(item['href']).path, method='GET')

    def test_merged_departments_keep_their_source_permissions(self):
        groups = {g['name']: g for g in self.catalog(['visual_design_dept'])['groups']}
        self.assertEqual(set(groups['品牌中心']['legacy_keys']), {'tech_dept', 'visual_design_dept', 'photography_dept'})
        for name, menu, permission in [
            ('品牌中心', '小哈', 'visual_design_dept'),
            ('品牌中心', '实时视频数据', 'tk_video_realtime'),
            ('品牌中心', '定时邮件_技术部', 'tk_email_register'),
            ('供应链中心', '样板库存管理', 'procurement_dept'),
            ('睫毛品类事业部', '差评分析系统', 'review_analysis'),
            ('财经管理部', '深圳看板', 'tk_total_dashboard'),
            ('TK运营部', '深圳数据看板', 'tk_total_dashboard'),
            ('亚马逊运营部', 'FBA追踪码/IEN查询', 'operation_fba_shipping'),
            ('沃尔玛运营部', '智能补货中心-沃尔玛', 'walmart_replenishment'),
        ]:
            with self.subTest(name=name, menu=menu):
                item, = [i for i in groups[name]['items'] if i['menu'] == menu]
                self.assertEqual(item['required_permissions'], [permission])
                self.assertEqual(item['allowed'], permission == 'visual_design_dept')

    def test_hr_quick_export_is_one_permission_scoped_card(self):
        for permissions, allowed in [([], False), (['hr_admin_dept'], True)]:
            with self.subTest(permissions=permissions):
                body = self.catalog(permissions)
                hr = next(group for group in body['groups'] if group['key'] == 'hr_admin_dept')
                self.assertEqual(hr['errors'], [])
                cards = [item for item in hr['items'] if item['href'] == '/hr_admin_modules#innovation-quick-export']
                self.assertEqual(len(cards), 1)
                self.assertEqual(cards[0]['required_permissions'], ['hr_admin_dept'])
                self.assertEqual(cards[0]['allowed'], allowed)

    def test_single_feature_grant_does_not_hide_other_features(self):
        denied = self.catalog([])
        scoped = self.catalog(['daily_replenishment'])
        for first, second in zip(denied['groups'], scoped['groups']):
            self.assertEqual([item['id'] for item in first['items']], [item['id'] for item in second['items']])
        ai = next(group for group in scoped['groups'] if group['key'] == 'ai_dept')
        self.assertTrue(next(item for item in ai['items'] if item['menu'] == '日常补货')['allowed'])
        self.assertFalse(next(item for item in ai['items'] if item['menu'] == '历史销售数据曲线')['allowed'])

    def test_public_links_are_not_blocked_by_administration_scope(self):
        body = self.catalog([])
        ai = next(group for group in body['groups'] if group['key'] == 'ai_dept')
        listing = next(item for item in ai['items'] if item['menu'] == 'Listing 生成工作台 V2')
        self.assertTrue(listing['allowed'])
        inline = next(item for item in ai['items'] if item['menu'] == '创新项目删除')
        self.assertFalse(inline['allowed'])
        self.assertEqual(inline['required_permissions'], ['admin_functions'])

    def test_aba_import_and_ranking_view_have_separate_permissions(self):
        body = self.catalog([])
        ai = next(group for group in body['groups'] if group['key'] == 'ai_dept')
        entries = [item for item in ai['items'] if item['menu'] == 'ABA 排名导入与分析']
        self.assertEqual(len(entries), 2)
        imported = next(item for item in entries if '#abaRankingImport' in item['href'])
        self.assertFalse(imported['allowed'])
        self.assertEqual(imported['required_permissions'], ['listing_agent_aba_import'])

    def test_non_ai_member_catalog_does_not_contain_ai_features(self):
        body = self.catalog(['ai_dept', 'admin_functions', 'historical_sales'], ai_member=False)
        self.assertFalse(body['can_access_ai_workspace'])
        self.assertNotIn('ai_dept', {group['key'] for group in body['groups']})
        self.assertNotIn('日常补货', {item['menu'] for group in body['groups'] for item in group['items']})
        self.assertNotIn('历史销售数据曲线', {item['menu'] for group in body['groups'] for item in group['items']})

    def test_assigned_ai_links_match_their_actual_route_guards(self):
        self.placements.return_value = {
            '/ai/video-claw': ['tech_dept'], '/ai/replenishment-vben': ['tech_dept'],
            '/ai/toonflow/': ['tech_dept'],
            '/seedance-web/': ['tech_dept'], '/ai/daily-replenishment': ['tech_dept'],
            '/review_analysis': ['tech_dept', 'rd_dept'],
        }
        grants = ['video_claw', 'replenishment_vben', 'daily_replenishment', 'seedance_video', 'ai_dept']
        for ai_member, permissions in [(True, []), (False, grants), (True, grants)]:
            with self.subTest(ai_member=ai_member, permissions=permissions):
                body = self.catalog(permissions, ai_member=ai_member)
                brand = next(g for g in body['groups'] if g['key'] == 'brand_center')
                items = {i['href']: i for i in brand['items']}
                self.assertEqual(items['/ai/toonflow/']['required_permissions'], ['ai_dept'])
                for path in ('/ai/video-claw', '/ai/replenishment-vben', '/ai/toonflow/'):
                    self.assertEqual(items[path]['allowed'], ai_member and bool(permissions))
                self.assertEqual(items['/seedance-web/']['required_permissions'], ['seedance_video'])
                for path in ('/seedance-web/', '/ai/daily-replenishment'):
                    self.assertEqual(items[path]['allowed'], bool(permissions))
                self.assertFalse(items['/review_analysis']['allowed'])
                groups = [g['key'] for g in body['groups'] for i in g['items'] if i['href'] == '/review_analysis']
                self.assertEqual(groups, ['brand_center', 'lash_division'])

    def test_moved_features_have_one_entry_in_their_department_for_all_members(self):
        expected_targets = {
            '用研智能体': ('/ai/user-research', 'brand_center'),
            '经营分析': ('/ai/business-analysis', 'board'),
            '我开发的产品销售': ('/ai/developer-product-sales', 'operations'),
            '智能补货中心': ('/ai/daily-replenishment-operation', 'operations'),
            '智能补货中心-Tiktok': ('/ai/daily-replenishment-tiktok', 'tk_operations'),
            '智能补货中心-沃尔玛': ('/ai/walmart-replenishment', 'walmart_operations'),
        }
        for ai_member in (True, False):
            body = self.catalog([], ai_member=ai_member)
            for menu, (href, expected_group) in expected_targets.items():
                with self.subTest(ai_member=ai_member, menu=menu):
                    entries = [(group['key'], item) for group in body['groups']
                               for item in group['items'] if item['href'] == href]
                    self.assertEqual(len(entries), 1)
                    group_key, entry = entries[0]
                    self.assertEqual(group_key, expected_group)
                    self.assertEqual(entry['menu'], menu)
                    self.assertEqual(entry['id'], menu + '::' + href)
                    if menu == '智能补货中心':
                        self.assertEqual(entry['iconClass'], 'fas fa-warehouse')

    def test_brand_research_keeps_independent_permission(self):
        for permissions in ([], ['ai_dept', 'tech_dept'], ['user_research']):
            with self.subTest(permissions=permissions):
                body = self.catalog(permissions, ai_member=False)
                brand = next(g for g in body['groups'] if g['key'] == 'brand_center')
                item, = [i for i in brand['items'] if i['href'] == '/ai/user-research']
                self.assertEqual(item['required_permissions'], ['user_research'])
                self.assertEqual(item['allowed'], 'user_research' in permissions)

    def test_operations_entries_keep_independent_permissions_without_ai_membership(self):
        required_permissions = {
            '我开发的产品销售': 'ai_dept',
            '智能补货中心': 'daily_replenishment_operation',
        }
        for grants in ([], *[[permission] for permission in required_permissions.values()]):
            body = self.catalog(grants, ai_member=False)
            operations = next(group for group in body['groups'] if group['key'] == 'operations')
            entries = {item['menu']: item for item in operations['items']}
            for menu, permission in required_permissions.items():
                with self.subTest(grants=grants, menu=menu):
                    self.assertIn(menu, entries)
                    self.assertEqual(entries[menu]['allowed'], permission in grants)
                    self.assertEqual(entries[menu]['required_permissions'], [permission])

    def test_historical_sales_is_only_in_ai_catalog_with_its_own_permission(self):
        href = '/ai/historical-sales'
        for grants in ([], ['ai_dept'], ['historical_sales']):
            body = self.catalog(grants)
            with self.subTest(grants=grants):
                entries = [(group['key'], item) for group in body['groups']
                           for item in group['items'] if item['href'] == href]
                self.assertEqual(len(entries), 1)
                group_key, entry = entries[0]
                self.assertEqual(group_key, 'ai_dept')
                self.assertEqual(entry['menu'], '历史销售数据曲线')
                self.assertEqual(entry['id'], '历史销售数据曲线::' + href)
                self.assertEqual(entry['allowed'], 'historical_sales' in grants)
                self.assertEqual(entry['required_permissions'], ['historical_sales'])

    def test_model_tools_are_only_in_ai_catalog_with_independent_permissions(self):
        expected = {
            '模特排队': ('/model/queue', 'model_queue'),
            '模特库管理': ('/model/library', 'model_library'),
        }
        for menu, (href, permission) in expected.items():
            with self.subTest(menu=menu):
                body = self.catalog([permission])
                entries = [
                    (group['key'], item)
                    for group in body['groups']
                    for item in group['items']
                    if item['href'] == href
                ]
                self.assertEqual(len(entries), 1)
                group_key, entry = entries[0]
                self.assertEqual(group_key, 'ai_dept')
                self.assertEqual(entry['menu'], menu)
                self.assertTrue(entry['allowed'])
                self.assertEqual(entry['required_permissions'], [permission])

    def test_ai_page_denies_non_members_despite_individual_ai_permission(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_non_ai'
            with patch.object(site.permission_manager, 'get_user_departments', return_value=[{'name': '总经办'}]), patch.object(site.permission_manager, 'check_user_permission', return_value=(True, '个人授权')):
                self.assertEqual(site.ai_modules()[1], 403)

    def test_department_lookup_failure_fails_closed(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_non_ai'
            with patch.object(site.permission_manager, 'get_user_departments', side_effect=RuntimeError('offline')):
                self.assertFalse(site._can_access_ai_workspace())

    def test_ai_member_can_enter_ai_page(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_ai'
            with patch.object(site.permission_manager, 'get_user_departments', return_value=[{'name': 'AI部'}]), patch.object(site.permission_manager, 'check_user_permission', return_value=(True, 'AI部')):
                self.assertIn('AI部功能', site.ai_modules())

    def test_renamed_ai_department_can_enter_ai_page_and_catalog(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_renamed_ai'
            with patch.object(site.permission_manager, 'get_user_departments', return_value=[{'name': '流程与AI部'}]), patch.object(site.permission_manager, 'check_user_permission', return_value=(True, '部门权限')):
                self.assertTrue(site._can_access_ai_workspace())
                self.assertIn('AI部功能', site.ai_modules())
                with patch.object(site.permission_manager, 'get_permission_records', return_value=PERMISSION_CONFIG):
                    body = site.dashboard_workspace_catalog([]).get_json()
                self.assertIn('ai_dept', {group['key'] for group in body['groups']})

    def test_renamed_ai_member_still_honors_signed_department_simulation(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_renamed_ai'
            site.g.permission_debug_state = {'departments': ['运营一部']}
            with patch.object(site.permission_manager, 'get_user_departments', return_value=[{'name': '流程与AI部'}]):
                self.assertFalse(site._can_access_ai_workspace())

    def test_signed_non_ai_simulation_hides_ai_workspace(self):
        with site.app.test_request_context('/ai_modules'):
            site.session['feishu_user_id'] = 'test_ai'
            site.g.permission_debug_state = {'departments': ['运营一部']}
            with patch.object(site.permission_manager, 'get_user_departments', return_value=[{'name': 'AI部'}]):
                self.assertFalse(site._can_access_ai_workspace())


if __name__ == '__main__':
    unittest.main()
