"""Renew previously authorized Feishu sessions while the browser is closed."""
from __future__ import annotations

import os
import sqlite3
import time
from threading import Event, Lock, Thread

from flask import current_app

from integrations.feishu.token_store import token_store

_start_lock = Lock()


def session_max_age(app):
    return max(3600, min(30 * 86400, int(app.config.get('FEISHU_SESSION_MAX_AGE_SECONDS', 30 * 86400))))


def refresh_claim(store, claim, manager):
    # Count expiry from before the HTTP request, so network time cannot extend it.
    started = time.time()
    try:
        result = manager.refresh_user_access_token(claim['refresh_token'])
        if not result.get('ok'):
            store.fail_refresh(claim, permanent=result.get('permanent', False))
            return False
        data = result['data']
        token = str(data.get('access_token') or '').strip()
        ttl = int(data.get('expires_in') or 0)
        refresh = str(data.get('refresh_token') or '').strip()
        refresh_ttl = int(data.get('refresh_token_expires_in') or data.get('refresh_expires_in') or 0)
        if not token or ttl <= 0 or not refresh or refresh_ttl <= 0:
            # Never reuse a single-use refresh token after a successful exchange.
            store.fail_refresh(claim, permanent=True)
            return False
        return store.complete_refresh(claim, token, started + ttl, refresh,
                                      started + refresh_ttl)
    except Exception:
        # Do not log response bodies, exception text, user IDs, or credentials.
        store.fail_refresh(claim)
        current_app.logger.warning('Feishu background credential refresh deferred')
        return False


def refresh_due_tokens(manager):
    store = token_store()
    if store is None:
        return 0
    completed = 0
    for _ in range(20):
        claims = store.claim_refreshes(limit=1)
        if not claims:
            break
        completed += bool(refresh_claim(store, claims[0], manager))
    return completed


def resolve_persistent_token(reference, owner):
    """Return (storage_available, token, session_alive); never extend old expiry."""
    try:
        store = token_store()
        if store is None:
            return False, None, False
        item = store.session(reference, owner)
        if not item:
            return True, None, False
        if float(item['expires_at']) <= time.time() and item.get('refresh_token'):
            # Normally the worker has already renewed it. This covers service
            # restarts and missed runs without waiting for the next worker tick.
            claims = store.claim_refreshes(limit=1, reference=reference)
            if claims:
                manager = current_app.extensions.get('feishu_token_refresh_manager')
                if manager is None:
                    from department_permissions import permission_manager
                    manager = permission_manager
                refresh_claim(store, claims[0], manager)
            item = store.session(reference, owner)
        if item and float(item['expires_at']) > time.time():
            return True, {'token': item['token'], 'expires_at': item['expires_at']}, True
        return True, None, bool(item)
    except (OSError, sqlite3.Error, ValueError):
        current_app.logger.warning('Persistent Feishu login cache unavailable')
        return False, None, False


def start_token_refresh_worker(app, manager):
    """Authentication housekeeping runs independently of notification jobs."""
    if app.testing or os.environ.get('FEISHU_TOKEN_REFRESH_ENABLED', '1') != '1':
        return None
    with _start_lock:
        existing = app.extensions.get('feishu_token_refresh_worker')
        if existing and existing['thread'].is_alive():
            return existing['thread']
        stop = Event()
        app.extensions['feishu_token_refresh_manager'] = manager

        def run():
            while not stop.is_set():
                try:
                    with app.app_context():
                        refresh_due_tokens(manager)
                except Exception:
                    app.logger.warning('Feishu credential refresh worker will retry')
                stop.wait(30)

        thread = Thread(target=run, name='feishu-token-refresh', daemon=True)
        app.extensions['feishu_token_refresh_worker'] = {'thread': thread, 'stop': stop}
        thread.start()
        print('[auth] Feishu credential refresh worker started', flush=True)
        return thread
