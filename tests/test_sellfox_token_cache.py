from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "Department" / "流程与AI部" / "ads_monitor_web" / "ads-monitor-web-full-source"
if not MODULE.is_dir():
    MODULE = Path('/app/ads_monitor_web/ads-monitor-web-full-source')
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from sellfox_ads_monitor import MonitorFailure, SellfoxAdsClient
from sellfox_import import Config, SellfoxClient


class SellfoxTokenCacheTests(unittest.TestCase):
    def setUp(self):
        with SellfoxAdsClient._shared_token_lock:
            SellfoxAdsClient._shared_access_tokens.clear()
        self.addCleanup(SellfoxAdsClient._shared_access_tokens.clear)
        self.logger = logging.getLogger(__name__)

    def client(self, secret="secret"):
        client = SellfoxAdsClient("client", secret, self.logger)
        self.addCleanup(client.close)
        return client

    @staticmethod
    def token(token="token", ttl=7200):
        return {"code": 0, "data": {"access_token": token, "expires_in": ttl}}

    def test_two_clients_share_token_but_expired_cache_is_refetched(self):
        first, second = self.client(), self.client()
        with patch('sellfox_import.time.monotonic', return_value=100) as clock, patch.object(
                SellfoxClient, '_request_json', side_effect=[self.token('old'), self.token('fresh')]) as fetch:
            self.assertEqual('old', first.get_token())
            self.assertEqual('old', second.get_token())
            clock.return_value = 371
            self.assertEqual('fresh', second.get_token())
            self.assertEqual('fresh', first.get_token())
        self.assertEqual(2, fetch.call_count)

    def test_short_lifetime_is_respected_instead_of_extended_to_default(self):
        client = self.client()
        with patch('sellfox_import.time.monotonic', return_value=100) as clock, patch.object(
                SellfoxClient, '_request_json', side_effect=[self.token('old', 10), self.token('fresh', 10)]) as fetch:
            self.assertEqual('old', client.get_token())
            clock.return_value = 108
            self.assertEqual('old', client.get_token())
            clock.return_value = 109
            self.assertEqual('fresh', client.get_token())
        self.assertEqual(2, fetch.call_count)

    def test_missing_or_unusual_lifetime_never_causes_indefinite_cache(self):
        for ttl in (None, "invalid", -1, float('nan'), 68518389):
            with self.subTest(ttl=ttl):
                client = self.client(str(ttl))
                with patch('sellfox_import.time.monotonic', return_value=100), patch.object(
                        SellfoxClient, '_request_json', return_value=self.token(ttl=ttl)):
                    client.get_token()
                self.assertGreater(client._access_token_expires_at, 100)
                self.assertLessEqual(client._access_token_expires_at, 400)

    def test_changed_secret_cannot_reuse_prior_credentials_token(self):
        first, second = self.client('first-secret'), self.client('second-secret')
        with patch.object(SellfoxClient, '_request_json', side_effect=[self.token('one'), self.token('two')]) as fetch:
            self.assertEqual('one', first.get_token())
            self.assertEqual('two', second.get_token())
        self.assertEqual(2, fetch.call_count)

    def test_invalidation_is_visible_to_other_live_instances(self):
        first, second = self.client(), self.client()
        with patch.object(SellfoxClient, '_request_json', side_effect=[self.token('old'), self.token('new')]) as fetch:
            self.assertEqual('old', first.get_token())
            self.assertEqual('old', second.get_token())
            first.invalidate_token('old')
            self.assertEqual('new', second.get_token())
            self.assertEqual('new', first.get_token())
        self.assertEqual(2, fetch.call_count)

    def test_late_rejection_of_old_token_does_not_evict_new_shared_token(self):
        first, second = self.client(), self.client()
        with patch.object(SellfoxClient, '_request_json', side_effect=[self.token('old'), self.token('new')]) as fetch:
            first.get_token()
            second.get_token()
            first.invalidate_token('old')
            self.assertEqual('new', first.get_token())
            second.invalidate_token('old')
            self.assertEqual('new', second.get_token())
        self.assertEqual(2, fetch.call_count)

    def test_simultaneous_clients_fetch_shared_token_once(self):
        first, second = self.client(), self.client()
        barrier = Barrier(2)
        def get(client):
            barrier.wait(timeout=3)
            return client.get_token()
        with patch.object(SellfoxClient, '_request_json', return_value=self.token()) as fetch:
            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(['token', 'token'], list(executor.map(get, (first, second))))
        fetch.assert_called_once()

    def test_read_requests_recover_once_from_explicit_auth_rejection(self):
        client = self.client()
        client._throttle = Mock()
        with patch.object(client, '_signed_params', side_effect=[{'access_token':'old'}, {'access_token':'new'}]), patch.object(
                client, '_request_json', side_effect=[{'code':40001}, {'code':0,'data':{'items':[]}}]) as send, patch.object(
                client, 'invalidate_token') as invalidate:
            self.assertEqual({'items':[]}, client.post_data('/read', {}, 'read'))
        self.assertEqual(2, send.call_count)
        invalidate.assert_called_once_with('old')

    def test_read_request_stops_if_new_token_is_also_rejected(self):
        client = self.client()
        client._throttle = Mock()
        with patch.object(client, '_signed_params', return_value={'access_token':'token'}), patch.object(
                client, '_request_json', return_value={'code':40001}) as send:
            with self.assertRaises(MonitorFailure):
                client.post_data('/read', {}, 'read')
        self.assertEqual(2, send.call_count)

    def test_http_401_with_explicit_token_code_reaches_auth_recovery(self):
        client = self.client()
        client.session.request = Mock(return_value=Mock(status_code=401))
        client.session.request.return_value.json.return_value = {'code':40001}
        self.assertEqual({'code':40001}, client._request_json('POST', 'https://example.test/read', purpose='read'))


if __name__ == '__main__':
    unittest.main()
