from io import BytesIO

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
    seasonal = client.get('/innovation/new-year')
    assert seasonal.status_code == 200
    assert ('管理新年礼品' in seasonal.text) == allowed
    assert ('上传奖品' in seasonal.text) == allowed
    assert client.get('/innovation/api/get_rewards?storefront=new-year').json['data'] == {'rewards': []}


def test_local_admin_can_open_and_upload_new_year_reward(client, monkeypatch, tmp_path):
    monkeypatch.setenv('TC_LOCAL_SUPERADMIN', '1')
    client.application.config['LOCAL_SUPERADMIN_LOOPBACK_BOUND'] = True
    monkeypatch.setitem(web_app.app.config, 'UPLOAD_FOLDER', str(tmp_path))
    writes = []
    monkeypatch.setattr(web_app, 'write_reward', lambda sql, params: writes.append(params))
    with client.session_transaction() as login:
        login.update(feishu_user_id='dev_admin_user_001', user_department='总经办')
    for path in ('points', 'new-year'):
        page = client.get('/innovation/' + path)
        assert 'aria-label="奖品管理"' in page.text
        assert '上传奖品' in page.text and '#addRewardModal' in page.text
    page = client.get('/innovation/manage?section=rewards&storefront=new-year')
    assert page.status_code == 200 and 'id="rewardImage"' in page.text
    response = client.post('/innovation/api/add_reward_with_image', data={
        'name': '新春礼盒', 'points_required': '20', 'stock': '1', 'storefront': 'new-year',
        'image': (BytesIO(b'local test image'), 'poster.jpg')
    })
    assert response.status_code == 200 and response.json['success']
    assert (tmp_path / response.json['image_path']).read_bytes() == b'local test image'
    assert len(writes) == 1 and writes[0][-1] == '新年兑换'


@pytest.mark.parametrize('user_id,enabled,headers,debug', [
    ('dev_admin_user_001', '0', {}, {}),
    ('dev_admin_user_001', '1', {'X-Forwarded-For': '192.0.2.1'}, {}),
    ('dev_bd_user_001', '1', {}, {}),
    ('dev_admin_user_001', '1', {}, {'permission_debug_departments': ['品牌中心']}),
    ('dev_admin_user_001', '1', {}, {'permission_debug_user_open_id': 'ou_other'}),
])
def test_reward_upload_does_not_inherit_local_admin_access(client, monkeypatch, user_id, enabled, headers, debug):
    monkeypatch.setenv('TC_LOCAL_SUPERADMIN', enabled)
    client.application.config['LOCAL_SUPERADMIN_LOOPBACK_BOUND'] = True
    with client.session_transaction() as login:
        login.update(feishu_user_id=user_id, user_department='总经办', **debug)
    page = client.get('/innovation/new-year', headers=headers)
    assert '上传奖品' not in page.text and 'aria-label="奖品管理"' not in page.text
    assert client.get('/innovation/manage?section=rewards', headers=headers).status_code == 403
    assert client.post('/innovation/api/add_reward_with_image', headers=headers).status_code == 403


@pytest.mark.parametrize('user_id', ['', 'ou_other'])
def test_reward_writes_require_membership(client, user_id):
    with client.session_transaction() as login:
        login.update(feishu_user_id=user_id, user_department=['品牌中心' if user_id else '流程与AI部'])
    for action in ('add_reward', 'add_reward_with_image', 'upload_reward_image', 'update_reward', 'delete_reward'):
        response = client.post('/innovation/api/' + action, json={})
        assert response.status_code == 403
        assert response.json['success'] is False
