from unittest.mock import Mock

from flask import g, session

import app as site
from integrations.feishu.avatars import feishu_avatar_url


def test_avatar_prefers_small_https_photo():
    assert feishu_avatar_url('https://example.org/head') == 'https://example.org/head'
    assert feishu_avatar_url({'avatar_72': 'http://invalid', 'avatar_240': 'https://example.org/240'}) == 'https://example.org/240'
    assert feishu_avatar_url({'avatar_240': 'https://example.org/240', 'avatar_72': 'https://example.org/72'}) == 'https://example.org/72'
    assert not feishu_avatar_url('javascript:invalid')


def test_avatar_lookup_uses_only_the_current_identity(monkeypatch):
    lookup = Mock(return_value={'avatar': {'avatar_72': 'https://example.org/photo'}})
    monkeypatch.setattr(site.permission_manager, 'get_user_info_by_user_id', lookup)
    with site.app.test_request_context('/api/dashboard/avatar?open_id=ou_other'):
        assert site.dashboard_avatar()[1] == 401
        lookup.assert_not_called()
        session.update(feishu_user_id='ou_real', feishu_user_name='王明')
        response = site.dashboard_avatar()
        assert response.json == {'userKey': 'ou_real', 'avatar': 'https://example.org/photo'}
        assert response.cache_control.no_store
        lookup.assert_called_once_with('ou_real')

        g.permission_debug_state = {'user_name': '李华', 'user_open_id': 'ou_target'}
        assert site.dashboard_avatar().json['userKey'] == '李华'
        lookup.assert_called_with('ou_target')
        assert 'title="李华"' in site.dashboard().get_data(as_text=True)


def test_avatar_fallback_never_borrows_the_operator_photo(monkeypatch):
    lookup = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(site.permission_manager, 'get_user_info_by_user_id', lookup)
    with site.app.test_request_context('/api/dashboard/avatar'):
        session.update(feishu_user_id='dev_admin', feishu_avatar='https://example.org/stale')
        assert site.dashboard_avatar().json['avatar'] == ''
        g.permission_debug_state = {'user_name': '李华'}
        assert site.dashboard_avatar().json['avatar'] == ''
        lookup.assert_not_called()
        g.permission_debug_state['user_open_id'] = 'ou_target'
        assert site.dashboard_avatar().json['avatar'] == ''
        lookup.assert_called_once_with('ou_target')
