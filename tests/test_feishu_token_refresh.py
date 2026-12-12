from contextlib import closing
from functools import partial
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from flask import Flask, request, session

from core.permissions.department_permissions import FeishuPermissionManager, get_feishu_auth_url
from integrations.feishu import session_identity
from integrations.feishu.token_refresh import refresh_due_tokens, refresh_claim
from integrations.feishu.token_store import SessionTokenStore, token_store


class FeishuTokenRefreshTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'tokens.sqlite3'
        self.app = Flask(__name__)
        self.app.secret_key = 'test-refresh-encryption-key'
        self.app.testing = True
        self.app.config['FEISHU_USER_TOKEN_STORE_PATH'] = str(self.path)
        self.cache = {}
        common = dict(_feishu_user_token_cache=self.cache, _feishu_user_token_cache_lock=Lock(), session=session)
        self.clear = partial(session_identity._clear_feishu_user_access_token, **common)
        self.set = partial(session_identity._set_feishu_user_access_token, **common,
                           _FEISHU_USER_TOKEN_DEFAULT_TTL_SECONDS=7200,
                           _clear_feishu_user_access_token=self.clear, secrets=secrets, time=time)
        self.get = partial(session_identity._get_feishu_user_access_token, **common,
                           _set_feishu_user_access_token=self.set, time=time)
        self.manager = Mock()
        self.manager.refresh_user_access_token.return_value = {
            'ok': True, 'data': {'access_token': 'new-access', 'expires_in': 7200,
                                'refresh_token': 'new-refresh', 'refresh_token_expires_in': 604800}}
        self.app.extensions['feishu_token_refresh_manager'] = self.manager

    def login(self, ttl=60):
        session['feishu_user_id'] = 'ou_one'
        self.set('old-access', ttl, refresh_token='old-refresh', refresh_expires_in=604800)
        return session['feishu_user_token_ref']

    def test_refresh_credentials_encrypted_and_not_in_cookie(self):
        with self.app.test_request_context('/'):
            ref = self.login()
            cookie = self.app.session_interface.get_signing_serializer(self.app).dumps(dict(session))
            self.assertLess(len(cookie), 500)
            self.assertNotIn('refresh_token', session)
            self.assertEqual('old-access', self.get())
            self.assertEqual('old-refresh', token_store().session(ref, 'ou_one')['refresh_token'])
        for secret in (b'old-refresh', b'old-access', ref.encode(), b'ou_one'):
            self.assertNotIn(secret, self.path.read_bytes())

    def test_background_refresh_runs_without_request_and_cookie_reference_is_stable(self):
        with self.app.test_request_context('/'):
            ref = self.login()
        with self.app.app_context():
            self.assertEqual(1, refresh_due_tokens(self.manager))
        self.manager.refresh_user_access_token.assert_called_once_with('old-refresh')
        with self.app.test_request_context('/'):
            session.update(feishu_user_id='ou_one', feishu_user_token_ref=ref)
            self.assertEqual('new-access', self.get())
            self.assertEqual(ref, session['feishu_user_token_ref'])
            self.assertEqual('new-refresh', token_store().session(ref, 'ou_one')['refresh_token'])
        # A restart reads the renewed token and does not revive the consumed token.
        restarted = SessionTokenStore(self.path, self.app.secret_key,
                                      namespace=self._namespace())
        self.assertEqual('new-access', restarted.get(ref, 'ou_one')['token'])

    @staticmethod
    def _namespace():
        from secret_settings import FEISHU_CONFIG
        return str(FEISHU_CONFIG.get('app_id') or '')

    def test_fresh_credentials_do_not_trigger_unnecessary_refresh(self):
        with self.app.test_request_context('/'):
            self.login(ttl=7200)
        with self.app.app_context():
            self.assertEqual(0, refresh_due_tokens(self.manager))
        self.manager.refresh_user_access_token.assert_not_called()

    def test_expired_access_token_recovers_after_restart_using_refresh(self):
        now = time.time()
        with self.app.test_request_context('/'):
            self.login()
            self.cache.clear()
            with patch('time.time', return_value=now + 120):
                self.assertEqual('new-access', self.get())
        self.manager.refresh_user_access_token.assert_called_once_with('old-refresh')

    def test_multiple_processes_cannot_consume_same_refresh_token(self):
        with self.app.test_request_context('/'):
            self.login()
            first = token_store()
            second = SessionTokenStore(self.path, self.app.secret_key, self._namespace())
            claim = first.claim_refreshes()[0]
            self.assertEqual([], second.claim_refreshes())
            refresh_claim(first, claim, self.manager)
            self.assertEqual([], second.claim_refreshes())

    def test_logout_during_refresh_cannot_recreate_session(self):
        with self.app.test_request_context('/'):
            ref = self.login()
            store = token_store()
            claim = store.claim_refreshes()[0]
            self.clear()
            self.assertFalse(refresh_claim(store, claim, self.manager))
            self.assertIsNone(store.session(ref, 'ou_one'))
            self.assertEqual('', self.get())

    def test_revoked_refresh_removes_memory_token_as_well(self):
        self.manager.refresh_user_access_token.return_value = {'ok': False, 'permanent': True}
        with self.app.test_request_context('/'):
            ref = self.login()
            refresh_due_tokens(self.manager)
            self.assertEqual('', self.get())
            self.assertNotIn(ref, self.cache)
            self.assertNotIn('feishu_user_token_ref', session)

    def test_network_failure_keeps_original_expiry_and_backs_off(self):
        self.manager.refresh_user_access_token.return_value = {'ok': False, 'permanent': False}
        with self.app.test_request_context('/'):
            ref = self.login(ttl=200)
            original = token_store().get(ref, 'ou_one')
            refresh_due_tokens(self.manager)
            self.assertEqual('old-access', self.get())
            self.assertEqual(original['expires_at'], token_store().get(ref, 'ou_one')['expires_at'])
            refresh_due_tokens(self.manager)
            self.manager.refresh_user_access_token.assert_called_once()

    def test_wrong_owner_and_wrong_app_cannot_refresh_or_read(self):
        with self.app.test_request_context('/'):
            ref = self.login()
            session['feishu_user_id'] = 'ou_two'
            self.assertEqual('', self.get())
            self.assertIsNone(SessionTokenStore(self.path, self.app.secret_key, 'different-app').get(ref, 'ou_one'))
        self.manager.refresh_user_access_token.assert_not_called()

    def test_session_limit_cannot_be_extended_by_plaintext_expiry_column(self):
        now = time.time()
        store = SessionTokenStore(self.path, 'test-key')
        store.put('reference', 'access', now + 7200, 'owner', refresh_token='refresh',
                  refresh_expires_at=now + 604800, session_expires_at=now + 3600)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute('UPDATE session_tokens SET expires_at=?', (now + 9999999,))
        with patch('time.time', return_value=now + 3601):
            self.assertIsNone(store.get('reference', 'owner'))
            self.assertEqual([], store.claim_refreshes())

    def test_legacy_schema_is_migrated_without_changing_ciphertext_or_expiry(self):
        store = SessionTokenStore(self.path, 'legacy-key')
        import json
        expiry = time.time() + 3600
        encrypted = store.cipher.encrypt(json.dumps({'reference': 'ref', 'owner': 'owner',
                                                    'token': 'legacy', 'expires_at': expiry}).encode())
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute('CREATE TABLE session_tokens (reference_hash TEXT PRIMARY KEY, encrypted BLOB NOT NULL, expires_at REAL NOT NULL)')
            connection.execute('INSERT INTO session_tokens VALUES (?, ?, ?)', (store._key('ref'), encrypted, expiry))
        self.assertEqual({'token': 'legacy', 'expires_at': expiry}, store.get('ref', 'owner'))
        self.assertEqual([], store.claim_refreshes())

    def test_stale_lease_cannot_overwrite_newer_rotation(self):
        now = time.time()
        with self.app.test_request_context('/'):
            ref = self.login()
            store = token_store()
            stale = store.claim_refreshes()[0]
            with patch('time.time', return_value=now + 100):
                current = store.claim_refreshes()[0]
                self.assertTrue(refresh_claim(store, current, self.manager))
                self.assertFalse(store.complete_refresh(stale, 'stale', now + 9999, 'stale-refresh', now + 99999))
                self.assertEqual('new-access', store.get(ref, 'ou_one')['token'])

    def test_offline_scope_is_opt_in_to_preserve_existing_login(self):
        with self.app.test_request_context('/'):
            with patch.dict('os.environ', {'FEISHU_OFFLINE_ACCESS_ENABLED': '0'}):
                scopes = parse_qs(urlsplit(get_feishu_auth_url()).query)['scope'][0].split()
                self.assertNotIn('offline_access', scopes)
            with patch.dict('os.environ', {'FEISHU_OFFLINE_ACCESS_ENABLED': '1'}):
                scopes = parse_qs(urlsplit(get_feishu_auth_url()).query)['scope'][0].split()
                self.assertIn('offline_access', scopes)

    def test_http_refresh_request_and_permanent_error_classification(self):
        manager = FeishuPermissionManager()
        response = Mock()
        response.json.return_value = {'code': 20037, 'refresh_token': 'never-log-this'}
        with patch.object(manager, '_feishu_request', return_value=response) as call:
            self.assertEqual({'ok': False, 'permanent': True, 'code': 20037},
                             manager.refresh_user_access_token('refresh'))
        self.assertEqual('refresh_token', call.call_args.kwargs['json']['grant_type'])

    def test_same_user_old_header_does_not_destroy_rotated_session(self):
        manager = Mock()
        manager.get_user_info_by_token.return_value = {'open_id': 'ou_one', 'name': 'User'}
        bind, clear = Mock(), Mock()
        with self.app.test_request_context('/', headers={'X-Lark-User-Access-Token': 'old-access'}):
            session.update(feishu_user_id='ou_one', feishu_identity_app_id='app-one')
            result = session_identity._sync_feishu_identity_via_current_app(
                True, FEISHU_CONFIG={'app_id': 'app-one'}, _bind_feishu_session=bind,
                _clear_feishu_identity_session=clear, _debug_log_elapsed=Mock(),
                _get_feishu_user_access_token=lambda: 'new-access', _safe_debug_print=Mock(),
                permission_manager=manager, request=request, session=session, time=time)
        self.assertEqual('new-access', result['user_access_token'])
        bind.assert_not_called()
        clear.assert_not_called()


if __name__ == '__main__':
    unittest.main()
