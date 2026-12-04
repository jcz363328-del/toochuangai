import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as site
import daily_replenishment_tiktok as tiktok
from Department.内容生产工厂.tiktok_purchase_recommendation import normalize_params, recommend_purchase


URL = '/api/ai/daily-replenishment-tiktok/parameters'
DEFAULTS = {'target_a': 65, 'target_b': 55, 'target_c': 50, 'target_d': 45, 'target_u': 45}


class TikTokTargetParameterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        patches = [
            patch.dict(site.app.config, TESTING=True, DAILY_REPLENISHMENT_TIKTOK_OUTPUT_DIR=directory.name),
            patch.object(site.permission_manager, 'check_user_permission', return_value=(True, 'test')),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.client = site.app.test_client()
        self.login('one')

    def login(self, account):
        with self.client.session_transaction() as session:
            session.clear()
            session.update(feishu_user_id='dev_tk_targets_' + account,
                           feishu_user_name='测试运营', local_dev_identity_override=True)

    def test_defaults_and_saved_targets_survive_new_client_and_are_account_scoped(self):
        response = self.client.get(URL)
        self.assertEqual(DEFAULTS, response.get_json()['parameters'])
        self.assertEqual('no-store', response.headers['Cache-Control'])
        values = dict(DEFAULTS, target_a=80, target_d=60, target_u=55)
        self.assertEqual(values, self.client.put(URL, json=values).get_json()['parameters'])
        self.client = site.app.test_client()
        self.login('one')
        self.assertEqual(values, self.client.get(URL).get_json()['parameters'])
        self.login('two')
        self.assertEqual(DEFAULTS, self.client.get(URL).get_json()['parameters'])

    def test_invalid_parameters_are_rejected_without_changing_saved_values(self):
        self.client.put(URL, json=DEFAULTS)
        for bad in [0, -1, 366, 1.5, True, '80', None]:
            with self.subTest(bad=bad):
                self.assertEqual(400, self.client.put(URL, json=dict(DEFAULTS, target_a=bad)).status_code)
                self.assertEqual(DEFAULTS, self.client.get(URL).get_json()['parameters'])
        self.assertEqual(400, self.client.put(URL, json={'target_a': 80}).status_code)

    def test_anonymous_parameter_access_requires_login(self):
        with site.app.test_request_context(URL):
            response, status = tiktok.purchase_parameters.__wrapped__()
            self.assertEqual(401, status)

    def test_target_override_changes_recommendation_and_preserves_existing_triggers(self):
        source = {'trigger_a': 58, 'target_b': 55, 'trend_enabled': False}
        with patch.object(tiktok.base, '_read_generation_parameters', return_value=source):
            settings = tiktok._settings(overrides={'target_a': 80})
        params = normalize_params(settings['parameters'])
        self.assertEqual(80, params['target_a'])
        self.assertEqual(58, params['trigger_a'])
        self.assertNotIn('target_a', source)
        row = {'分类': 'A', '日均销量': 10, '总库存': 100}
        self.assertEqual(700, recommend_purchase(row, [], params)[0])
        self.assertEqual(550, recommend_purchase(row, [], normalize_params(source))[0])

    def test_refresh_applies_saved_targets_and_form_overrides_to_background_generation(self):
        saved = dict(DEFAULTS, target_a=80)
        self.client.put(URL, json=saved)
        dataset = {
            'main': {'columns': ['运营', '店铺', '分类', 'SKU'], 'rows': [], 'generation': {}},
            'sheets': {name: {'columns': ['SKU'], 'rows': []} for name in tiktok.SHEET_ORDER[1:]},
        }
        access = {'can_write': True, 'read_stores': {'1'}, 'write_stores': {'1'}}
        with patch.object(tiktok, 'scoped_query_executor', return_value=(None, access)), \
             patch.object(tiktok, 'resolve_source_path', return_value=None), \
             patch.object(tiktok._refresh_executor, 'submit', side_effect=lambda job: job()), \
             patch.object(tiktok, 'generate_tiktok_dataset', return_value=dataset) as generate:
            response = self.client.post('/api/ai/daily-replenishment-tiktok/refresh', data={'target_d': '60.0'})
            self.assertEqual(202, response.status_code)
            self.assertEqual(dict(saved, target_d=60), generate.call_args.kwargs['overrides'])
            result = self.client.get('/api/ai/daily-replenishment-tiktok/refresh/' + response.get_json()['jobId'])
            self.assertTrue(result.get_json()['success'])
            generate.reset_mock()
            response = self.client.post('/api/ai/daily-replenishment-tiktok/refresh', data={'target_a': '80.5'})
            self.assertEqual(400, response.status_code)
            generate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
