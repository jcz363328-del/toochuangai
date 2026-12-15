"""Resolve proposal participants through the portal's Feishu directory."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import re
import sqlite3
from threading import Lock
from time import monotonic

import pytds
from flask import abort, jsonify, request, session, current_app, has_app_context
from bjc import sf_db
from department_permissions import permission_manager
from innovation.leaderboard import EMBLEM_TIERS, load_emblem_ranks
from integrations.feishu.avatars import feishu_avatar_url as _avatar
from secret_settings import sql_server_config
from innovation.contact_cache import cache_store

_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="innovation-avatar")
_rank_lock = Lock()
_rank_cache = None


def _ranks():
    """One full ranking per minute, shared across pages and avatar batches."""
    global _rank_cache
    with _rank_lock:
        if _rank_cache is None or monotonic() >= _rank_cache[0]:
            try:
                ranks = load_emblem_ranks(sf_db)
            except Exception:
                if _rank_cache is None:
                    raise
                current_app.logger.warning('Using last known innovation ranks')
                _rank_cache = (monotonic() + 10, _rank_cache[1])
            else:
                _rank_cache = (monotonic() + 60, ranks)
        return _rank_cache[1]


def _directory(names):
    matches = defaultdict(set)
    if not names:
        return {}
    known = {}
    remaining = []
    store = cache_store() if has_app_context() else None
    for name in names:
        try:
            found, uid = store.resolve(name) if store else (False, None)
        except (OSError, sqlite3.Error):
            found, uid = False, None
        if found:
            if uid:
                known[name] = uid
        else:
            remaining.append(name)
    if not remaining:
        return known
    with closing(pytds.connect(**sql_server_config())) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT OBJECT_ID(N'dbo.feishu_id_tc', N'U')")
        tables = ['feishu_id_tc', 'feishu_id'] if cursor.fetchone()[0] else ['feishu_id']
        for table in tables:
            pending = [name for name in remaining if name not in matches]
            if not pending:
                break
            placeholders = ','.join(['%s'] * len(pending))
            cursor.execute(
                f"SELECT yonghu, feishu_id FROM dbo.{table} "
                f"WHERE LTRIM(RTRIM(yonghu)) IN ({placeholders})",
                tuple(pending),
            )
            for name, uid in cursor.fetchall():
                uid = (uid or '').strip()
                if re.fullmatch(r'ou[_-][a-zA-Z0-9_-]+', uid):
                    matches[name.strip()].add(uid)
    return {**known, **{name: next(iter(ids)) for name, ids in matches.items() if len(ids) == 1}}


def _lookup(uid):
    info = permission_manager.get_user_info_by_user_id(uid) or {}
    return info.get('name', '').split('（', 1)[0].strip(), _avatar(info.get('avatar'))


def _batch():
    uid = str(session.get('feishu_user_id') or '').strip()
    if not uid:
        abort(401)
    body = request.get_json(silent=True)
    names = body.get('names', []) if isinstance(body, dict) else None
    if (not isinstance(names, list) or len(names) > 20 or
            any(not isinstance(n, str) or len(n) > 80 for n in names)):
        abort(400)
    return uid, body, {name.strip() for name in names if name.strip()}


def participant_emblems():
    _, body, names = _batch()
    try:
        ranks = _ranks()
    except Exception:
        current_app.logger.exception('Innovation ranks unavailable')
        return jsonify(success=False), 503
    last = EMBLEM_TIERS[-1][1]
    emblems = {name: ranks.get(name, last) for name in names}
    if body.get('me'):
        viewer = str(session.get('feishu_user_name') or session.get('user_name') or '').split('（', 1)[0].strip()
        emblems[''] = ranks.get(viewer, last)
    response = jsonify(emblems=emblems)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def participant_avatars():
    uid, body, names = _batch()
    me = _avatar(session.get('feishu_avatar')) if body.get('me') else ''
    try:
        users = _directory(names)
    except Exception:
        current_app.logger.exception('Innovation avatar directory unavailable')
        users = {}
    ids = set(users.values())
    if body.get('me') and not me and uid.startswith('ou_'):
        ids.add(uid)
    profiles = {}
    store = cache_store()
    for key in ids:
        try:
            cached = store.card(key) if store else None
        except (OSError, sqlite3.Error, ValueError):
            cached = None
        if cached:
            profiles[key] = (cached['name'].split('（', 1)[0].strip(), _avatar(cached.get('avatar')))
    jobs = {key: _workers.submit(_lookup, key) for key in ids if key not in profiles}
    for key, job in jobs.items():
        try:
            profiles[key] = job.result()
        except Exception:
            current_app.logger.warning('Feishu avatar unavailable')
    avatars = {}
    for name, key in users.items():
        actual, url = profiles.get(key, ('', ''))
        if actual == name and url:
            avatars[name] = url
    if body.get('me') and not me:
        me = profiles.get(uid, ('', ''))[1]
    response = jsonify(avatars=avatars, me=me)
    response.headers['Cache-Control'] = 'private, no-store'
    return response
