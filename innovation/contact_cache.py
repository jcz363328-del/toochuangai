"""Persist public staff cards and warm them once per Beijing calendar cycle."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Event, Lock, Thread
import time
from uuid import uuid4

import pytds
from flask import current_app
from secret_settings import relocate_storage_path, sql_server_config

EXTENSION = 'innovation_contact_cache'
BEIJING = timezone(timedelta(hours=8))
MAX_AGE = 2 * 86400
FIELDS = {'name', 'nickname', 'open_id', 'avatar', 'department', 'city',
          'leader', 'leader_avatar', 'chat_url'}
_start_lock = Lock()


def cycle_at(now):
    local = datetime.fromtimestamp(now, BEIJING)
    start = local.replace(hour=3, minute=0, second=0, microsecond=0)
    if local < start:
        start -= timedelta(days=1)
    return start.date().isoformat(), start.timestamp()


class ContactCache:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS cards (
                    uid TEXT PRIMARY KEY, payload TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS directory (name TEXT PRIMARY KEY, uid TEXT);
                CREATE TABLE IF NOT EXISTS accounts (uid TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS state (
                    id INTEGER PRIMARY KEY CHECK(id=1), cycle TEXT NOT NULL DEFAULT '',
                    next_attempt REAL NOT NULL DEFAULT 0, owner TEXT NOT NULL DEFAULT '',
                    lease_until REAL NOT NULL DEFAULT 0, directory_cycle TEXT NOT NULL DEFAULT '',
                    directory_updated REAL NOT NULL DEFAULT 0);
                INSERT OR IGNORE INTO state(id) VALUES(1);
            ''')

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def card(self, uid, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as db:
            row = db.execute('SELECT payload FROM cards WHERE uid=? AND updated>=?',
                             (uid, now - MAX_AGE)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, uid, fields, now=None):
        # Only shared card fields belong here, never tokens or private/calendar data.
        payload = {key: fields[key] for key in FIELDS if key in fields} if fields else None
        if payload and payload.get('open_id') != uid:
            raise ValueError('Card identity does not match its cache key')
        with closing(self.connect()) as db, db:
            db.execute('''INSERT INTO cards VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE
                          SET payload=excluded.payload, updated=excluded.updated
                          WHERE excluded.updated>=cards.updated''',
                       (uid, json.dumps(payload, ensure_ascii=False), time.time() if now is None else now))

    def resolve(self, name, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as db:
            updated = db.execute('SELECT directory_updated FROM state WHERE id=1').fetchone()[0]
            if not updated or updated < now - MAX_AGE:
                return False, None
            row = db.execute('SELECT uid FROM directory WHERE name=?', (name,)).fetchone()
        return (True, row[0]) if row else (False, None)

    def departments(self, names, now=None):
        """Read the same verified departments as the contact cards in one query."""
        names = {name.strip() for name in names if name and name.strip()}
        if not names:
            return {}
        cutoff = (time.time() if now is None else now) - MAX_AGE
        placeholders = ','.join('?' for _ in names)
        with closing(self.connect()) as db:
            rows = db.execute(f'''
                SELECT d.name, c.payload
                FROM directory d JOIN cards c ON c.uid = d.uid
                WHERE d.name IN ({placeholders}) AND c.updated >= ?
                  AND (SELECT directory_updated FROM state WHERE id=1) >= ?
            ''', (*names, cutoff, cutoff)).fetchall()
        result = {}
        for name, payload in rows:
            card = json.loads(payload) or {}
            if name == (card.get('name') or '').split('（', 1)[0].strip() and card.get('department'):
                result[name] = card['department']
        return result

    def claim(self, now=None):
        now = time.time() if now is None else now
        cycle, start = cycle_at(now)
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            previous, retry, lease = db.execute(
                'SELECT cycle,next_attempt,lease_until FROM state WHERE id=1').fetchone()
            if lease > now or (previous == cycle and (not retry or retry > now)):
                return None
            owner = uuid4().hex
            db.execute('UPDATE state SET owner=?,lease_until=? WHERE id=1', (owner, now + 300))
        return owner, cycle, start

    def renew(self, owner, now=None):
        with closing(self.connect()) as db, db:
            cursor = db.execute('UPDATE state SET lease_until=? WHERE id=1 AND owner=?',
                                ((time.time() if now is None else now) + 300, owner))
        if not cursor.rowcount:
            raise RuntimeError('Contact warmup lease lost')

    def finish(self, owner, cycle, failed, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as db, db:
            db.execute('''UPDATE state SET cycle=?,next_attempt=?,owner='',lease_until=0
                          WHERE id=1 AND owner=?''', (cycle, now + 1800 if failed else 0, owner))

    def directory_cycle(self):
        with closing(self.connect()) as db:
            return db.execute('SELECT directory_cycle FROM state WHERE id=1').fetchone()[0]

    def replace_directory(self, names, accounts, cycle, now=None):
        with closing(self.connect()) as db, db:
            db.execute('DELETE FROM directory')
            db.executemany('INSERT INTO directory VALUES(?,?)', names.items())
            db.execute('DELETE FROM accounts')
            db.executemany('INSERT INTO accounts VALUES(?)', ((uid,) for uid in accounts))
            db.execute('DELETE FROM cards WHERE uid NOT IN (SELECT uid FROM accounts)')
            db.execute('UPDATE state SET directory_cycle=?,directory_updated=? WHERE id=1',
                       (cycle, time.time() if now is None else now))

    def pending(self, since):
        with closing(self.connect()) as db:
            return [row[0] for row in db.execute('''SELECT accounts.uid FROM accounts
                LEFT JOIN cards USING(uid) WHERE cards.uid IS NULL OR cards.updated<?
                ORDER BY accounts.uid''', (since,))]


def cache_store():
    return current_app.extensions.get(EXTENSION)


def staff_directory():
    """Match the existing primary-table precedence and reject ambiguous names."""
    names, accounts = {}, set()
    with closing(pytds.connect(**sql_server_config())) as db:
        cursor = db.cursor()
        cursor.execute("SELECT OBJECT_ID(N'dbo.feishu_id_tc', N'U')")
        tables = ['feishu_id_tc', 'feishu_id'] if cursor.fetchone()[0] else ['feishu_id']
        for table in tables:
            matches = defaultdict(set)
            cursor.execute(f'SELECT yonghu,feishu_id FROM dbo.{table}')
            for name, uid in cursor.fetchall():
                name = str(name or '').strip()
                # Legacy IDs for a name already bound in the portal table can
                # belong to another Feishu app and cannot be read with this app.
                if name in names or (not name and table == 'feishu_id' and len(tables) > 1):
                    continue
                uid = str(uid or '').strip()
                if not re.fullmatch(r'ou_[a-zA-Z0-9_-]+', uid):
                    continue
                accounts.add(uid)
                if name:
                    matches[name].add(uid)
            for name, ids in matches.items():
                if name not in names:
                    names[name] = next(iter(ids)) if len(ids) == 1 else None
    return names, accounts


def refresh_contacts(store, stop=None):
    from innovation.participant_contact import _fetch_card, UnverifiedContact

    stop = stop or Event()
    claim = store.claim()
    if claim is None:
        return None
    owner, cycle, start = claim
    result = dict(refreshed=0, unavailable=0, failed=0)
    try:
        if store.directory_cycle() != cycle:
            names, accounts = staff_directory()
            if not accounts:
                raise RuntimeError('No staff accounts available for warmup')
            store.replace_directory(names, accounts, cycle)
        for uid in store.pending(start):
            if stop.is_set():
                result['failed'] += 1
                break
            store.renew(owner)
            fetched = time.time()
            try:
                fields = _fetch_card(uid)
            except UnverifiedContact:
                store.save(uid, None, fetched)
                result['unavailable'] += 1
            except Exception:
                result['failed'] += 1
            else:
                store.save(uid, fields, fetched)
                result['refreshed'] += 1
            # Keep one background request chain at a time and yield between people.
            stop.wait(0.2)
    except Exception:
        result['failed'] += 1
    finally:
        store.finish(owner, cycle, bool(result['failed']))
    current_app.logger.info('Innovation card warmup: refreshed=%d unavailable=%d failed=%d',
                            result['refreshed'], result['unavailable'], result['failed'])
    return result


def start_contact_cache_worker(app):
    if app.testing or os.environ.get('INNOVATION_CONTACT_CACHE_ENABLED', '1') != '1':
        return None
    with _start_lock:
        worker = app.extensions.get(EXTENSION + '_worker')
        if worker and worker['thread'].is_alive():
            return worker['thread']
        try:
            store = app.extensions.get(EXTENSION) or ContactCache(
                app.config.get('INNOVATION_CONTACT_CACHE_PATH') or
                relocate_storage_path('D:/tuchuangai/_cache/innovation_contacts.sqlite3'))
        except (OSError, sqlite3.Error):
            app.logger.warning('Innovation card cache unavailable; using live lookups')
            return None
        app.extensions[EXTENSION] = store
        stop = Event()

        def run():
            while not stop.is_set():
                try:
                    with app.app_context():
                        refresh_contacts(store, stop)
                except Exception:
                    app.logger.warning('Innovation card warmup deferred')
                stop.wait(30)

        thread = Thread(target=run, name='innovation-contact-cache', daemon=True)
        app.extensions[EXTENSION + '_worker'] = dict(thread=thread, stop=stop)
        thread.start()
        return thread
