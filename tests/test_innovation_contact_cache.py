from datetime import datetime
from unittest.mock import MagicMock

import pytest
from flask import Flask

from innovation import contact_cache as cache, participant_contact as contact


def timestamp(day=15, hour=9, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=cache.BEIJING).timestamp()


def fields(uid='ou_a'):
    return dict(open_id=uid, name=uid, avatar='https://example.test/avatar', department='Test')


@pytest.fixture
def store(tmp_path):
    return cache.ContactCache(tmp_path / 'cards.sqlite3')


def test_daily_cycle_rolls_over_at_three_beijing_time():
    assert cache.cycle_at(timestamp(hour=2, minute=59))[0] == '2026-12-14'
    assert cache.cycle_at(timestamp(hour=3))[0] == '2026-12-15'


def test_persists_only_public_fields_and_expires_stale_cards(store):
    now = timestamp()
    store.save('ou_a', dict(fields(), email='private', mobile='private', token='secret'), now)
    loaded = cache.ContactCache(store.path)
    assert loaded.card('ou_a', now) == fields()
    assert loaded.card('ou_a', now + cache.MAX_AGE + 1) is None
    with pytest.raises(ValueError):
        store.save('ou_wrong', fields(), now)


def test_directory_preserves_ambiguity_and_prunes_departed_accounts(store):
    now = timestamp()
    store.save('ou_old', fields('ou_old'), now)
    store.replace_directory({'A': 'ou_a', 'Ambiguous': None}, {'ou_a'}, 'cycle', now)
    assert store.resolve('A', now) == (True, 'ou_a')
    assert store.resolve('Ambiguous', now) == (True, None)
    assert store.resolve('New', now) == (False, None)
    assert store.resolve('A', now + cache.MAX_AGE + 1) == (False, None)
    assert store.card('ou_old', now) is None


def test_departments_only_include_fresh_unambiguous_matching_cards(store):
    now = timestamp()
    store.replace_directory({'甲': 'ou_a', '乙': None, '丙': 'ou_c', '丁': 'ou_d'},
                            {'ou_a', 'ou_c', 'ou_d'}, 'today', now)
    store.save('ou_a', dict(open_id='ou_a', name='甲（设计）', department='设计部'), now)
    store.save('ou_c', dict(open_id='ou_c', name='其他人', department='运营部'), now)
    store.save('ou_d', dict(open_id='ou_d', name='丁', department='摄影部'), now - cache.MAX_AGE - 1)
    assert store.departments([' 甲 ', '甲', '乙', '丙', '丁', ''], now) == {'甲': '设计部'}
    assert store.departments(['甲'], now + cache.MAX_AGE + 1) == {}


def test_lease_prevents_two_workers_and_old_owner_cannot_finish_new_claim(store):
    now = timestamp()
    other = cache.ContactCache(store.path)
    first = store.claim(now)
    assert first
    assert other.claim(now) is None
    store.renew(first[0], now + 250)
    assert other.claim(now + 301) is None
    second = other.claim(now + 551)
    assert second
    store.finish(first[0], first[1], False, now + 551)
    assert other.claim(now + 552) is None
    with pytest.raises(RuntimeError):
        store.renew(first[0], now + 552)


def test_restart_does_not_repeat_completed_cycle_and_next_day_is_due(store):
    now = timestamp()
    owner, cycle, _ = store.claim(now)
    store.finish(owner, cycle, False, now)
    restarted = cache.ContactCache(store.path)
    assert restarted.claim(timestamp(day=16, hour=2)) is None
    assert restarted.claim(timestamp(day=16, hour=3)) is not None


def test_staff_source_keeps_primary_table_precedence_without_other_app_duplicates(monkeypatch):
    db = MagicMock()
    cursor = db.cursor.return_value
    cursor.fetchone.return_value = (1,)
    cursor.fetchall.side_effect = [
        [('A', 'ou_a'), ('Ambiguous', 'ou_b'), ('Ambiguous', 'ou_c'), ('Skip', 'od_no')],
        [('A', 'ou_old'), ('Ambiguous', 'ou_other'), ('New', 'ou_new')],
    ]
    monkeypatch.setattr(cache.pytds, 'connect', lambda **kwargs: db)
    names, accounts = cache.staff_directory()
    assert names == {'A': 'ou_a', 'Ambiguous': None, 'New': 'ou_new'}
    assert accounts == {'ou_a', 'ou_b', 'ou_c', 'ou_new'}


def test_full_warmup_is_reused_and_only_failed_people_retry(store, monkeypatch):
    clock = [timestamp()]
    monkeypatch.setattr(cache.time, 'time', lambda: clock[0])
    source = MagicMock(return_value=({'A': 'ou_a', 'B': 'ou_b'}, {'ou_a', 'ou_b'}))
    monkeypatch.setattr(cache, 'staff_directory', source)
    fetch = MagicMock(side_effect=[fields('ou_a'), TimeoutError(), fields('ou_b')])
    monkeypatch.setattr(contact, '_fetch_card', fetch)
    stop = MagicMock()
    stop.is_set.return_value = False
    app = Flask(__name__)
    with app.app_context():
        assert cache.refresh_contacts(store, stop) == dict(refreshed=1, unavailable=0, failed=1)
        assert cache.refresh_contacts(store, stop) is None
        clock[0] += 1801
        assert cache.refresh_contacts(store, stop) == dict(refreshed=1, unavailable=0, failed=0)
        assert cache.refresh_contacts(store, stop) is None
    assert [call.args[0] for call in fetch.call_args_list] == ['ou_a', 'ou_b', 'ou_b']
    source.assert_called_once()


def test_refresh_removes_confirmed_inactive_card_but_preserves_transient_failure(store, monkeypatch):
    clock = timestamp()
    monkeypatch.setattr(cache.time, 'time', lambda: clock)
    for uid in ('ou_a', 'ou_b'):
        store.save(uid, fields(uid), clock - 86400)
    monkeypatch.setattr(cache, 'staff_directory', lambda: ({'A': 'ou_a', 'B': 'ou_b'}, {'ou_a', 'ou_b'}))
    monkeypatch.setattr(contact, '_fetch_card', MagicMock(side_effect=[contact.UnverifiedContact(), TimeoutError()]))
    stop = MagicMock()
    stop.is_set.return_value = False
    with Flask(__name__).app_context():
        result = cache.refresh_contacts(store, stop)
    assert result == dict(refreshed=0, unavailable=1, failed=1)
    assert store.card('ou_a', clock) is None
    assert store.card('ou_b', clock) == fields('ou_b')
    assert store.pending(cache.cycle_at(clock)[1]) == ['ou_b']


def test_failed_directory_read_does_not_replace_previous_snapshot(store, monkeypatch):
    now = timestamp()
    store.replace_directory({'A': 'ou_a'}, {'ou_a'}, 'previous', now)
    monkeypatch.setattr(cache, 'staff_directory', MagicMock(side_effect=TimeoutError()))
    with Flask(__name__).app_context():
        assert cache.refresh_contacts(store)['failed'] == 1
    assert store.resolve('A', now) == (True, 'ou_a')


def test_worker_is_disabled_in_tests_and_by_configuration(monkeypatch):
    app = Flask(__name__)
    app.testing = True
    assert cache.start_contact_cache_worker(app) is None
    app.testing = False
    monkeypatch.setenv('INNOVATION_CONTACT_CACHE_ENABLED', '0')
    assert cache.start_contact_cache_worker(app) is None
