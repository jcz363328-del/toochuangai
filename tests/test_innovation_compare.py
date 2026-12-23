"""Exercise the comparison search on disposable proposals, including SQL ordering and paging."""
import re
import sqlite3

import pytest
from flask import Flask

from innovation import innovation_blueprint, web_app


class SearchCursor(sqlite3.Cursor):
    def execute(self, sql, params):
        # Translate the SQL Server dialect but keep the filters, bound values and sorting.
        sql = sql.replace("N'", "'").replace("ISNULL(", "IFNULL(")
        sql = re.sub(r'NVARCHAR\(\w+\)', 'TEXT', sql)
        sql = sql.replace('OFFSET %(offset)s ROWS FETCH NEXT %(limit)s ROWS ONLY',
                          'LIMIT %(limit)s OFFSET %(offset)s')
        sql = re.sub(r'%\((\w+)\)s', r':\1', sql)
        return super().execute(sql, params)


class SearchDB(sqlite3.Connection):
    def cursor(self):
        return super().cursor(factory=SearchCursor)


@pytest.fixture
def search(monkeypatch):
    def connect():
        db = sqlite3.connect(':memory:', factory=SearchDB)
        db.create_function('CHARINDEX', 2, lambda sub, text: text.find(sub) + 1 if sub and text else 0)
        db.executescript("""
            CREATE TABLE chuangxin_tibao1 (
                编号 INTEGER PRIMARY KEY, 标题 TEXT, 内容 TEXT, 解决方案 TEXT,
                发起人 TEXT, 发起时间 TEXT, 创新类别 TEXT
            );
            INSERT INTO chuangxin_tibao1 VALUES
                (3110, '权限', '待打分', '', '甲', '2026-12-21', NULL),
                (3111, '权限', '', '', '甲', '2026-12-21', '创新专项'),
                (3112, '权限', '', '', '甲', '2026-12-21', '专项想法'),
                (31, '权限申请', NULL, NULL, '乙', '2025-01-21', NULL),
                (3109, '账号', '开通权限', '分配2号账号', '丙', '2026-10-21', '流程创新'),
                (3108, '审批', '合并', '权限提升50%''s', '丁', '2026-11-21', NULL),
                (2222, '31号审核', '其他', '', '戊', '2026-12-21', NULL);
        """)
        db.executemany('INSERT INTO chuangxin_tibao1 (编号, 标题) VALUES (?, ?)',
                       [(n, '批量操作') for n in range(10, 20)])
        return db

    app = Flask(__name__)
    app.register_blueprint(innovation_blueprint.innovation_bp)
    monkeypatch.setattr(web_app, '_innovation_has_permission', lambda key: key == 'innovation_committee_score')
    monkeypatch.setattr(web_app, 'sql_server_config', lambda: {})
    monkeypatch.setattr(web_app.pytds, 'connect', connect)
    client = app.test_client()

    def get(query, page=1):
        return client.get('/innovation/api/search_innovation_compare',
                          query_string=dict(current_bianhao=3110, search=query, page=page))

    return get


@pytest.mark.parametrize('query, expected', [
    ('31', ['31', '3108', '3109', '2222']),
    (' #31 ', ['31', '3108', '3109']),
    ('＃3109', ['3109']),
    ('权限', ['31', '3108', '3109']),
    ('2号账号', ['3109']),
    ('丁', ['3108']),
    ("50%'s", ['3108']),
    ('#3110', []),
    ('   ', []),
])
def test_search_ids_and_keywords(search, query, expected):
    response = search(query)
    assert response.status_code == 200
    result = response.get_json()
    assert [item['bianhao'] for item in result['data']] == expected
    assert result['has_more'] is False


def test_search_returns_paginated_summaries(search):
    first = search('批量').get_json()
    second = search('批量', page=2).get_json()
    assert first['has_more'] and not second['has_more']
    assert [item['bianhao'] for item in first['data'] + second['data']] == list(map(str, range(19, 9, -1)))
    assert set(first['data'][0]) == {'bianhao', 'title', 'initiator', 'initiation_time'}


def test_search_validates_requests_and_checks_score_permission(search, monkeypatch):
    assert search('查找', page=0).status_code == 400
    assert search('超' * 101).status_code == 400
    monkeypatch.setattr(web_app, '_innovation_has_permission', lambda key: False)
    assert search('权限').status_code == 403
