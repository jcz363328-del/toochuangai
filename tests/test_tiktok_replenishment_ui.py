import tempfile
import unittest
from unittest.mock import patch
import app as app_module


class TikTokPreferencesTests(unittest.TestCase):
    def test_preferences_persist_and_are_isolated_by_user(self):
        app = app_module.app
        key = 'DAILY_REPLENISHMENT_TIKTOK_OUTPUT_DIR'
        original = app.config.get(key)
        try:
            with tempfile.TemporaryDirectory() as directory:
                app.config[key] = directory
                client = app.test_client()
                with client.session_transaction() as session:
                    session['feishu_user_id'] = 'dev_tiktok_preferences'
                url = '/api/ai/daily-replenishment-tiktok/preferences'
                payload = {'version': 1, 'sheets': {'日常补货': {'order': ['SKU', '@status'], 'hidden': ['备注'], 'filters': {'SKU': ['A']}}}}
                with patch.object(app_module.permission_manager, 'check_user_permission', return_value=(True, 'test')):
                    self.assertEqual(200, client.put(url, json=payload).status_code)
                    client = app.test_client()
                    with client.session_transaction() as session:
                        session['feishu_user_id'] = 'dev_tiktok_preferences'
                    response = client.get(url)
                    self.assertEqual(payload, response.get_json()['preferences'])
                    self.assertEqual('no-store', response.headers['Cache-Control'])
                    self.assertEqual(400, client.put(url, json={'version': 2}).status_code)
                    self.assertEqual(payload, client.get(url).get_json()['preferences'])
                    with client.session_transaction() as session:
                        session['feishu_user_id'] = 'dev_other_tiktok_preferences'
                    self.assertIsNone(client.get(url).get_json()['preferences'])
        finally:
            if original is None:
                app.config.pop(key, None)
            else:
                app.config[key] = original
