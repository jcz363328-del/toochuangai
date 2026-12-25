import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g, session

import daily_replenishment_operation as op
from core.replenishment_navigation import default_replenishment_platform
from department_permissions import FeishuPermissionManager, PERMISSION_CONFIG
from core.permissions.permission_seed_data import build_permission_seed_rows


ROOT_ID = 'od-c560effca33bf715c15f79a0670fe6ba'
FUNCTIONS = ('daily_replenishment_operation', 'daily_replenishment_tiktok', 'walmart_replenishment')


class ReplenishmentEntryAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__, template_folder='../templates', static_folder='../static')
        self.app.secret_key = 'test'
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app.config['DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR'] = self.temp.name
        self.manager = FeishuPermissionManager()
        self.manager.get_user_departments = lambda uid: self.departments
        self.manager.get_department_info = lambda dep: {'parent_department_id': ROOT_ID} if dep in {'child', 'nested-child'} else {}
        self.departments = []

    def platform(self, rows):
        self.departments = rows
        with self.app.test_request_context('/'):
            session.update(feishu_user_id='member', feishu_user_name='成员')
            return default_replenishment_platform(self.manager)

    def test_content_factory_members_and_descendants_default_to_tiktok(self):
        for rows in ([{'department_id': ROOT_ID, 'name': '内容生产工厂', 'status': 'active'}],
                     [{'department_id': 'child', 'name': '短视频二组', 'status': 'active'}],
                     [{'department_id': 'nested-child', 'name': '未映射部门', 'status': 'unmapped'}],
                     [{'department_id': 'child', 'name': '新人组', 'status': 'active'}]):
            with self.subTest(rows=rows):
                self.assertEqual('tiktok', self.platform(rows))

    def test_other_departments_and_invalid_membership_keep_amazon(self):
        for rows in ([{'department_id': 'operations', 'name': '运营一部', 'status': 'active'}],
                     [{'department_id': 'ai', 'name': '流程与AI部', 'status': 'active'}],
                     [{'department_id': 'board', 'name': '董事会', 'status': 'active'}],
                     [{'department_id': ROOT_ID, 'name': '内容生产工厂', 'status': 'invalid'}], []):
            with self.subTest(rows=rows):
                self.assertEqual('amazon', self.platform(rows))

    def test_default_platform_visits_each_ancestor_once_even_if_feishu_fails(self):
        def lookup(department_id):
            if department_id == 'team':
                return {'parent_department_id': 'operations'}
            raise TimeoutError()

        with patch.object(self.manager, 'get_department_info', side_effect=lookup) as get_info:
            self.assertEqual('amazon', self.platform([{'department_id': 'team', 'name': '运营小组'}]))
            self.assertEqual(['team', 'operations'], [args[0] for args, _ in get_info.call_args_list])

    def test_default_platform_still_matches_parent_by_name_without_a_mapped_id(self):
        parents = {'team': {'parent_department_id': 'root'}, 'root': {'name': '内容生产工厂'}}
        self.manager.get_department_info = parents.get
        self.assertEqual('tiktok', self.platform([{'department_id': 'team', 'name': '小组'}]))

    def test_simulated_identity_uses_selected_members_department(self):
        self.manager.get_user_departments = lambda uid: [
            {'department_id': 'child', 'name': '短视频二组', 'status': 'active'}
        ] if uid == 'content-member' else [{'department_id': 'ai', 'name': '流程与AI部', 'status': 'active'}]
        with self.app.test_request_context('/'):
            session.update(feishu_user_id='ai-member', feishu_user_name='AI成员')
            g.permission_debug_state = {'user_open_id': 'content-member', 'user_name': '工厂成员', 'departments': []}
            self.assertEqual('tiktok', default_replenishment_platform(self.manager))
            g.permission_debug_state = {'user_open_id': 'other-member', 'user_name': '其他成员', 'departments': []}
            self.assertEqual('amazon', default_replenishment_platform(self.manager))

    def test_seed_grants_only_the_three_platforms_without_opening_parent_workspaces(self):
        seeds = {row['gongneng']: row for row in build_permission_seed_rows(PERMISSION_CONFIG)}
        records = {name: dict(seeds[name], function_name=name)
                   for name in (*FUNCTIONS, 'ai_dept', 'tk_project_group')}
        self.manager.get_permission_records = lambda force_refresh=False: records
        self.manager.get_user_permission_overrides = lambda uid: {}
        self.departments = [{'department_id': 'warehouse', 'name': '仓储部', 'status': 'active'}]
        with self.app.test_request_context('/', base_url='https://company.test'):
            session.update(feishu_user_id='member', feishu_user_name='成员')
            for name in FUNCTIONS:
                self.assertEqual('all', seeds[name]['bumen'])
                self.assertEqual('', seeds[name]['fujigongneng'])
                allowed, reason = self.manager.check_user_permission('member', name)
                self.assertTrue(allowed, reason)
            self.assertFalse(self.manager.check_user_permission('member', 'ai_dept')[0])
            self.assertFalse(self.manager.check_user_permission('member', 'tk_project_group')[0])

    def test_default_redirect_precedes_amazon_snapshot_work(self):
        self.app.add_url_rule('/ai/daily-replenishment-tiktok', endpoint='daily_replenishment_tiktok.page', view_func=lambda: '')
        with self.app.test_request_context('/ai/daily-replenishment-operation'), \
             patch.object(op, 'default_replenishment_platform', return_value='tiktok'), \
             patch.object(op, 'get_store_permissions', side_effect=AssertionError('Amazon must not load before redirect')):
            response = op.page.__wrapped__()
            self.assertEqual(302, response.status_code)
            self.assertEqual('/ai/daily-replenishment-tiktok', response.location)
            self.assertIn('no-store', response.cache_control)

    def test_explicit_amazon_and_embedded_views_skip_default_redirect(self):
        access = {'read_stores': set(), 'write_stores': set(), 'visible_skus': set(), 'can_write': False}
        for query in ('?platform=amazon', '?embedded=1'):
            with self.subTest(query=query), self.app.test_request_context('/ai/daily-replenishment-operation' + query), \
                 patch.object(op, 'default_replenishment_platform', side_effect=AssertionError('Explicit selection must win')), \
                 patch.object(op, 'get_store_permissions', return_value=access), \
                 patch.object(op, '_resolve_snapshot_for_user', side_effect=AssertionError('HTML must not resolve snapshots')), \
                 patch.object(op, 'render_template', return_value='Amazon'):
                response = op.page.__wrapped__()
                self.assertEqual(200, response.status_code)
                self.assertEqual('Amazon', response.get_data(as_text=True))
