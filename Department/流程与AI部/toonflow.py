"""Serve the Toonflow web client and streaming APIs under the portal's AI gate."""
import os
from pathlib import Path
from urllib.parse import quote

import requests
from flask import Response, jsonify, request


HOME = (Path('/toonflow-state') if os.environ.get('TC_CONTAINER_MODE') == '1'
        else Path(__file__).resolve().parents[3] / '_non_code_files' / 'toonflow')
UPSTREAM = 'http://127.0.0.1:18300'


def proxy(subpath):
    if any(part in {'.', '..'} for part in subpath.split('/')) or '\\' in subpath:
        return jsonify(code=404, message='页面不存在'), 404
    origin = request.headers.get('Origin')
    if (origin and origin != request.host_url.rstrip('/')) or request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return jsonify(code=403, message='请从图创 AI 工作台进入 Toonflow。'), 403

    # Never forward the portal's session cookie or trust a client-supplied proxy key.
    headers = {
        name: value for name, value in request.headers.items()
        if name.lower() in {'accept', 'accept-language', 'authorization', 'content-type',
                            'if-none-match', 'if-modified-since', 'range', 'if-range',
                            'x-toonflow-workspace'}
    }
    headers['X-Toonflow-Local-Client'] = '0'
    headers['Accept-Encoding'] = 'identity'
    if origin:
        headers['Origin'] = UPSTREAM
    if request.referrer and request.referrer.startswith(request.host_url + 'ai/toonflow/'):
        headers['Referer'] = UPSTREAM + '/'

    send_body = request.content_length or (
        request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and request.environ.get('wsgi.input_terminated')
    )
    try:
        headers['X-Portal-Key'] = (HOME / 'proxy.key').read_text(encoding='ascii').strip()
        with requests.Session() as client:
            client.trust_env = False
            upstream = client.request(
                request.method, UPSTREAM + '/' + quote(subpath, safe='/'),
                params=request.query_string, headers=headers,
                data=request.stream if send_body else None,
                stream=True, allow_redirects=False, timeout=(3, 1800),
            )
    except (OSError, requests.RequestException):
        if subpath.startswith('api/'):
            return jsonify(code=503, message='Toonflow 服务暂未就绪，请稍后重试。'), 503
        return 'Toonflow 服务暂未就绪，请稍后刷新或联系管理员。', 503

    response = Response(upstream.iter_content(chunk_size=65536), status=upstream.status_code)
    response.call_on_close(upstream.close)
    for header in ('Content-Type', 'Content-Disposition', 'Content-Range', 'Accept-Ranges',
                   'Cache-Control', 'ETag', 'Last-Modified', 'X-Toonflow-Settings-Revision'):
        if header in upstream.headers:
            response.headers[header] = upstream.headers[header]
    # requests decompresses encoded bodies, so only reuse an unencoded length.
    if 'Content-Length' in upstream.headers and not upstream.headers.get('Content-Encoding'):
        response.headers['Content-Length'] = upstream.headers['Content-Length']
    if not subpath or subpath.startswith('api/'):
        response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Accel-Buffering'] = 'no'
    return response
