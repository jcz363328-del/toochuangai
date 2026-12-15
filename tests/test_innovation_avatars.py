from unittest.mock import MagicMock

import pytest
from flask import Flask

from innovation import innovation_blueprint, participant_avatars as avatars


@pytest.fixture
def client():
    app = Flask(__name__)
    app.secret_key = 'avatar-test'
    app.register_blueprint(innovation_blueprint.innovation_bp)
    return app.test_client()


URL = '/innovation/api/participant-avatars'


def test_requires_login_and_limits(client):
    assert client.post(URL, json={}).status_code == 401
    with client.session_transaction() as login:
        login.update(feishu_user_id='ou_me')
    for names in (['a'] * 21, [123], 'name', ['a' * 81]):
        assert client.post(URL, json={'names': names}).status_code == 400


def test_directory_and_avatar_filter(client, monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = (1,)
    cursor.fetchall.side_effect = [
        [('甲', 'ou_a'), ('乙', 'ou_b'), ('乙', 'ou_c'), ('丙', 'od_d')],
        [('丙', 'ou_d'), ('丁', 'ou_e')],
    ]
    monkeypatch.setattr(avatars.pytds, 'connect', lambda **kwargs: connection)
    monkeypatch.setattr(avatars, 'sql_server_config', lambda: {})
    def lookup(uid):
        if uid == 'ou_e':
            raise TimeoutError()
        return {'name': '甲', 'avatar': {'avatar_72': 'https://example.com/a'}, 'email': 'private'}
    mock = MagicMock(side_effect=lookup)
    monkeypatch.setattr(avatars.permission_manager, 'get_user_info_by_user_id', mock)
    with client.session_transaction() as login:
        login.update(feishu_user_id='ou_me', feishu_avatar='https://example.com/me')
    response = client.post(URL, json={'me': True, 'names': list('甲甲乙丙丁')})
    assert response.json == {'me': 'https://example.com/me', 'avatars': {'甲': 'https://example.com/a'}}
    assert sorted(call.args[0] for call in mock.call_args_list) == ['ou_a', 'ou_d', 'ou_e']


def test_self_lookup_when_directory_unavailable(client, monkeypatch):
    with client.session_transaction() as login:
        login.update(feishu_user_id='ou_me')
    monkeypatch.setattr(avatars, '_directory', MagicMock(side_effect=TimeoutError()))
    monkeypatch.setattr(avatars.permission_manager, 'get_user_info_by_user_id',
                        lambda uid: {'avatar': {'avatar_240': 'https://example.com/' + uid}})
    response = client.post(URL, json={'me': True, 'names': ['甲']})
    assert response.json == {'me': 'https://example.com/ou_me', 'avatars': {}}


def test_daily_cache_supplies_avatars_without_sql_or_feishu(client, monkeypatch, tmp_path):
    from innovation.contact_cache import ContactCache, EXTENSION
    store = ContactCache(tmp_path / 'contacts.sqlite3')
    store.replace_directory({'甲': 'ou_a'}, {'ou_a'}, 'cycle')
    store.save('ou_a', dict(open_id='ou_a', name='甲', avatar='https://example.com/cached'))
    client.application.extensions[EXTENSION] = store
    sql = MagicMock(side_effect=AssertionError('Must not query SQL for a prewarmed person'))
    lookup = MagicMock(side_effect=AssertionError('Must not query Feishu for a prewarmed person'))
    monkeypatch.setattr(avatars.pytds, 'connect', sql)
    monkeypatch.setattr(avatars.permission_manager, 'get_user_info_by_user_id', lookup)
    with client.session_transaction() as login:
        login['feishu_user_id'] = 'ou_viewer'
    response = client.post(URL, json={'names': ['甲']})
    assert response.json == {'me': '', 'avatars': {'甲': 'https://example.com/cached'}}
    sql.assert_not_called()
    lookup.assert_not_called()
