import importlib
from flask import session

from innovation import innovation_blueprint  # noqa: F401 - prepares the innovation module path


web_app = importlib.import_module('innovation.web_app')


class _MessageServiceStub:
    def send_handle_notification(self, **_kwargs):
        return True


def test_immediate_adoption_accepts_percent_in_notes_and_stores_score(monkeypatch):
    queries = []
    writes = []

    def fake_query(sql):
        queries.append(sql)
        if 'p.标题, p.发起人' in sql:
            return [('PC端查看手机端展示效果', '叶雨菲', '技术部', None)]
        if '委员会打分 IS NOT NULL' in sql:
            return []
        if 'SELECT MAX' in sql:
            return [20]
        raise AssertionError(f'未预期的查询: {sql}')

    monkeypatch.setattr(web_app, 'sf_db', fake_query)
    monkeypatch.setattr(web_app, 'dui_db', writes.append)
    monkeypatch.setattr(web_app, 'get_message_service', lambda: _MessageServiceStub())

    payload = {
        'innovation_id': 2765,
        'flow_id': 5303,
        'status': '进行中',
        'handler': '郭鑫',
        'handler_notes': '手机端用户占比75%以上',
        'score': 'C',
        'operation_type': '采纳，立即执行',
    }

    with web_app.app.test_request_context(json=payload):
        session['feishu_user_id'] = 'ou_test'
        response = web_app.handle_innovation()

    assert response.status_code == 200
    assert response.get_json()['success'] is True
    assert len(writes) == 2
    assert "分数 = '20'" in writes[0]
    assert "操作类型='采纳，立即执行'" in writes[0]
    assert '75%%以上' in writes[0]
    assert '75%以上' in (writes[0] % ())
    assert '得分 = 20' in writes[1]


def test_immediate_adoption_requires_a_score(monkeypatch):
    writes = []
    monkeypatch.setattr(web_app, 'dui_db', writes.append)

    payload = {
        'innovation_id': 2765,
        'flow_id': 5303,
        'status': '进行中',
        'handler': '郭鑫',
        'handler_notes': '同意立即执行',
        'score': '',
        'operation_type': '采纳，立即执行',
    }

    with web_app.app.test_request_context(json=payload):
        session['feishu_user_id'] = 'ou_test'
        response, status_code = web_app.handle_innovation()

    assert status_code == 400
    assert response.get_json()['message'] == '请选择提案评分'
    assert writes == []


def test_grouped_todo_closes_once_and_preserves_archived_flows(monkeypatch):
    from innovation.grouped_todos import ARCHIVED_FLOW, GROUP_HANDLED, GROUP_PENDING

    state = {'flow_type': GROUP_PENDING, 'allowed': False}
    writes = []
    notices = []

    def query(sql):
        if 'p.标题, p.发起人' in sql:
            return [('提案', '发起人', '亚马逊运营部', state['flow_type'])]
        if '委员会打分 IS NOT NULL' in sql:
            return []
        if 'SELECT MAX' in sql:
            return [20]
        raise AssertionError(sql)

    def write(sql):
        writes.append(sql)
        if 'UPDATE chuangxin_liuzhuan1' in sql:
            assert "WHERE 流转ID = 42 AND 项目编号 = 7" in sql
            assert f"liuzhuan_leixing <> '{ARCHIVED_FLOW}'" in sql
            assert f"AND liuzhuan_leixing = '{GROUP_PENDING}'" in sql
            state['flow_type'] = GROUP_HANDLED

    class MessageService:
        def send_handle_notification(self, **kwargs):
            notices.append(kwargs)

    monkeypatch.setattr(web_app, 'sf_db', query)
    monkeypatch.setattr(web_app, 'dui_db', write)
    monkeypatch.setattr(web_app, 'get_message_service', MessageService)
    monkeypatch.setattr(web_app, 'special_subject_in_departments', lambda roots, *, include_all_descendants=False:
                        state['allowed'] and roots == ('亚马逊运营部',) and include_all_descendants)
    payload = dict(innovation_id=7, flow_id=42, status='进行中', handler='处理人',
                   handler_notes='同意', score='C', operation_type='采纳，立即执行')

    with web_app.app.test_request_context(json=payload):
        session['feishu_user_id'] = 'ou_test'
        assert web_app.handle_innovation()[1] == 403
        assert not writes and not notices
        state['allowed'] = True
        assert web_app.handle_innovation().get_json()['success']
        assert web_app.handle_innovation()[1] == 409
        state['flow_type'] = ARCHIVED_FLOW
        assert web_app.handle_innovation()[1] == 409

    assert len(writes) == 2
    assert len(notices) == 1
