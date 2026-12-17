"""Proposal like state and comment isolation. Never write to a business table."""
import os
import re
import sqlite3

import pytest
from flask import session

from innovation import innovation_blueprint, web_app  # noqa: F401


def react(liked, viewer='小林（设计部）', project=42):
    with web_app.app.test_request_context('/api/innovation/react', method='POST',
                                          json={'id': project, 'like': liked, 'operator': '小徐'}):
        session['feishu_user_name'] = viewer
        return web_app.app.make_response(web_app.innovation_react())


def stats(viewer='小林（设计部）'):
    with web_app.app.test_request_context('/api/innovation/react/stats?id=%2342'):
        session['feishu_user_name'] = viewer
        return web_app.app.make_response(web_app.innovation_get_react_stats()).get_json()


@pytest.fixture
def reactions(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.executescript("""
        CREATE TABLE chuangxin_dianzan (编号 INTEGER, 操作人 TEXT, 点赞 TEXT, 评论 TEXT, 图片 TEXT, 操作时间 TEXT);
        INSERT INTO chuangxin_dianzan VALUES
            (42,'小林','0','新评论',NULL,'2026-12-17'),
            (42,'小林','1',NULL,'a.jpg','2026-12-16'),
            (42,'小林','1','旧评论',NULL,'2026-12-15'),
            (42,'小徐','1',NULL,NULL,'2026-12-14'),
            (43,'小林','1',NULL,NULL,'2026-12-13');
    """)

    def read(sql, single=False):
        rows = db.execute(sql.replace("N'", "'")).fetchall()
        return [r[0] for r in rows] if rows and len(rows[0]) == 1 else rows

    monkeypatch.setattr(web_app, '_database_column_exists', lambda *args: True)
    monkeypatch.setattr(web_app, 'sf_db', read)
    monkeypatch.setattr(web_app, 'dui_db', lambda sql: db.execute(sql.replace("N'", "'")))
    yield db
    db.close()


def test_mixed_records_are_counted_once_and_undo_preserves_comments(reactions):
    original = stats()
    assert original['mine_like'] is True
    assert original['likes'] == 2 and original['like_users'] == ['小林', '小徐']
    assert original['comments'][1]['image_url'].endswith('/a.jpg')
    for _ in range(2):
        result = react(False).get_json()
        assert result['success'] and result['mine_like'] is False
        assert result['likes'] == 1 and result['like_users'] == ['小徐']
    assert stats()['comments'] == original['comments']
    assert stats('小徐')['mine_like'] is True
    assert reactions.execute('SELECT 点赞 FROM chuangxin_dianzan WHERE 编号 = 43').fetchone() == ('1',)
    assert reactions.execute('SELECT COUNT(*) FROM chuangxin_dianzan').fetchone() == (5,)


def test_invalid_reaction_cannot_modify_another_user(reactions):
    assert react(False, viewer='').status_code == 401
    assert react(True, project=0).status_code == 400
    assert react('invalid').status_code == 400
    assert react(False, viewer='小李').get_json()['likes'] == 2
    assert reactions.execute('SELECT COUNT(*) FROM chuangxin_dianzan').fetchone() == (5,)


@pytest.mark.skipif(os.getenv('INNOVATION_LIKE_SQL_TEST') != '1', reason='SQL Server temporary-table test')
def test_like_undo_and_relike_with_real_sql_server_syntax(monkeypatch):
    import pytds
    from secret_settings import sql_server_config

    # All reads/writes share a private temporary table. Reject unknown DML targets.
    with pytds.connect(**sql_server_config()) as connection:
        cur = connection.cursor()
        cur.execute("""
            CREATE TABLE #test_likes (
                编号 int, 操作人 nchar(10), 点赞 nvarchar(50), 评论 nvarchar(max),
                图片 nvarchar(max), 操作时间 datetime
            );
            INSERT INTO #test_likes VALUES
                (42,N'小林',N'0',N'',N'a.jpg','20261201'),
                (42,N'小林',N'0',N'测试',NULL,'20261202'),
                (42,N'小徐',N'1',NULL,NULL,'20261203');
        """)

        def execute(sql):
            assert 'chuangxin_dianzan' in sql
            sql = sql.replace('chuangxin_dianzan', '#test_likes')
            targets = re.findall(r'(?:FROM|INTO|UPDATE(?:\s+TOP\s*\(1\))?)\s+(\S+)', sql, re.I)
            assert targets and set(targets) == {'#test_likes'}
            cur.execute(sql, None)

        def read(sql):
            execute(sql)
            return cur.fetchall()

        monkeypatch.setattr(web_app, '_database_column_exists', lambda *args: True)
        monkeypatch.setattr(web_app, 'sf_db', read)
        monkeypatch.setattr(web_app, 'dui_db', execute)
        original = stats()['comments']
        assert len(original) == 2
        for liked in (True, True, False, False, True):
            result = react(liked)
            assert result.status_code == 200, result.get_json()
            assert result.get_json()['mine_like'] is liked
            assert result.get_json()['likes'] == 1 + int(liked)
            assert stats()['mine_like'] is liked
            assert stats()['comments'] == original
        cur.execute('SELECT COUNT(*) FROM #test_likes')
        assert cur.fetchone()[0] == 4
        connection.rollback()
