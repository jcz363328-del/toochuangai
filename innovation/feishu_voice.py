"""Short-lived H5 signatures for the existing Feishu application.

Tickets and app credentials stay on the server. This endpoint only signs
innovation pages on the requesting origin; it does not fetch client URLs.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from urllib.parse import urlsplit

import requests
from flask import current_app, jsonify, request, session

from secret_settings import get_feishu_config
from innovation.voice_assistant import _error, _protected, _reserve

_ticket_lock = threading.Lock()
_cached_ticket = None
_API = 'https://open.feishu.cn/open-apis/'


def _post(path, **kwargs):
    response = requests.post(_API + path, timeout=(5, 10), allow_redirects=False, **kwargs)
    if response.status_code != 200:
        raise ValueError('Feishu unavailable')
    data = response.json()
    if not isinstance(data, dict) or data.get('code') != 0:
        raise ValueError('Feishu rejected request')
    return data


def _ticket(config):
    global _cached_ticket
    # Include a digest of the secret so credential rotation invalidates the cache.
    key = (config['app_id'], hashlib.sha256(config['app_secret'].encode()).hexdigest())
    with _ticket_lock:
        now = time.monotonic()
        if _cached_ticket and _cached_ticket[0] == key and _cached_ticket[2] > now:
            return _cached_ticket[1]
        token = _post('auth/v3/tenant_access_token/internal', json={
            'app_id': config['app_id'], 'app_secret': config['app_secret'],
        }).get('tenant_access_token')
        if not isinstance(token, str) or not token:
            raise ValueError('Missing token')
        data = _post('jssdk/ticket/get', json={}, headers={'Authorization': 'Bearer ' + token}).get('data')
        if not isinstance(data, dict) or not isinstance(data.get('ticket'), str) or not data['ticket']:
            raise ValueError('Missing ticket')
        ttl = min(int(data.get('expire_in', 0)), 7200)
        if ttl <= 0:
            raise ValueError('Invalid ticket expiry')
        _cached_ticket = (key, data['ticket'], now + max(0, ttl - 300))
        return data['ticket']


def _origin(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Invalid URL')
    return parsed.scheme, parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == 'https' else 80)


@_protected
def voice_feishu_diagnostic():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or payload.get('stage') != 'config':
        return _error('无效的录音诊断', 400)
    code = payload.get('code')
    if type(code) is not int or abs(code) >= 10**10:
        return _error('无效的录音诊断', 400)
    if not _reserve():
        return _error('操作有点频繁，请稍后再试。', 429)
    current_app.logger.warning('Innovation Feishu voice diagnostic: stage=config code=%s', code)
    return jsonify(success=True)


@_protected
def voice_feishu_config():
    payload = request.get_json(silent=True)
    page_url = payload.get('url') if isinstance(payload, dict) else None
    try:
        if not isinstance(page_url, str) or len(page_url) > 4096 or any(ord(c) < 33 for c in page_url) or '\\' in page_url:
            raise ValueError('Invalid URL')
        # Match location.href.split('#')[0] exactly, preserving query ordering.
        page_url = page_url.split('#', 1)[0]
        parsed = urlsplit(page_url)
        if _origin(page_url) != _origin(request.host_url) or not (
                parsed.path == '/innovation' or parsed.path.startswith('/innovation/')):
            raise ValueError('Foreign page')
        if request.headers.get('Origin') and _origin(request.headers['Origin']) != _origin(page_url):
            raise ValueError('Foreign origin')
    except ValueError:
        return _error('飞书录音页面地址校验失败，请从应用入口重新打开。', 400)

    config = get_feishu_config()
    if not config.get('app_id') or not config.get('app_secret'):
        return _error('飞书录音尚未配置，请联系管理员检查应用配置。', 503)
    identity_app = session.get('feishu_identity_app_id')
    if identity_app and identity_app != config['app_id']:
        return _error('飞书应用身份已变更，请重新绑定身份后再试。', 403)
    if not _reserve():
        return _error('操作有点频繁，请稍后再试。', 429)
    try:
        ticket = _ticket(config)
        nonce = secrets.token_urlsafe(24)
        timestamp = int(time.time() * 1000)
        raw = f'jsapi_ticket={ticket}&noncestr={nonce}&timestamp={timestamp}&url={page_url}'
        signature = hashlib.sha1(raw.encode('utf-8')).hexdigest()
    except (requests.RequestException, ValueError, TypeError):
        # Provider responses may contain credentials; never return or log them.
        return _error('暂时无法连接飞书录音服务，请稍后重新打开助手。', 502)
    response = jsonify(success=True, appId=config['app_id'], timestamp=timestamp,
                       nonceStr=nonce, signature=signature)
    response.headers['Cache-Control'] = 'no-store'
    return response
