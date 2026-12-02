from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from flask import Flask

from innovation import innovation_blueprint, web_app


@pytest.fixture
def app():
    app = Flask(__name__)
    app.secret_key = 'handling-login-test-only'
    app.register_blueprint(innovation_blueprint.innovation_bp)
    return app


@pytest.mark.parametrize('path', ['/innovation/manage', '/innovation/manage/mobile?section=innovations'])
def test_direct_management_entry_starts_auth_before_rendering(app, monkeypatch, path):
    render = Mock(side_effect=AssertionError('anonymous page must not render'))
    monkeypatch.setattr(web_app, 'render_template', render)
    response = app.test_client().get(path)
    assert response.status_code == 302
    target = urlsplit(response.location)
    assert target.path == '/feishu/auth'
    assert parse_qs(target.query)['next'] == [path]
    render.assert_not_called()


def test_logged_in_management_entry_keeps_identity(app, monkeypatch):
    monkeypatch.setattr(web_app, '_innovation_has_permission', lambda _name: False)
    render = Mock(return_value='management page')
    monkeypatch.setattr(web_app, 'render_template', render)
    client = app.test_client()
    with client.session_transaction() as login:
        login['feishu_user_id'] = 'ou_seven'
        login['feishu_user_name'] = '子部门成员'
    assert client.get('/innovation/manage').status_code == 200
    assert render.call_args.kwargs['feishu_user_id'] == 'ou_seven'


@pytest.mark.parametrize('stale_fields', [{}, {'feishu_user_name': '子部门成员', 'user_department': ['亚马逊运营部']}])
def test_anonymous_submit_returns_auth_not_department_denial(app, monkeypatch, stale_fields):
    query, write, notify = Mock(), Mock(), Mock()
    monkeypatch.setattr(web_app, 'sf_db', query)
    monkeypatch.setattr(web_app, 'dui_db', write)
    monkeypatch.setattr(web_app, 'get_message_service', notify)
    client = app.test_client()
    with client.session_transaction() as login:
        login.update(stale_fields)
    response = client.post('/innovation/api/handle_innovation', json={
        'innovation_id': 7, 'flow_id': 42, 'handler': '子部门成员',
        'status': '进行中', 'handler_notes': '同意执行', 'score': 'D',
        'operation_type': '采纳，立即执行',
    })
    assert response.status_code == 401
    data = response.get_json()
    assert data['code'] == 'login_required'
    target = urlsplit(data['auth_url'])
    assert target.path == '/feishu/auth'
    assert parse_qs(target.query)['next'] == ['/innovation/manage?resume_handle=1']
    query.assert_not_called()
    write.assert_not_called()
    notify.assert_not_called()
