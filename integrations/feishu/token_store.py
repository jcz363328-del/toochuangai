"""Encrypted, expiring server-side login tokens on the persistent volume."""
from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock
import time
import secrets

from cryptography.fernet import Fernet, InvalidToken


class SessionTokenStore:
    def __init__(self, path, secret_key, namespace=''):
        self.path = Path(path)
        secret = secret_key.encode() if isinstance(secret_key, str) else secret_key
        self.cipher = Fernet(base64.urlsafe_b64encode(
            hashlib.sha256(b'feishu-session-tokens-v1\0' + secret + b'\0' + namespace.encode()).digest()
        ))
        self._schema_lock = Lock()
        self._schema_ready = False

    def _initialize(self):
        with self._schema_lock:
            if self._schema_ready:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
                connection.execute('CREATE TABLE IF NOT EXISTS session_tokens ('
                                   'reference_hash TEXT PRIMARY KEY, encrypted BLOB NOT NULL, expires_at REAL NOT NULL)')
                # An additive migration preserves already-issued login references.
                connection.execute('BEGIN IMMEDIATE')
                columns = {row[1] for row in connection.execute('PRAGMA table_info(session_tokens)')}
                for name, definition in (('refresh_due', 'REAL'), ('lease_id', 'TEXT'),
                                         ('lease_until', 'REAL NOT NULL DEFAULT 0'),
                                         ('failures', 'INTEGER NOT NULL DEFAULT 0')):
                    if name not in columns:
                        connection.execute(f'ALTER TABLE session_tokens ADD COLUMN {name} {definition}')
                connection.execute('CREATE INDEX IF NOT EXISTS session_tokens_refresh_due ON session_tokens(refresh_due)')
            os.chmod(self.path, 0o600)
            self._schema_ready = True

    @staticmethod
    def _retention(item):
        return min(float(item.get('session_expires_at') or item['expires_at']),
                   max(float(item['expires_at']), float(item.get('refresh_expires_at') or 0)))

    def _decode(self, reference_hash, encrypted):
        try:
            item = json.loads(self.cipher.decrypt(encrypted))
            if self._key(item['reference']) != reference_hash or self._retention(item) <= time.time():
                return None
            return item
        except (InvalidToken, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _refresh_due(item):
        if item.get('refresh_token') and float(item.get('refresh_expires_at') or 0) > time.time():
            # Leave room for a transient outage and spread refreshes over a minute.
            jitter = int(hashlib.sha256(item['reference'].encode()).hexdigest()[:4], 16) % 60
            return max(time.time(), min(item['expires_at'], item['refresh_expires_at']) - 300 - jitter)
        return None

    @staticmethod
    def _key(reference):
        return hashlib.sha256(reference.encode()).hexdigest()

    def put(self, reference, token, expires_at, owner, *, refresh_token='',
            refresh_expires_at=0, session_expires_at=0):
        self._initialize()
        item = {'reference': reference, 'token': token, 'expires_at': expires_at, 'owner': owner,
                'session_expires_at': session_expires_at or expires_at,
                'refresh_token': refresh_token, 'refresh_expires_at': refresh_expires_at}
        payload = json.dumps(item).encode()
        encrypted = self.cipher.encrypt(payload)
        with closing(sqlite3.connect(self.path, timeout=1)) as connection:
            with connection:
                connection.execute('DELETE FROM session_tokens WHERE expires_at <= ?', (time.time(),))
                connection.execute('INSERT OR REPLACE INTO session_tokens '
                                   '(reference_hash, encrypted, expires_at, refresh_due) VALUES (?, ?, ?, ?)',
                                   (self._key(reference), encrypted, self._retention(item), self._refresh_due(item)))
        return True

    def session(self, reference, owner):
        if not self.path.is_file():
            return None
        self._initialize()
        with closing(sqlite3.connect(self.path, timeout=1)) as connection:
            row = connection.execute('SELECT encrypted FROM session_tokens WHERE reference_hash = ?',
                                     (self._key(reference),)).fetchone()
        item = self._decode(self._key(reference), row[0]) if row else None
        return item if item and item['reference'] == reference and item['owner'] == owner else None

    def get(self, reference, owner):
        item = self.session(reference, owner)
        if item and float(item['expires_at']) > time.time():
            return {'token': item['token'], 'expires_at': item['expires_at']}
        return None

    def claim_refreshes(self, limit=20, reference=None):
        """Lease credentials across threads/processes without holding a lock over HTTP."""
        if not self.path.is_file():
            return []
        self._initialize()
        now = time.time()
        claims = []
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute('BEGIN IMMEDIATE')
            sql = ('SELECT reference_hash, encrypted, failures FROM session_tokens '
                   'WHERE refresh_due <= ? AND lease_until <= ?')
            params = [now, now]
            if reference is not None:
                sql += ' AND reference_hash = ?'
                params.append(self._key(reference))
            sql += ' ORDER BY refresh_due LIMIT ?'
            params.append(limit)
            for key, encrypted, failures in connection.execute(sql, params).fetchall():
                item = self._decode(key, encrypted)
                if not item or not item.get('refresh_token') or item.get('refresh_expires_at', 0) <= now:
                    connection.execute('UPDATE session_tokens SET refresh_due = NULL WHERE reference_hash = ?', (key,))
                    continue
                lease_id = secrets.token_urlsafe(24)
                connection.execute('UPDATE session_tokens SET lease_id = ?, lease_until = ? WHERE reference_hash = ?',
                                   (lease_id, now + 90, key))
                claims.append({**item, 'lease_id': lease_id, 'failures': failures})
        return claims

    def complete_refresh(self, claim, token, expires_at, refresh_token, refresh_expires_at):
        item = {key: claim[key] for key in ('reference', 'owner', 'session_expires_at')}
        item.update(token=token, expires_at=expires_at, refresh_token=refresh_token,
                    refresh_expires_at=refresh_expires_at)
        encrypted = self.cipher.encrypt(json.dumps(item).encode())
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            # UPDATE only: logging out during HTTP can never recreate the session.
            return connection.execute(
                'UPDATE session_tokens SET encrypted=?, expires_at=?, refresh_due=?, '
                'lease_id=NULL, lease_until=0, failures=0 WHERE reference_hash=? AND lease_id=?',
                (encrypted, self._retention(item), self._refresh_due(item),
                 self._key(claim['reference']), claim['lease_id'])).rowcount == 1

    def fail_refresh(self, claim, permanent=False):
        key = self._key(claim['reference'])
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            if permanent:
                connection.execute('DELETE FROM session_tokens WHERE reference_hash=? AND lease_id=?',
                                   (key, claim['lease_id']))
            else:
                delay = min(900, 60 * (2 ** min(claim['failures'], 4)))
                connection.execute('UPDATE session_tokens SET refresh_due=?, failures=failures+1, '
                                   'lease_id=NULL, lease_until=0 WHERE reference_hash=? AND lease_id=?',
                                   (time.time() + delay, key, claim['lease_id']))

    def delete(self, reference):
        if self.path.is_file():
            with closing(sqlite3.connect(self.path, timeout=1)) as connection, connection:
                connection.execute('DELETE FROM session_tokens WHERE reference_hash = ?',
                                   (self._key(reference),))


def token_store():
    from flask import current_app, has_app_context
    from secret_settings import FEISHU_CONFIG, relocate_storage_path

    if not has_app_context():
        return None
    path = current_app.config.get('FEISHU_USER_TOKEN_STORE_PATH')
    if path is False or (path is None and (current_app.testing or os.environ.get('TC_CONTAINER_MODE') != '1')):
        return None
    path = path or relocate_storage_path('D:/tuchuangai/_auth/feishu_session_tokens.sqlite3')
    if not current_app.secret_key:
        return None
    namespace = str(FEISHU_CONFIG.get('app_id') or '')
    key = (str(path), current_app.secret_key, namespace)
    cached = current_app.extensions.get('feishu_token_store')
    if cached is None or cached[0] != key:
        cached = (key, SessionTokenStore(path, current_app.secret_key, namespace))
        current_app.extensions['feishu_token_store'] = cached
    return cached[1]


def persist_token(operation, reference, **kwargs):
    """Storage outages retain the in-process login behavior."""
    from flask import current_app, session

    try:
        store = token_store()
        if store is None:
            return None
        if operation == 'delete':
            return store.delete(reference)
        owner = str(session.get('feishu_user_id') or '')
        if not owner:
            return None
        if operation == 'put':
            return store.put(reference, owner=owner, **kwargs)
        return store.get(reference, owner)
    except (OSError, sqlite3.Error, ValueError):
        current_app.logger.warning('Persistent Feishu login cache unavailable')
        return None
