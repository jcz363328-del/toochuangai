"""Exercise the list SQL, pagination and rendered status with disposable flow records."""
import re
import sqlite3

import pytest

from innovation import innovation_blueprint, web_app  # noqa: F401


@pytest.fixture
def flow_db():
    db = sqlite3.connect(':memory:')

    def try_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    db.create_function('try_float', 1, try_float)
    db.executescript("""
        CREATE TABLE chuangxin_tibao1 (
            编号 INTEGER PRIMARY KEY, 标题 TEXT, 内容 TEXT, 发起人 TEXT, 发起时间 TEXT,
            截止时间 TEXT, 得分 INT, 状态 TEXT DEFAULT '待承接', 创新类别 TEXT
        );
        CREATE TABLE chuangxin_liuzhuan1 (
            项目编号 INT, 流转ID INTEGER PRIMARY KEY, 承接人 TEXT, 状态 TEXT, 分数 INT,
            处理备注 TEXT, 流转时间 TEXT, 处理时间 TEXT, 委员会打分 TEXT, 操作类型 TEXT,
            流转次数 INT, liuzhuan_leixing TEXT
        );
        INSERT INTO chuangxin_tibao1 (编号) VALUES (3077),(3076),(3075),(3074),(3073),(3072),(3071);
        INSERT INTO chuangxin_liuzhuan1 (项目编号, 承接人, 状态, 流转次数, liuzhuan_leixing) VALUES
            (3077,'品牌中心','进行中',1,NULL),
            (3076,'TK运营部','待承接',1,NULL),
            (3076,'内容生产工厂','待承接',1,NULL),
            (3075,'品牌中心','待承接',2,NULL),
            (3075,'TK运营部','进行中',1,NULL),
            (3074,'TK项目','进行中',1,NULL),
            (3074,'内容生产工厂','已完成',2,NULL),
            (3073,'品牌中心','进行中',1,'merged_history'),
            (3073,'供应链中心','待承接',1,'merged_pending'),
            (3072,'AI部','已完成',1,NULL),
            (3072,'流程与AI部','已拒绝',1,NULL);
    """)
    yield db
    db.close()


@pytest.fixture
def proposals(monkeypatch, flow_db):
    db = flow_db

    def query(sql):
        if 'chuangxin_xiangliang' in sql or 'chuangxin_fuzeren' in sql:
            return []
        # Translate only SQL Server-specific syntax, keeping windowing and grouping intact.
        sql = sql.replace("N'", "'").replace('ISNULL(', 'IFNULL(')
        sql = re.sub(r'TRY_CAST\((.*?) AS float\)', r'try_float(\1)', sql)
        sql = re.sub(r'OFFSET (\d+) ROWS FETCH NEXT (\d+) ROWS ONLY', r'LIMIT \2 OFFSET \1', sql)
        rows = db.execute(sql).fetchall()
        return [row[0] for row in rows] if rows and len(rows[0]) == 1 else rows

    monkeypatch.setattr(web_app, 'sf_db', query)
    monkeypatch.setattr(web_app, '_get_innovation_project_columns', lambda: {'状态', '创新类别'})

    def get(**filters):
        with web_app.app.test_request_context('/api/get_innovations', query_string=filters):
            response = web_app.get_innovations()
        assert response.status_code == 200
        return response.get_json()

    return get


def test_list_keeps_initiator_department_separate_from_receivers(proposals, flow_db, monkeypatch, tmp_path):
    from innovation.contact_cache import ContactCache
    store = ContactCache(tmp_path / 'cards.sqlite3')
    store.replace_directory({'甲': 'ou_a'}, {'ou_a'}, 'today')
    store.save('ou_a', dict(open_id='ou_a', name='甲', department='摄影部'))
    monkeypatch.setattr(web_app, 'cache_store', lambda: store)
    flow_db.execute("UPDATE chuangxin_tibao1 SET 发起人='甲' WHERE 编号=3077")
    items = {item['id']: item for item in proposals()['data']}
    assert items[3077]['initiator_department'] == '摄影部'
    assert items[3077]['department'] == '品牌中心'
    assert items[3076]['initiator_department'] == ''


