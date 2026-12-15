from unittest.mock import MagicMock

import pytest
from flask import Flask

from innovation import innovation_blueprint, participant_contact as contact
from innovation.contact_cache import ContactCache, EXTENSION, MAX_AGE


CONTACT = '/innovation/api/participant-contact'
SCHEDULE = '/innovation/api/participant-schedule'
TARGET = {'name': '小李'}


@pytest.fixture
def client(monkeypatch, tmp_path):
    app = Flask(__name__)
    app.secret_key = 'participant-contact-test'
    app.register_blueprint(innovation_blueprint.innovation_bp)
    app.extensions[EXTENSION] = ContactCache(tmp_path / 'contacts.sqlite3')
    app.extensions['innovation_user_token'] = lambda: 'test-user-token'
    monkeypatch.setattr(contact, '_directory', MagicMock(return_value={'小李': 'ou_li'}))
    monkeypatch.setattr(contact.permission_manager, 'get_access_token', lambda: 'test-app-token')
    mock = MagicMock()
    mock.return_value.json.return_value = {'code': 0, 'data': {'user': {
        'open_id': 'ou_li', 'name': '小李', 'nickname': '小梨', 'city': '杭州',
        'avatar': {'avatar_240': 'https://example.com/photo'}, 'leader_user_id': 'ou_boss',
        'department_ids': ['od_dev'], 'mobile': 'private', 'email': 'private'
    }}}
    monkeypatch.setattr(contact.permission_manager, '_feishu_request', mock)
    monkeypatch.setattr(contact.permission_manager, 'get_department_info', lambda uid: {'name': '研发部'})
    monkeypatch.setattr(contact.permission_manager, 'get_user_info_by_user_id',
                        lambda uid: {'name': '小王', 'avatar': {'avatar_72': 'https://example.com/boss'}})
    post = MagicMock()
    monkeypatch.setattr(contact.requests, 'post', post)
    browser = app.test_client()
    with browser.session_transaction() as login:
        login.update(feishu_user_id='ou_wang', feishu_user_name='小王')
    yield browser, post


def test_contact_has_only_card_fields_and_no_message_action(client):
    browser, post = client
    response = browser.post(CONTACT, json={**TARGET, 'open_id': 'ou_fake'})
    assert response.status_code == 200
    assert 'no-store' in response.headers['Cache-Control']
    assert response.json == dict(
        success=True, name='小李', nickname='小梨', open_id='ou_li',
        avatar='https://example.com/photo', city='杭州', department='研发部',
        leader='小王', leader_avatar='https://example.com/boss',
        chat_url='https://applink.feishu.cn/client/chat/open?openId=ou_li')
    assert browser.post('/innovation/api/participant-message', json=TARGET).status_code == 404
    post.assert_not_called()


