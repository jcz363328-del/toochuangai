"""Department shop grants using a simulated Feishu directory and SQL connection."""

import unittest
from unittest.mock import Mock, patch

from core.permissions import portal_records, shop_departments
from core.permissions.portal_management import ManagementError


def department(key, name, parent='0', deleted=False):
    return dict(open_department_id=key, name=name, parent_department_id=parent, status=dict(is_deleted=deleted))


def user(uid, name, **status):
    return dict(open_id=uid, name=name, status={'is_resigned': False, **status})


class DepartmentGrantTests(unittest.TestCase):
    def setUp(self):
        manager = shop_departments.permission_manager
        self.enterContext(patch.object(manager, 'get_access_token', return_value='test-token'))
        self.request = self.enterContext(patch.object(manager, '_feishu_request', side_effect=self.respond))
        self.connect = self.enterContext(patch.object(portal_records.pytds, 'connect'))
        self.db = self.connect.return_value
        self.cursor = self.db.cursor.return_value
        self.directory = [department('a', '运营部'), department('b', '一组', 'a'),
                          department('c', '一组', 'd'), department('d', '研发部'),
                          department('e', '新人组', 'b'), department('x', '原部门', deleted=True)]
        self.people = {
            'a': [user('1', '张三'), user('2', '离职', is_resigned=True), user('3', '冻结', is_frozen=True)],
            'b': [user('1', '张三'), user('4', '李四')], 'c': [user('5', '其他人')],
            'd': [], 'e': [user('6', '王五')],
        }
        self.data = dict(departments=['a'], shops='2 26，2', kinds=['1', '2'])

    def respond(self, method, url, *, params, headers):
        self.assertEqual(method, 'GET')
        self.assertEqual(headers['Authorization'], 'Bearer test-token')
        items = self.directory if url.endswith('/children') else self.people[params['department_id']]
        response = Mock(status_code=200)
        # Force both department and user pagination.
        more = len(items) > 1 and not params.get('page_token')
        page = items[1:] if params.get('page_token') else items[:1]
        response.json.return_value = dict(code=0, data=dict(items=page, has_more=more, page_token='p2' if more else ''))
        return response

    def run_action(self, action, **overrides):
        return portal_records.execute('shops', {**self.data, **overrides, 'action': action})

    def test_list_and_preview_are_read_only_and_default_to_direct_active_users(self):
        choices = self.run_action('departments')['departments']
        self.assertEqual({row['id']: row['path'] for row in choices}, {
            'a': '运营部', 'b': '运营部 / 一组', 'c': '研发部 / 一组', 'd': '研发部', 'e': '运营部 / 一组 / 新人组'})
        preview = self.run_action('preview_departments')
        self.assertEqual(preview['operators'], ['张三'])
        self.assertEqual(preview['paths'], ['运营部'])
        self.assertEqual(preview['shops'], [2, 26])
        self.assertEqual(preview['kinds'], [1, 2])
        self.assertNotIn('open_id', str(preview))
        self.connect.assert_not_called()

    def test_selected_branches_are_deduplicated_and_granted_in_one_transaction(self):
        self.data.update(departments=['b', 'a', 'a'], include_children=True)
        preview = self.run_action('preview_departments')
        self.assertEqual(set(preview['operators']), {'张三', '李四', '王五'})
        self.assertEqual(len(preview['paths']), 3)
        self.cursor.fetchall.side_effect = [[(2,)], [], [], [], [], []]
        result = self.run_action('add_departments', version=preview['version'], operators=['名单外'])
        self.assertEqual(result['changed'], 11)
        self.assertEqual({(g['operator'], g['kind']) for g in result['groups']},
                         {(name, kind) for name in preview['operators'] for kind in [1, 2]})
        self.db.commit.assert_called_once()

    def test_ambiguous_or_oversize_names_cannot_receive_batch_grants(self):
        self.people['b'].extend([user('7', '张三'), user('8', '超过五个字符')])
        result = self.run_action('preview_departments', departments=['a', 'b'])
        self.assertEqual(result['operators'], ['李四'])
        self.assertIn('张三（多个账号同名）', result['excluded'])
        self.assertIn('超过五个字符（姓名超过 5 个字符）', result['excluded'])

    def test_confirmation_checks_scope_and_fresh_identity_even_when_name_is_unchanged(self):
        version = self.run_action('preview_departments')['version']
        for change in [dict(shops='2 59'), dict(kinds=[2]), dict(include_children=True), dict(version=None)]:
            with self.subTest(change=change), self.assertRaises(ManagementError) as error:
                self.run_action('add_departments', **{'version': version, **change})
            self.assertEqual(error.exception.status, 409)
        self.people['a'][0] = user('new', '张三')
        with self.assertRaisesRegex(ManagementError, '重新预览'):
            self.run_action('add_departments', version=version)
        self.connect.assert_not_called()

    def test_invalid_deleted_or_empty_department_never_writes(self):
        for change in [dict(departments=[]), dict(departments='a'), dict(departments=['x']),
                       dict(departments=['d']), dict(include_children='false'), dict(kinds=[]), dict(shops='2 x')]:
            with self.subTest(change=change), self.assertRaises(ManagementError):
                self.run_action('add_departments', version='invalid', **change)
        self.connect.assert_not_called()

    def test_parent_with_no_direct_users_suggests_children_without_automatically_adding_them(self):
        with self.assertRaisesRegex(ManagementError, '包含子部门'):
            self.run_action('preview_departments', departments=['d'])
        preview = self.run_action('preview_departments', departments=['d'], include_children=True)
        self.assertEqual(preview['operators'], ['其他人'])

    def test_failure_reading_a_later_page_never_grants_a_partial_roster(self):
        version = self.run_action('preview_departments')['version']

        def fail_second_page(method, url, **kwargs):
            if url.endswith('/users') and kwargs['params'].get('page_token'):
                return Mock(status_code=503)
            return self.respond(method, url, **kwargs)

        self.request.side_effect = fail_second_page
        with self.assertRaises(ManagementError) as error:
            self.run_action('add_departments', version=version)
        self.assertEqual(error.exception.status, 503)
        self.connect.assert_not_called()
