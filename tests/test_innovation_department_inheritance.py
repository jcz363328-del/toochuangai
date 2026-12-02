from __future__ import annotations

from unittest.mock import Mock

import pytest
from flask import Flask, g, session

from innovation import special_support as support
from innovation import innovation_blueprint  # noqa: F401
from innovation import web_app
from innovation.grouped_todos import GROUP_PENDING


@pytest.fixture
def organization(monkeypatch):
    app = Flask(__name__)
    app.secret_key = 'innovation-department-inheritance-test'
    parents = {
        'amazon': {'name': '亚马逊运营部', 'parent_department_id': '0'},
        'seven': {'name': '运营七部', 'parent_department_id': 'amazon'},
        'new-team': {'name': '新业务小组', 'parent_department_id': 'seven'},
        'newcomer': {'name': '新人组', 'parent_department_id': 'seven'},
        'walmart': {'name': '沃尔玛运营部', 'parent_department_id': '0'},
        'other-team': {'name': '运营七部协作组', 'parent_department_id': 'walmart'},
        'cycle-a': {'name': '循环A', 'parent_department_id': 'cycle-b'},
        'cycle-b': {'name': '循环B', 'parent_department_id': 'cycle-a'},
    }
    users = {}
    monkeypatch.setattr(support.permission_manager, 'get_user_departments', lambda user_id: users.get(user_id, []))
    lookup = Mock(side_effect=lambda department_id: parents.get(department_id, {}))
    monkeypatch.setattr(support.permission_manager, 'get_department_info', lookup)
    return app, users, lookup


@pytest.mark.parametrize('department_id,name,status', [
    ('amazon', '亚马逊运营部', 'active'),
    ('seven', '运营七部', 'active'),
    ('new-team', '新业务小组', 'active'),
    ('new-team', '未映射部门(new-team)', 'unmapped'),
    ('newcomer', '新人组', 'active'),
])
def test_receiver_members_and_all_descendants_can_handle(organization, department_id, name, status):
    app, users, _ = organization
    users['member'] = [{'open_department_id': department_id, 'name': name, 'status': status}]
    with app.test_request_context('/'):
        session.update(feishu_user_id='member', feishu_user_name='成员')
        assert support.special_subject_in_departments(('亚马逊运营部',), include_all_descendants=True)
        assert support.user_in_receiver_department('亚马逊运营部', 'member')


@pytest.mark.parametrize('department_id,name,status', [
    ('walmart', '沃尔玛运营部', 'active'),
    ('other-team', '运营七部协作组', 'active'),
    ('seven', '运营七部', 'invalid'),
    ('missing', '未映射部门(missing)', 'unmapped'),
    ('cycle-a', '循环A', 'active'),
])
def test_unrelated_invalid_or_unverifiable_departments_are_denied(organization, department_id, name, status):
    app, users, _ = organization
    users['member'] = [{'department_id': department_id, 'name': name, 'status': status}]
    with app.test_request_context('/'):
        session.update(feishu_user_id='member', feishu_user_name='成员')
        assert not support.special_subject_in_departments(('亚马逊运营部',), include_all_descendants=True)


def test_parent_members_do_not_gain_access_to_a_child_only_receiver(organization):
    app, users, _ = organization
    users['parent-member'] = [{'department_id': 'amazon', 'name': '亚马逊运营部', 'status': 'active'}]
    with app.test_request_context('/'):
        session['feishu_user_id'] = 'parent-member'
        assert not support.user_in_receiver_department('运营七部', 'parent-member')


def test_menu_exclusions_stay_in_effect_outside_proposal_handling(organization):
    rows = [{'department_id': 'newcomer', 'name': '新人组', 'status': 'active'}]
    assert not support.permission_manager._user_in_department_tree(rows, '亚马逊运营部')
    assert support.permission_manager._user_in_department_tree(rows, '亚马逊运营部', include_excluded=True)


def test_simulated_identity_uses_its_own_department_tree(organization):
    app, users, _ = organization
    users['operator'] = [{'department_id': 'walmart', 'name': '沃尔玛运营部', 'status': 'active'}]
    users['selected-member'] = [{'department_id': 'new-team', 'name': '未映射部门(new-team)', 'status': 'unmapped'}]
    with app.test_request_context('/'):
        session.update(feishu_user_id='operator', user_department='沃尔玛运营部')
        g.permission_debug_state = {'departments': [], 'user_name': '选中的成员', 'user_open_id': 'selected-member'}
        assert support.special_subject_in_departments(('亚马逊运营部',), include_all_descendants=True)
        assert not support.special_subject_in_departments(('沃尔玛运营部',), include_all_descendants=True)


def test_grouped_todo_api_accepts_descendant_and_rejects_other_department_without_writing(organization, monkeypatch):
    _, users, _ = organization
    users['descendant'] = [{'department_id': 'new-team', 'name': '未映射部门(new-team)', 'status': 'unmapped'}]
    users['unrelated'] = [{'department_id': 'walmart', 'name': '沃尔玛运营部', 'status': 'active'}]

    def query(sql):
        if 'p.标题, p.发起人' in sql:
            return [('提案', '发起人', '亚马逊运营部', GROUP_PENDING)]
        if '委员会打分 IS NOT NULL' in sql:
            return []
        if 'SELECT MAX' in sql:
            return [10]
        raise AssertionError(sql)

    write = Mock()
    notification = Mock(return_value=True)
    service = Mock(send_handle_notification=notification)
    monkeypatch.setattr(web_app, 'sf_db', query)
    monkeypatch.setattr(web_app, 'dui_db', write)
    monkeypatch.setattr(web_app, 'get_message_service', lambda: service)
    payload = dict(innovation_id=7, flow_id=42, status='进行中', handler='手动填写的处理人',
                   handler_notes='同意执行', score='D', operation_type='采纳，立即执行')
    with web_app.app.test_request_context(json=payload):
        session['feishu_user_id'] = 'unrelated'
        response, status = web_app.handle_innovation()
        assert status == 403
        write.assert_not_called()
        notification.assert_not_called()
        session['feishu_user_id'] = 'descendant'
        response = web_app.handle_innovation()
        assert response.status_code == 200
        assert response.get_json()['success']
        assert write.call_count == 2
        notification.assert_called_once()
