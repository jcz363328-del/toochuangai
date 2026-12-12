from contextlib import closing
from datetime import datetime
from functools import partial
import inspect
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock
import time
import unittest
from unittest.mock import Mock, patch

from flask import Flask, jsonify, redirect, request, session, url_for

from core.permissions.department_permissions import FeishuPermissionManager
from integrations.feishu import callback_routes, session_identity
from integrations.feishu.token_store import SessionTokenStore


class FeishuEntryPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'tokens.sqlite3'
        self.app = Flask(__name__)
        self.app.secret_key = 'entry-performance-test-key'
        self.app.testing = True
        self.app.config['FEISHU_USER_TOKEN_STORE_PATH'] = str(self.path)
        self.app.add_url_rule('/dashboard', 'dashboard', lambda: '')
        self.app.add_url_rule('/feishu/auth', 'feishu_auth', lambda: '')
        self.cache = {}
        self.lock = Lock()
        common = dict(_feishu_user_token_cache=self.cache, _feishu_user_token_cache_lock=self.lock,
                      session=session)
        self.clear_token = partial(session_identity._clear_feishu_user_access_token, **common)
        self.set_token = partial(session_identity._set_feishu_user_access_token, **common,
                                 _FEISHU_USER_TOKEN_DEFAULT_TTL_SECONDS=7200,
                                 _clear_feishu_user_access_token=self.clear_token,
                                 secrets=secrets, time=time)
        self.get_token = partial(session_identity._get_feishu_user_access_token, **common,
                                 _set_feishu_user_access_token=self.set_token, time=time)

    def test_login_survives_memory_cache_loss_and_cookie_stays_small(self):
        with self.app.test_request_context('/'):
            session['feishu_user_id'] = 'ou_one'
            token = 'test-long-access-token-' * 300
            self.set_token(token, 60)
            reference = session['feishu_user_token_ref']
            expiry = self.cache[reference]['expires_at']
            cookie = self.app.session_interface.get_signing_serializer(self.app).dumps(dict(session))
            self.assertLess(len(cookie), 500)
            self.assertNotIn('feishu_user_access_token', session)
            self.cache.clear()
            self.assertEqual(token, self.get_token())
            self.assertEqual(expiry, self.cache[reference]['expires_at'])
            self.assertNotIn(token.encode(), self.path.read_bytes())
            self.assertNotIn(reference.encode(), self.path.read_bytes())

    def test_token_can_be_loaded_by_new_store_instance_and_is_owner_bound(self):
        first = SessionTokenStore(self.path, self.app.secret_key)
        first.put('reference', 'secret-token', time.time() + 60, 'ou_one')
        restarted = SessionTokenStore(self.path, self.app.secret_key)
        self.assertEqual('secret-token', restarted.get('reference', 'ou_one')['token'])
        self.assertIsNone(restarted.get('reference', 'ou_two'))
        self.assertIsNone(SessionTokenStore(self.path, 'rotated-key').get('reference', 'ou_one'))

    def test_logout_removes_persistent_token_and_memory_entry(self):
        with self.app.test_request_context('/'):
            session['feishu_user_id'] = 'ou_one'
            self.set_token('secret-token', 60)
            reference = session['feishu_user_token_ref']
            self.clear_token()
            self.assertNotIn('feishu_user_token_ref', session)
            self.assertNotIn(reference, self.cache)
            self.assertIsNone(SessionTokenStore(self.path, self.app.secret_key).get(reference, 'ou_one'))

    def test_expiry_and_ciphertext_tampering_cannot_restore_login(self):
        store = SessionTokenStore(self.path, self.app.secret_key)
        store.put('expired', 'secret-token', time.time() - 1, 'ou_one')
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute('UPDATE session_tokens SET expires_at = ?', (time.time() + 600,))
        self.assertIsNone(store.get('expired', 'ou_one'))
        store.put('one', 'one-token', time.time() + 60, 'ou_one')
        store.put('two', 'two-token', time.time() + 60, 'ou_one')
        with closing(sqlite3.connect(self.path)) as connection, connection:
            cipher = connection.execute('SELECT encrypted FROM session_tokens WHERE reference_hash = ?',
                                        (store._key('one'),)).fetchone()[0]
            connection.execute('UPDATE session_tokens SET encrypted = ? WHERE reference_hash = ?',
                               (cipher, store._key('two')))
        self.assertIsNone(store.get('two', 'ou_one'))

    def test_expired_restored_session_is_removed_without_extending_lifetime(self):
        with self.app.test_request_context('/'):
            session['feishu_user_id'] = 'ou_one'
            self.set_token('secret-token', 60)
            self.cache.clear()
            with patch('time.time', return_value=time.time() + 120):
                self.assertEqual('', self.get_token())
            self.assertNotIn('feishu_user_token_ref', session)

    def test_storage_outage_keeps_existing_in_process_login_behavior(self):
        with self.app.test_request_context('/'):
            session['feishu_user_id'] = 'ou_one'
            with patch.object(SessionTokenStore, 'put', side_effect=sqlite3.OperationalError('unavailable')):
                with self.assertLogs(self.app.logger, level='WARNING'):
                    self.set_token('secret-token', 60)
            self.assertEqual('secret-token', self.get_token())

    def callback(self, manager):
        dependencies = {name: Mock() for name in inspect.signature(callback_routes.feishu_callback).parameters}
        dependencies.update(FEISHU_CONFIG={}, permission_manager=manager, datetime=datetime,
                            jsonify=jsonify, redirect=redirect, request=request, session=session, url_for=url_for)
        return callback_routes.feishu_callback(**dependencies)

    def test_secure_login_returns_to_https_after_legacy_http_callback(self):
        origin = 'https://www.example.test:8000'
        manager = Mock()
        manager.get_user_info_by_code.return_value = {'open_id': 'ou_one'}
        with patch.dict('os.environ', {'TC_HTTPS_ORIGIN': origin}):
            with self.app.test_request_context('/feishu/auth?next=/innovation/', base_url=origin):
                callback_routes.feishu_auth(lambda: 'https://accounts.feishu.cn/authorize', redirect, request, session)
                state = dict(session)
            with self.app.test_request_context('/feishu/callback?code=test&state=tuchuang_ai_system', base_url='http://www.example.test:8000'):
                session.update(state)
                response = self.callback(manager)
                self.assertEqual(response.location, origin + '/innovation/')
                self.assertNotIn('post_auth_origin', session)

    def test_http_login_stays_http_and_redirect_cannot_use_a_foreign_host(self):
        manager = Mock()
        manager.get_user_info_by_code.return_value = {'open_id': 'ou_one'}
        with patch.dict('os.environ', {'TC_HTTPS_ORIGIN': 'https://www.example.test:8000'}):
            with self.app.test_request_context('/feishu/auth?next=//elsewhere.test', base_url='http://www.example.test:8000'):
                callback_routes.feishu_auth(lambda: '/authorize', redirect, request, session)
                self.assertNotIn('post_auth_origin', session)
                self.assertNotIn('post_auth_redirect', session)
            with self.app.test_request_context('/feishu/callback?code=test&state=tuchuang_ai_system'):
                session['post_auth_redirect'] = '//elsewhere.test'
                response = self.callback(manager)
                self.assertEqual(response.location, '/dashboard')

    def test_callback_redirects_without_waiting_for_department_or_permission_backends(self):
        manager = Mock()
        manager.get_user_info_by_code.return_value = {'open_id': 'ou_one', 'user_access_token': 'token'}
        manager.get_user_departments.side_effect = AssertionError('callback must not fetch departments')
        manager.get_user_accessible_functions.side_effect = AssertionError('callback must not preload navigation')
        with self.app.test_request_context('/feishu/callback?code=test&state=tuchuang_ai_system'):
            response = self.callback(manager)
        self.assertEqual(302, response.status_code)
        self.assertTrue(response.location.endswith('/dashboard'))
        manager.get_user_info_by_code.assert_called_once_with('test')
        manager.get_user_departments.assert_not_called()
        manager.get_user_accessible_functions.assert_not_called()

    def test_invalid_authorization_code_still_starts_fresh_authorization(self):
        manager = Mock()
        manager.get_user_info_by_code.return_value = None
        with self.app.test_request_context('/feishu/callback?code=used&state=tuchuang_ai_system'):
            response = self.callback(manager)
        self.assertEqual(302, response.status_code)
        self.assertIn('/feishu/auth?force=1', response.location)

    def test_permission_context_is_reused_only_inside_one_request_and_clear_invalidates(self):
        manager = FeishuPermissionManager()
        rows = {'one': {'function_name': 'one', 'bumen': 'all'},
                'two': {'function_name': 'two', 'bumen': 'all'}}
        departments = [{'name': '测试部门', 'department_id': 'test'}]
        with patch.object(manager, 'get_permission_records', return_value=rows), patch.object(
            manager, 'get_user_permission_overrides', return_value={}
        ), patch.object(
            manager, 'get_user_departments', return_value=departments
        ) as fetch:
            with self.app.test_request_context('/'):
                session['feishu_user_id'] = 'ou_one'
                self.assertTrue(manager.check_user_permission('ou_one', 'one')[0])
                self.assertTrue(manager.check_user_permission('ou_one', 'two')[0])
                self.assertEqual(1, fetch.call_count)
                manager.clear_cache('ou_one')
                self.assertTrue(manager.check_user_permission('ou_one', 'one')[0])
                self.assertEqual(2, fetch.call_count)
            with self.app.test_request_context('/'):
                self.assertTrue(manager.check_user_permission('ou_one', 'one')[0])
                self.assertEqual(3, fetch.call_count)

    def test_verified_identity_is_reused_for_permissions_without_polluting_contact_cache(self):
        manager = FeishuPermissionManager()
        manager.remember_authenticated_user({'open_id': 'ou_one', 'name': '张三',
                                             'email': 'one@example.test', 'user_access_token': 'secret'})
        with self.app.test_request_context('/'):
            with patch.object(manager, 'get_user_info_by_user_id', side_effect=AssertionError('identity already known')):
                self.assertEqual({'ou_one', '张三', 'one@example.test'}, manager._permission_user_identities('ou_one'))
        self.assertNotIn('ou_one', manager._user_info_cache)
        self.assertNotIn('secret', str(manager._authenticated_identity_cache))

    def check_token_header(self, header_token, bound_app='app-one', header_subject='ou_one'):
        dependencies = {name: Mock() for name in inspect.signature(session_identity.check_feishu_user).parameters}
        manager = Mock()
        manager.get_user_info_by_token.return_value = {'open_id': header_subject}
        bind, clear = Mock(), Mock()
        sync = partial(session_identity._sync_feishu_identity_via_current_app,
            FEISHU_CONFIG={'app_id': 'app-one'}, _bind_feishu_session=bind,
            _clear_feishu_identity_session=clear, _debug_log_elapsed=Mock(),
            _get_feishu_user_access_token=lambda: 'same-token', _safe_debug_print=Mock(),
            permission_manager=manager, request=request, session=session, time=time)
        tracked_sync = Mock(side_effect=sync)
        dependencies.update(app=self.app, env=lambda *args: '0', is_local_superadmin=lambda: False,
            request=request, session=session, time=time, jsonify=jsonify, redirect=redirect, url_for=url_for,
            _get_feishu_user_access_token=lambda: 'same-token',
            _sync_feishu_identity_via_current_app=tracked_sync)
        with self.app.test_request_context('/dashboard', base_url='https://example.test',
                headers={'X-Lark-User-Access-Token': header_token}):
            session.update(feishu_user_id='ou_one', feishu_identity_app_id=bound_app)
            session_identity.check_feishu_user(**dependencies)
        return manager, bind, clear, tracked_sync

    def test_unchanged_feishu_header_reuses_bound_identity_without_clearing_permissions(self):
        manager, bind, clear, sync = self.check_token_header('same-token')
        sync.assert_called_once_with(force_refresh=False)
        manager.get_user_info_by_token.assert_not_called()
        bind.assert_not_called()
        clear.assert_not_called()

    def test_different_user_header_token_is_still_verified_and_rebound(self):
        manager, bind, clear, sync = self.check_token_header('different-token', header_subject='ou_two')
        sync.assert_called_once_with(force_refresh=True)
        manager.get_user_info_by_token.assert_called_once_with('different-token')
        clear.assert_called_once_with()
        bind.assert_called_once()

    def test_same_token_from_different_app_still_requires_verification(self):
        manager, bind, clear, sync = self.check_token_header('same-token', bound_app='other-app')
        manager.get_user_info_by_token.assert_called_once_with('same-token')
        bind.assert_called_once()


if __name__ == '__main__':
    unittest.main()
