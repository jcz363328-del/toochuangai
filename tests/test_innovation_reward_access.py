import pytest
from flask import Flask

from innovation import innovation_blueprint, web_app


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.secret_key = 'reward-test'
    app.testing = True
    app.register_blueprint(innovation_blueprint.innovation_bp)
    for endpoint in ('index', 'reauth', 'api_menu_click'):
        app.add_url_rule('/' + endpoint, endpoint, lambda: '')
    monkeypatch.setattr(web_app, '_innovation_has_permission', lambda _: False)
    monkeypatch.setattr(web_app.permission_manager, 'get_user_departments', lambda _: [])
    monkeypatch.setattr(web_app, 'ensure_reward_status_storage', lambda: None)
    monkeypatch.setattr(web_app, 'sf_db', lambda _: [])
    return app.test_client()


@pytest.mark.parametrize('department,allowed', [
    ('流程与AI部', True), ('人力资源与行政部', True), ('品牌中心', False), ('', False)
])
def test_reward_access(client, department, allowed):
    with client.session_transaction() as login:
        login.update(feishu_user_id='ou_test', user_department=[department])
    for path in ('manage', 'manage/demo'):
        page = client.get('/innovation/' + path)
        assert page.status_code == 200
        assert ('奖品管理' in page.text) == allowed
        assert ('manage_mode=true' in page.text) == allowed
    for path in ('manage?section=rewards', 'manage/mobile?section=rewards', 'api/get_rewards?manage_mode=TRUE'):
        assert client.get('/innovation/' + path).status_code == (200 if allowed else 403)
    assert client.get('/innovation/api/get_rewards').status_code == 200


@pytest.mark.parametrize('user_id', ['', 'ou_other'])
def test_reward_writes_require_membership(client, user_id):
    with client.session_transaction() as login:
        login.update(feishu_user_id=user_id, user_department=['品牌中心' if user_id else '流程与AI部'])
    for action in ('add_reward', 'add_reward_with_image', 'upload_reward_image', 'update_reward', 'delete_reward'):
        response = client.post('/innovation/api/' + action, json={})
        assert response.status_code == 403
        assert response.json['success'] is False
