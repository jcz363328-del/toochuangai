"""Encrypted, expiring server-side login tokens on the persistent volume."""
from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

from cryptography.fernet import Fernet, InvalidToken


class SessionTokenStore:
    def __init__(self, path, secret_key, namespace=''):
        self.path = Path(path)
        secret = secret_key.encode() if isinstance(secret_key, str) else secret_key
        self.cipher = Fernet(base64.urlsafe_b64encode(
            hashlib.sha256(b'feishu-session-tokens-v1\0' + secret + b'\0' + namespace.encode()).digest()
        ))

    @staticmethod
    def _key(reference):
        return hashlib.sha256(reference.encode()).hexdigest()

    def put(self, reference, token, expires_at, owner):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = json.dumps({'reference': reference, 'token': token,
                              'expires_at': expires_at, 'owner': owner}).encode()
        encrypted = self.cipher.encrypt(payload)
        with closing(sqlite3.connect(self.path, timeout=1)) as connection:
            os.chmod(self.path, 0o600)
            with connection:
                connection.execute('''CREATE TABLE IF NOT EXISTS session_tokens (
                    reference_hash TEXT PRIMARY KEY, encrypted BLOB NOT NULL, expires_at REAL NOT NULL
                )''')
                connection.execute('DELETE FROM session_tokens WHERE expires_at <= ?', (time.time(),))
                connection.execute('INSERT OR REPLACE INTO session_tokens VALUES (?, ?, ?)',
                                   (self._key(reference), encrypted, expires_at))

    def get(self, reference, owner):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=1)) as connection:
            row = connection.execute('SELECT encrypted FROM session_tokens WHERE reference_hash = ?',
                                     (self._key(reference),)).fetchone()
        if row is None:
            return None
        try:
            item = json.loads(self.cipher.decrypt(row[0]))
            # Expiry is also inside the authenticated ciphertext, so changing
            # the database's cleanup column cannot extend a token's lifetime.
            if (item['reference'] != reference or item['owner'] != owner
                    or float(item['expires_at']) <= time.time()):
                return None
            return {'token': item['token'], 'expires_at': item['expires_at']}
        except (InvalidToken, ValueError, KeyError, TypeError):
            return None

    def delete(self, reference):
        if self.path.is_file():
            with closing(sqlite3.connect(self.path, timeout=1)) as connection, connection:
                connection.execute('DELETE FROM session_tokens WHERE reference_hash = ?',
                                   (self._key(reference),))


def token_store():
    from flask import current_app, has_request_context
    from secret_settings import FEISHU_CONFIG, relocate_storage_path

    if not has_request_context():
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