def test_requires_login_and_valid_contact(client):
    browser, post = client
    for payload in ([], None, {}, {'name': ' '}, {'name': 123}, {'name': 'A' * 81}):
        assert browser.post(CONTACT, json=payload).status_code == 400
    assert browser.post(CONTACT, json=TARGET, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    with browser.session_transaction() as login:
        login.clear()
    assert browser.post(CONTACT, json=TARGET).status_code == 401
    assert browser.post(SCHEDULE, json=TARGET).status_code == 401
    post.assert_not_called()


def test_denies_unverified_or_ambiguous_contact(client):
    browser, _ = client
    contact._directory.return_value = {'小李': 'ou_other'}
    assert browser.post(CONTACT, json=TARGET).status_code == 409
    contact._directory.return_value = {}
    assert browser.post(CONTACT, json=TARGET).status_code == 409
    contact._directory.side_effect = TimeoutError()
    assert browser.post(CONTACT, json=TARGET).status_code == 503


def test_self_only_uses_session(client):
    browser, _ = client
    with browser.session_transaction() as login:
        login['feishu_user_id'] = 'ou_li'
    assert browser.post(CONTACT, json={'me': True}).json['open_id'] == 'ou_li'
    with browser.session_transaction() as login:
        login['feishu_user_id'] = 'dev_admin'
    assert browser.post(CONTACT, json={'me': True}).status_code == 409
    contact._directory.assert_not_called()


def test_calendar_uses_viewer_scope_and_only_exposes_busy_intervals(client):
    browser, post = client
    assert browser.post(SCHEDULE, json={**TARGET, 'open_id': 'ou_wrong'}).status_code == 409
    post.assert_not_called()
    day = contact.datetime.now(contact._BEIJING).date().isoformat()
    post.return_value.json.return_value = {'code': 0, 'data': {'freebusy_list': [{
        'start_time': day + 'T10:00:00+08:00', 'end_time': day + 'T11:00:00+08:00',
        'summary': 'private',
    }]}}
    data = {**TARGET, 'open_id': 'ou_li'}
    assert browser.post(SCHEDULE, json=data).json == {'success': True, 'busy': ['10:00–11:00']}
    assert post.call_args.kwargs['headers']['Authorization'] == 'Bearer test-user-token'
    assert post.call_args.kwargs['json']['user_id'] == 'ou_li'
    post.return_value.json.return_value = {'code': 99}
    assert browser.post(SCHEDULE, json=data).status_code == 403
    with browser.session_transaction() as login:
        login['feishu_user_id'] = 'dev_admin'
    assert browser.post(SCHEDULE, json=data).status_code == 403
    assert post.call_count == 2


def test_card_cache_reuses_verified_fields_and_expires(client, monkeypatch):
    browser, _ = client
    import time
    from innovation import contact_cache
    clock = [time.time()]
    monkeypatch.setattr(contact_cache.time, 'time', lambda: clock[0])
    lookup = contact.permission_manager._feishu_request
    first = browser.post(CONTACT, json=TARGET)
    assert browser.post(CONTACT, json=TARGET).json == first.json
    assert lookup.call_count == 1
    # The name-to-account mapping is still checked on every server request.
    assert contact._directory.call_count == 2
    clock[0] += MAX_AGE + 1
    assert browser.post(CONTACT, json=TARGET).status_code == 200
    assert lookup.call_count == 2


def test_shared_public_card_cache_still_requires_login(client):
    browser, _ = client
    lookup = contact.permission_manager._feishu_request
    assert browser.post(CONTACT, json=TARGET).status_code == 200
    with browser.session_transaction() as login:
        login['feishu_user_id'] = 'ou_another_viewer'
    assert browser.post(CONTACT, json=TARGET).status_code == 200
    assert lookup.call_count == 1
    with browser.session_transaction() as login:
        login.clear()
    assert browser.post(CONTACT, json=TARGET).status_code == 401
    assert lookup.call_count == 1


def test_cached_card_cannot_bypass_changed_or_ambiguous_directory(client):
    browser, _ = client
    assert browser.post(CONTACT, json=TARGET).status_code == 200
    contact._directory.return_value = {}
    assert browser.post(CONTACT, json=TARGET).status_code == 409
    contact._directory.return_value = {'小李': 'ou_new_identity'}
    assert browser.post(CONTACT, json=TARGET).status_code == 409


def test_invalid_profiles_are_not_cached(client):
    browser, _ = client
    lookup = contact.permission_manager._feishu_request
    good = lookup.return_value.json.return_value
    lookup.return_value.json.return_value = {'code': 999}
    assert browser.post(CONTACT, json=TARGET).status_code == 503
    lookup.return_value.json.return_value = good
    assert browser.post(CONTACT, json=TARGET).status_code == 200
    assert lookup.call_count == 2


def test_prewarmed_card_avoids_database_and_feishu_lookups(client):
    browser, _ = client
    import time
    store = browser.application.extensions[EXTENSION]
    fields = browser.post(CONTACT, json=TARGET).json
    store.replace_directory({'小李': 'ou_li', '重名': None}, {'ou_li'}, 'test', time.time())
    contact._directory.reset_mock()
    contact.permission_manager._feishu_request.reset_mock()
    assert browser.post(CONTACT, json=TARGET).json == fields
    contact._directory.assert_not_called()
    contact.permission_manager._feishu_request.assert_not_called()
    assert browser.post(CONTACT, json={'name': '重名'}).status_code == 409
