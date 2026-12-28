"""Exercise reward routes against a disposable database, without importing app.py."""
import ast
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from flask import Flask, jsonify, request
from werkzeug.utils import secure_filename

from innovation.reward_catalog import (
    REWARD_CATEGORIES, NEW_YEAR_REWARD, UNCATEGORIZED, normalize_reward_category,
    reward_integer, validate_reward_fields, load_popular_rewards,
    reward_active,
)

ROOT = Path(__file__).resolve().parents[1]


class RewardApiHarness:
    """Keep uploads, SQL and route execution local to this test instance."""

    def __init__(self, app=None):
        self.app = app or Flask(__name__)
        self.uploads = tempfile.TemporaryDirectory()
        self.app.config['UPLOAD_FOLDER'] = self.uploads.name
        self.db = sqlite3.connect(':memory:')
        self.db.execute('''CREATE TABLE 创新_奖品表 (
            id INTEGER PRIMARY KEY, 奖品 TEXT, 商品描述 TEXT,
            奖品对应积分 INTEGER, 库存 INTEGER, 奖励图片 TEXT, 商品分类 TEXT
        )''')
        self.db.execute('CREATE TABLE 创新_消费 (id INTEGER PRIMARY KEY, 花费积分 INTEGER, 备注 TEXT)')
        self.writes = []
        namespace = {
            '_can_manage_rewards': lambda: True,
            '_can_view_new_year': lambda: True,
            'app': self.app, 'request': request, 'jsonify': jsonify,
            'sf_db': self.query, 'write_reward': self.execute,
            'REWARD_CATEGORIES': REWARD_CATEGORIES, 'UNCATEGORIZED': UNCATEGORIZED, 'NEW_YEAR_REWARD': NEW_YEAR_REWARD,
            'normalize_reward_category': normalize_reward_category,
            'reward_integer': reward_integer, 'validate_reward_fields': validate_reward_fields,
            'load_popular_rewards': load_popular_rewards,
            'ensure_reward_status_storage': self.ensure_status_storage,
            'ensure_special_storage': lambda: None,
            'reward_active': reward_active,
            '_get_current_feishu_user_name': lambda: '测试人员',
            'dui_db': self.execute,
            '_safe_print': lambda *args: None, 'datetime': datetime,
            'secure_filename': secure_filename, 'os': os,
        }
        names = {'get_rewards', 'add_reward', 'add_reward_with_image', 'update_reward', 'exchange_reward'}
        tree = ast.parse((ROOT / 'innovation/web_app.py').read_text(encoding='utf-8'))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in names | {'_total_earned_points_sql'}]
        for function in functions:
            function.decorator_list = []
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'reward_routes', 'exec'), namespace)
        for name in names:
            self.app.add_url_rule('/innovation/api/' + name, name, namespace[name], methods=['GET' if name == 'get_rewards' else 'POST'])
        self.client = self.app.test_client()

    @staticmethod
    def sql(sql):
        # Translate driver placeholders and null syntax; bind data unchanged.
        return sql.replace('ISNULL(', 'IFNULL(').replace('%s', '?')

    def query(self, sql):
        return self.db.execute(self.sql(sql)).fetchall()

    def execute(self, sql, params=None):
        self.writes.append((sql, params))
        self.db.execute(self.sql(sql), params or ())
        self.db.commit()

    def ensure_status_storage(self):
        if 'is_active' not in [row[1] for row in self.db.execute('PRAGMA table_info(创新_奖品表)')]:
            self.db.execute('ALTER TABLE 创新_奖品表 ADD is_active INTEGER NOT NULL DEFAULT 1')
            self.db.commit()

    def close(self):
        self.db.close()
        self.uploads.cleanup()


