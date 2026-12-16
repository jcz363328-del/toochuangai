from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import Flask, render_template

from innovation import innovation_blueprint, participant_avatars as avatars
from innovation.leaderboard import EMBLEM_TIERS, load_emblem_ranks


URL = '/innovation/api/participant-emblems'


def scores(size):
    return [(f'成员{i}', size + 1 - i) for i in range(1, size + 1)]


def test_percentile_bands():
    query = Mock(return_value=scores(100))
    ranks = load_emblem_ranks(query)
    sql = query.call_args.args[0]
    assert 'TOP 20' not in sql and 'zhuanxiang_fafang_jifen' in sql
    assert '创新_消费' not in sql
    limits = [3, 7, 12, 18, 25, 33, 42, 52, 100]
    codes = ['Challenger', 'Grandmaster', 'Master', 'Diamond', 'Platinum',
             'Gold', 'Silver', 'Bronze', 'Iron']
    assert [(n, key) for n, key, _ in EMBLEM_TIERS] == list(zip(limits, codes))
    for start, end, code in zip([0] + limits, limits, codes):
        assert all(ranks[f'成员{i}'] == code for i in range(start + 1, end + 1))


def test_all_tiers_use_the_two_original_star_sheets():
    from test_innovation_sidebar import InnovationSidebarTests

    folder = Path(__file__).resolve().parents[1] / 'innovation/static/images/ranked-emblems'
    setup = InnovationSidebarTests()
    setup.setUp()
    with setup.app.test_request_context('/innovation/leaderboard'):
        html = render_template('leaderboard.html', emblem_tiers=EMBLEM_TIERS,
                               leaders=[dict(name='测试', rank=1, tier='gold', score=100)])
    for filename in ('Emblem_Stars.png', 'Emblem_Stars_Top.png'):
        with (folder / filename).open('rb') as source:
            header = source.read(24)
        assert header.startswith(b'\x89PNG\r\n\x1a\n')
        # The clip coordinates depend on the original dimensions.
        assert int.from_bytes(header[16:20], 'big') == 1440
        assert int.from_bytes(header[20:24], 'big') == 1898
        assert html.count(f'ranked-emblems/{filename}') == 1

    assert [label for _, _, label in EMBLEM_TIERS] == [
        '图创超新星', '图创领航星', '图创启明星', '至尊梦想星', '钻石永恒星',
        '铂金典藏星', '黄金幸运星', '白银启明星', '青铜小萌星',
    ]
    assert '暂无积分的成员归入青铜小萌星' in html
    for index, (_, key, label) in enumerate(EMBLEM_TIERS):
        sheet = 'top' if index < 3 else 'base'
        assert html.count(f'<symbol id="innovation-star-{key}"') == 1
        assert f'href="#innovation-stars-{sheet}" clip-path="url(#innovation-star-clip-{key})"' in html
        assert f'<use href="#innovation-star-{key}"' in html
        assert f'<span>{label}</span>' in html


def test_ties_use_best_position_and_next_rank_skips_tied_members():
    rows = scores(100)
    for i in range(3, 7):
        rows[i] = (rows[i][0], rows[2][1])
    result = load_emblem_ranks(lambda sql: rows)
    assert result['成员3'] == result['成员7'] == 'Challenger'
    assert result['成员8'] == 'Master'


def test_rounding_small_populations_and_legacy_schema():
    query = Mock(side_effect=[RuntimeError('legacy schema'), scores(174)])
    result = load_emblem_ranks(query)
    assert 'TOP 20' not in query.call_args.args[0]
    assert result['成员5'] == 'Challenger'
    assert result['成员6'] == 'Grandmaster'
    assert load_emblem_ranks(lambda sql: scores(1)) == {'成员1': 'Challenger'}
    assert load_emblem_ranks(lambda sql: []) == {}


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.secret_key = 'emblem-test'
    app.register_blueprint(innovation_blueprint.innovation_bp)
    monkeypatch.setattr(avatars, '_rank_cache', None)
    return app.test_client()


def test_private_lookup_and_cached_ranks(client, monkeypatch):
    query = Mock(return_value=scores(100))
    monkeypatch.setattr(avatars, 'sf_db', query)
    assert client.post(URL, json={}).status_code == 401
    with client.session_transaction() as login:
        login.update(feishu_user_id='ou_me', feishu_user_name='成员1（姓名）')
    assert client.post(URL, json={'names': ['a'] * 21}).status_code == 400
    query.assert_not_called()
    response = client.post(URL, json={'me': True, 'names': [' 成员42 ', '暂无积分']})
    assert response.json == {'emblems': {'': 'Challenger', '成员42': 'Silver', '暂无积分': 'Iron'}}
    assert 'no-store' in response.headers['Cache-Control']
    assert client.post(URL, json={'names': ['成员4']}).json == {'emblems': {'成员4': 'Grandmaster'}}
    query.assert_called_once()

    # Keep last known ranks on refresh failure, never demote everyone on an outage.
    expired = avatars._rank_cache[0] + 1
    monkeypatch.setattr(avatars, 'monotonic', lambda: expired)
    query.side_effect = TimeoutError()
    assert client.post(URL, json={'me': True}).json == {'emblems': {'': 'Challenger'}}
    monkeypatch.setattr(avatars, '_rank_cache', None)
    assert client.post(URL, json={'me': True}).status_code == 503