def test_status_matches_card_and_filters_before_count_and_pagination(proposals):
    all_items = proposals()
    assert all_items['total'] == 7
    expected = {'进行中': [3077, 3075], '待承接': [3076, 3073, 3071],
                '已完成': [3074], '已拒绝': [3072], '已取消': []}
    for status, ids in expected.items():
        assert [row['id'] for row in all_items['data'] if row['status'] == status] == ids
        result = proposals(status=status)
        assert [row['id'] for row in result['data']] == ids
        assert all(row['status'] == status for row in result['data'])
        assert result['total'] == len(ids)
        assert result['total_pages'] == (1 if ids else 0)

    page = proposals(status='待承接', page=2, per_page=2)
    assert (page['total'], page['page'], page['per_page'], page['total_pages']) == (3, 2, 2, 2)
    assert [row['id'] for row in page['data']] == [3071]


def test_department_does_not_override_overall_status_or_match_archived_flow(proposals):
    assert proposals(status='待承接', department='品牌中心')['total'] == 0
    result = proposals(status='进行中', department='品牌中心')
    assert [row['id'] for row in result['data']] == [3077, 3075]
    assert proposals(status='已完成', department='内容生产工厂')['total'] == 1


def test_pending_excludes_scored_projects_across_departments_and_history_before_paging(proposals, flow_db):
    flow_db.executescript("""
        UPDATE chuangxin_liuzhuan1 SET 委员会打分 = '0'
        WHERE 项目编号 = 3076 AND 承接人 = 'TK运营部';
        UPDATE chuangxin_liuzhuan1 SET 委员会打分 = 'E' WHERE liuzhuan_leixing = 'merged_history';
        UPDATE chuangxin_liuzhuan1 SET 委员会打分 = '30' WHERE 项目编号 = 3077;
    """)
    result = proposals(status='待承接', per_page=1)
    assert [row['id'] for row in result['data']] == [3071]
    assert (result['total'], result['total_pages']) == (1, 1)
    assert proposals(status='待承接', department='内容生产工厂')['total'] == 0
    assert proposals(status='进行中')['total'] == 2
    assert proposals()['total'] == 7


@pytest.mark.parametrize('score,notes,excluded', [
    (' 20 ', '', True),
    ('A+', '', True),
    ('0.0', '', True),
    ('-1', '[2026-03-03] 委员会打分：0分；', True),
    (None, '委员会评分: B级;', True),
    (' -1 ', '部门评分：30分；提案评分：20分', False),
    (' ', '委员会打分：-1分', False),
    ('无', '委员会打分：1000分', False),
    ('101', '待委员会评分', False),
])
def test_pending_checks_only_valid_committee_scores_including_older_flows(proposals, flow_db, score, notes, excluded):
    flow_db.execute("""
        INSERT INTO chuangxin_liuzhuan1 (项目编号, 承接人, 状态, 流转次数, 委员会打分, 处理备注, 分数)
        VALUES (3076, 'TK运营部', '已完成', 0, ?, ?, 30)
    """, (score, notes))
    flow_db.execute('UPDATE chuangxin_tibao1 SET 得分 = 30 WHERE 编号 = 3076')
    result = proposals(status='待承接')
    assert [row['id'] for row in result['data']] == ([3073, 3071] if excluded else [3076, 3073, 3071])


def test_invalid_status_is_rejected_before_query(monkeypatch):
    monkeypatch.setattr(web_app, 'sf_db', lambda *_: pytest.fail('unexpected query'))
    with web_app.app.test_request_context('/api/get_innovations?status=unknown'):
        response, code = web_app.get_innovations()
        assert code == 400 and not response.get_json()['success']