class InnovationRewardTests(unittest.TestCase):
    def setUp(self):
        self.harness = RewardApiHarness()
        self.addCleanup(self.harness.close)
        self.client = self.harness.client
        self.payload = {'name': "O'Brien 笔记本", 'description': '100% 好用', 'points_required': 20, 'stock': -1, 'category': '办公用品'}

    def rewards(self, **query):
        return self.client.get('/innovation/api/get_rewards', query_string=query).json['data']

    def test_json_creation_round_trips_all_categories_and_quoted_names(self):
        for category in REWARD_CATEGORIES:
            response = self.client.post('/innovation/api/add_reward', json={**self.payload, 'category': category})
            self.assertEqual(response.status_code, 200)
        data = self.rewards()
        self.assertEqual(data['categories'], list(REWARD_CATEGORIES))
        self.assertEqual([reward['category'] for reward in data['rewards']], list(REWARD_CATEGORIES))
        self.assertTrue(all(reward['name'] == self.payload['name'] and reward['description'] == self.payload['description'] for reward in data['rewards']))

    def test_multipart_upload_persists_category_description_and_image(self):
        data = {**self.payload, 'category': '数码好物', 'image': (BytesIO(b'image fixture'), 'gift.png')}
        response = self.client.post('/innovation/api/add_reward_with_image', data=data)
        self.assertEqual(response.status_code, 200)
        reward = self.rewards()['rewards'][0]
        self.assertEqual(reward['category'], '数码好物')
        self.assertEqual(reward['description'], self.payload['description'])
        self.assertEqual((Path(self.harness.uploads.name) / response.json['image_path']).read_bytes(), b'image fixture')
        self.assertEqual(reward['image_path'], '/uploads/' + response.json['image_path'])

    def test_new_year_is_separate_from_regular_categories_and_rankings(self):
        self.client.post('/innovation/api/add_reward', json=self.payload)
        gift = {**self.payload, 'name': '年货礼盒', 'storefront': 'new-year'}
        gift.pop('category')
        uploaded = self.client.post('/innovation/api/add_reward_with_image', data={
            **gift, 'image': (BytesIO(b'holiday'), 'poster.jpg')
        })
        self.assertTrue(uploaded.json['success'])
        self.harness.db.execute("INSERT INTO 创新_消费 (花费积分, 备注) VALUES (20, '兑换奖品「年货礼盒」')")
        regular = self.rewards()
        self.assertEqual([r['id'] for r in regular['rewards']], [1])
        self.assertEqual(regular['categories'], list(REWARD_CATEGORIES))
        self.assertEqual(regular['popular_rewards'], [])
        self.assertEqual(self.rewards(category='未分类')['rewards'], [])
        self.assertEqual(self.rewards(category='新年兑换')['rewards'], [])
        self.harness.db.execute('DROP TABLE 创新_消费')
        new_year = self.rewards(storefront='new-year')
        self.assertEqual(set(new_year), {'rewards'})
        self.assertEqual([r['id'] for r in new_year['rewards']], [2])
        self.assertEqual(new_year['rewards'][0]['category'], '')
        self.assertEqual(new_year['rewards'][0]['image_path'], '/uploads/' + uploaded.json['image_path'])
        self.assertEqual([r['storefront'] for r in self.rewards(manage_mode='true')], ['regular', 'new-year'])
        # Neither storefront may redeem a gift moved to the other since the last refresh.
        for payload in ({'reward_id': 2}, {'reward_id': 1, 'storefront': 'new-year'}):
            response = self.client.post('/innovation/api/exchange_reward', json=payload)
            self.assertEqual(response.status_code, 400)
            self.assertIn('展示页面', response.json['message'])
        self.client.post('/innovation/api/update_reward', json={**gift, 'reward_id': 2, 'is_active': False})
        self.assertEqual(self.rewards(storefront='new-year')['rewards'], [])
        self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': 2, 'is_active': True})
        self.assertEqual(self.rewards(storefront='new-year')['rewards'], [])
        self.assertEqual(len(self.rewards()['rewards']), 2)

    def test_new_year_exchange_spends_shared_points_without_raising_regular_rank(self):
        # Use the same name in both shops. Only the normal exchange remark can affect the ranking.
        self.client.post('/innovation/api/add_reward', json=self.payload)
        self.client.post('/innovation/api/add_reward', json={**self.payload, 'storefront': 'new-year'})
        self.harness.db.execute('ALTER TABLE 创新_消费 ADD 使用人 TEXT')
        self.harness.db.execute('ALTER TABLE 创新_消费 ADD 日期 TEXT')
        route_globals = self.harness.app.view_functions['exchange_reward'].__globals__
        route_globals['_PROJECT_POINTS_SQL'] = "SELECT 5 AS 最高分, '测试人员' AS 发起人"
        self.harness.db.execute("ATTACH DATABASE ':memory:' AS dbo")
        self.harness.db.execute('''CREATE TABLE dbo.chuangxin_tibao1 AS
            SELECT '测试人员' AS 发起人, 15 AS zhuanxiang_fafang_jifen,
                   'yicainei' AS xiangfa_zhuangtai, 1 AS zhuanxiang_fafang_biaoshi''')
        response = self.client.post('/innovation/api/exchange_reward', json={'reward_id': 2, 'storefront': 'new-year'})
        self.assertTrue(response.json['success'], response.json)
        self.assertEqual(self.harness.db.execute('SELECT 使用人, 花费积分, 备注 FROM 创新_消费').fetchall(),
                         [('测试人员', 20, f"新年兑换「{self.payload['name']}」")])
        self.assertEqual(self.rewards(storefront='new-year')['rewards'][0]['stock'], -1)
        self.assertEqual(self.rewards()['popular_rewards'], [])
        response = self.client.post('/innovation/api/exchange_reward', json={'reward_id': 1})
        self.assertIn('积分不足', response.json['message'])
        self.assertEqual(self.harness.db.execute('SELECT COUNT(*) FROM 创新_消费').fetchone()[0], 1)

    def test_form_without_image_and_edit_move_reward_between_filters(self):
        self.client.post('/innovation/api/add_reward_with_image', data=self.payload)
        reward = self.rewards()['rewards'][0]
        response = self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': reward['id'], 'category': '生活用品', 'stock': 0})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rewards(category='办公用品')['rewards'], [])
        filtered = self.rewards(category='生活用品')['rewards']
        self.assertEqual(len(filtered), 1)
        self.assertFalse(filtered[0]['available'])
        self.assertEqual(self.rewards(manage_mode='true')[0]['category'], '生活用品')

    def test_disabled_reward_stays_saved_but_leaves_catalog_and_popular_then_can_reenable(self):
        self.client.post('/innovation/api/add_reward', json=self.payload)
        reward = self.rewards()['rewards'][0]
        self.harness.db.execute('INSERT INTO 创新_消费 (花费积分, 备注) VALUES (?, ?)', (20, f"兑换奖品「{reward['name']}」"))
        self.assertEqual(len(self.rewards()['popular_rewards']), 1)
        payload = {**self.payload, 'reward_id': reward['id']}
        response = self.client.post('/innovation/api/update_reward', json={**payload, 'is_active': False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rewards()['rewards'], [])
        self.assertEqual(self.rewards()['popular_rewards'], [])
        self.assertEqual(self.rewards(category='办公用品')['rewards'], [])
        disabled = self.rewards(manage_mode='true')[0]
        self.assertFalse(disabled['is_active'])
        self.assertFalse(disabled['available'])
        self.assertEqual(disabled['stock'], -1)
        self.assertEqual(disabled['name'], reward['name'])
        # Old callers that omit status must not silently re-enable the gift.
        self.client.post('/innovation/api/update_reward', json={**payload, 'description': '更新描述'})
        self.assertEqual(self.rewards()['rewards'], [])
        response = self.client.post('/innovation/api/update_reward', json={**payload, 'is_active': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rewards()['rewards'][0]['id'], reward['id'])
        self.assertEqual(self.rewards()['popular_rewards'][0]['exchange_count'], 1)
        self.assertTrue(self.rewards(manage_mode='true')[0]['is_active'])

    def test_disabled_reward_rejects_stale_exchange_without_spending_points_or_stock(self):
        self.client.post('/innovation/api/add_reward', json={**self.payload, 'stock': 3})
        self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': 1, 'stock': 3, 'is_active': False})
        writes = len(self.harness.writes)
        response = self.client.post('/innovation/api/exchange_reward', json={'reward_id': 1})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json['success'])
        self.assertIn('已下架', response.json['message'])
        self.assertEqual(len(self.harness.writes), writes)
        self.assertEqual(self.rewards(manage_mode='true')[0]['stock'], 3)
        self.assertEqual(self.harness.db.execute('SELECT COUNT(*) FROM 创新_消费').fetchone()[0], 0)
        # IDs are validated before building the active-only lookup.
        response = self.client.post('/innovation/api/exchange_reward', json={'reward_id': '1 OR 1=1'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(self.harness.writes), writes)

    def test_invalid_status_rejected_without_changing_saved_reward(self):
        self.client.post('/innovation/api/add_reward', json=self.payload)
        for value in (None, '', '启用', 'false OR 1=1', 2, -1, [], {}, 1.5):
            with self.subTest(value=value):
                response = self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': 1, 'is_active': value})
                self.assertEqual(response.status_code, 400)
                self.assertTrue(self.rewards(manage_mode='true')[0]['is_active'])

    def test_status_storage_keeps_legacy_rewards_enabled_and_stock_separate(self):
        self.harness.db.execute('INSERT INTO 创新_奖品表 VALUES (1, ?, ?, 10, 0, ?, ?)', ('旧奖品', '', '', None))
        reward = self.rewards(manage_mode='true')[0]
        self.assertTrue(reward['is_active'])
        self.assertFalse(reward['available'])
        self.assertEqual(len(self.rewards()['rewards']), 1)
        self.assertEqual(self.rewards()['categories'], [*REWARD_CATEGORIES, '未分类'])

    def test_legacy_categories_and_blank_rewards_remain_visible(self):
        self.harness.db.executemany('INSERT INTO 创新_奖品表 VALUES (?, ?, ?, ?, ?, ?, ?)', [
            (1, '历史礼品', '', 10, 1, '/innovation/uploads/a.png', None),
            (2, '旧数码', '', 20, -1, 'https://example.test/gift.png', '数码小件'),
            (3, '旧零食', '', 30, 0, '', '速食饮品'),
            (4, '其他', '', 40, 1, '', '未知分类'),
        ])
        data = self.rewards()
        self.assertEqual([r['category'] for r in data['rewards']], ['未分类', '数码好物', '零食礼包', '未分类'])
        self.assertEqual(data['categories'], [*REWARD_CATEGORIES, '未分类'])
        self.assertEqual(len(self.rewards(category='未分类')['rewards']), 2)
        self.assertEqual(data['rewards'][0]['image_path'], '/innovation/uploads/a.png')
        self.assertEqual(data['rewards'][1]['image_path'], 'https://example.test/gift.png')

    def test_invalid_category_never_saves_reward_or_upload(self):
        for category in ('', '默认', '未分类', '不存在'):
            for endpoint in ('add_reward', 'add_reward_with_image', 'update_reward'):
                with self.subTest(category=category, endpoint=endpoint):
                    payload = {**self.payload, 'category': category, 'reward_id': 1}
                    kwargs = {'data': {**payload, 'image': (BytesIO(b'fixture'), 'gift.png')}} if endpoint.endswith('with_image') else {'json': payload}
                    response = self.client.post('/innovation/api/' + endpoint, **kwargs)
                    self.assertEqual(response.status_code, 400)
        self.assertEqual(self.rewards()['rewards'], [])
        self.assertEqual(list(Path(self.harness.uploads.name).iterdir()), [])

    def test_invalid_points_stock_and_id_rejected_before_sql(self):
        for field, value in [('points_required', '1 OR 1=1'), ('points_required', 0), ('points_required', 1.5), ('stock', -2), ('stock', ''), ('reward_id', '1; DELETE FROM 创新_奖品表')]:
            with self.subTest(field=field, value=value):
                response = self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': 1, field: value})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.rewards()['rewards'], [])

    def test_popular_rewards_use_exchange_count_not_points_and_stable_top_three(self):
        for number, (category, points) in enumerate(zip(REWARD_CATEGORIES, (10, 20, 1000, 30)), 1):
            self.client.post('/innovation/api/add_reward', json={**self.payload, 'name': f'礼品{number}', 'category': category, 'points_required': points, 'stock': 0 if number == 4 else 1})
        self.harness.db.executemany('INSERT INTO 创新_消费 (花费积分, 备注) VALUES (?, ?)', [
            (points, f'兑换奖品「礼品{number}」')
            for number, count, points in [(1, 3, 10), (2, 5, 20), (3, 2, 1000), (4, 5, 30)]
            for _ in range(count)
        ] + [(10, '兑换奖品「已删除的旧礼品」')] * 20
          + [(0, '兑换奖品「礼品1」'), (-10, '兑换奖品「礼品1」'), (999, '积分调整')])
        data = self.rewards()
        self.assertTrue(data['popular_rewards_available'])
        self.assertEqual([(r['name'], r['exchange_count']) for r in data['popular_rewards']], [('礼品2', 5), ('礼品4', 5), ('礼品1', 3)])
        self.assertFalse(data['popular_rewards'][1]['available'])
        filtered = self.rewards(category='办公用品')
        self.assertEqual(len(filtered['rewards']), 1)
        self.assertEqual(filtered['popular_rewards'], data['popular_rewards'])

    def test_popular_rewards_do_not_fill_empty_places_or_invent_history(self):
        self.client.post('/innovation/api/add_reward', json=self.payload)
        self.assertEqual(self.rewards()['popular_rewards'], [])
        for expected in (1, 2):
            self.harness.db.execute('INSERT INTO 创新_消费 (花费积分, 备注) VALUES (?, ?)', (20, f"兑换奖品「{self.payload['name']}」"))
            popular = self.rewards()['popular_rewards']
            self.assertEqual(len(popular), 1)
            self.assertEqual(popular[0]['exchange_count'], expected)

    def test_ambiguous_names_do_not_duplicate_legacy_exchange_counts(self):
        for _ in range(2):
            self.client.post('/innovation/api/add_reward', json=self.payload)
        self.harness.db.execute('INSERT INTO 创新_消费 (花费积分, 备注) VALUES (?, ?)', (20, f"兑换奖品「{self.payload['name']}」"))
        self.assertEqual(self.rewards()['popular_rewards'], [])
        self.client.post('/innovation/api/update_reward', json={**self.payload, 'reward_id': 1, 'is_active': False})
        self.assertEqual(len(self.rewards()['rewards']), 1)
        self.assertEqual(self.rewards()['popular_rewards'], [])

    def test_ranking_failure_does_not_block_catalog_or_management(self):
        self.client.post('/innovation/api/add_reward', json=self.payload)
        self.harness.db.execute('DROP TABLE 创新_消费')
        data = self.rewards()
        self.assertEqual(len(data['rewards']), 1)
        self.assertFalse(data['popular_rewards_available'])
        self.assertEqual(data['popular_rewards'], [])
        self.assertEqual(len(self.rewards(manage_mode='true')), 1)


if __name__ == '__main__':
    unittest.main()
