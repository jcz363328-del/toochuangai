"""Server-side DGX Spark connection and dashboard chat streaming."""
import json
import time

import requests
from flask import Response, jsonify, request

from core.config.secret_settings import env

BASE_URL = 'https://api.toochuangai.com:8443/v1'
MODEL = 'gpt-oss:120b'
MAX_BYTES = 1024 * 1024
TIMEOUT = 240
SYSTEM = (
    '你是图创AI，运行在公司内部部署的 NVIDIA DGX Spark 上，使用 GPT-OSS 120B。'
    '请直接回答用户的问题，默认使用简体中文，除非用户要求其他语言。'
    '当前会话没有联网搜索工具。涉及实时信息时请说明限制，不要编造搜索结果。'
)


def _error(message, status):
    return jsonify(message=message), status


def _messages():
    if request.mimetype != 'application/json':
        raise ValueError
    if (request.content_length or 0) > MAX_BYTES:
        raise OverflowError
    raw = request.stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise OverflowError
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {'messages'}:
        raise ValueError
    rows = data['messages']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 199 or not len(rows) % 2:
        raise ValueError
    history = [{'role': 'system', 'content': SYSTEM}]
    for i, row in enumerate(rows):
        role = 'assistant' if i % 2 else 'user'
        if not isinstance(row, dict) or row.get('role') != role:
            raise ValueError
        text = row.get('content')
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        history.append({'role': role, 'content': text})
    # The upstream has a 2 MiB body limit, including JSON escaping.
    body = json.dumps({'model': MODEL, 'messages': history, 'stream': True}, ensure_ascii=False).encode()
    if len(body) > 2 * MAX_BYTES:
        raise OverflowError
    return body


def _event(**data):
    return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'


def _stream(upstream, deadline):
    """Filter upstream SSE in the backend. Never forward reasoning, tool calls or raw errors."""
    try:
        # Some compatible gateways reply with a single completion even for stream=true.
        if upstream.headers.get('Content-Type', '').startswith('application/json'):
            text = upstream.json()['choices'][0]['message']['content']
            if isinstance(text, str) and text.strip():
                yield _event(content=text)
                yield 'data: [DONE]\n\n'
                return
            raise ValueError
        for line in upstream.iter_lines(chunk_size=128):
            if time.monotonic() >= deadline:
                yield _event(error='生成超时，请重试。')
                return
            if not line.startswith(b'data:'):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == b'[DONE]':
                yield 'data: [DONE]\n\n'
                return
            packet = json.loads(data)
            if 'error' in packet:
                break
            choices = packet.get('choices')
            if not choices:
                continue
            token = (choices[0].get('delta') or {}).get('content')
            if isinstance(token, str) and token:
                yield _event(content=token)
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    finally:
        upstream.close()
    yield _event(error='模型回复中断，请重试。')


def configured_key():
    """Use this credential only with the approved DGX endpoint and model."""
    key = env('SPARK_API_KEY')
    if (not key or env('SPARK_BASE_URL', BASE_URL).rstrip('/') != BASE_URL
            or env('SPARK_MODEL', MODEL) != MODEL):
        return ''
    return key


def respond(*, check_only=False):
    key = configured_key()
    if not key:
        return _error('模型服务配置不完整，请联系管理员。', 503)
    try:
        body = None if check_only else _messages()
    except OverflowError:
        return _error('消息过长，请缩短内容或新建对话。', 413)
    except (ValueError, RecursionError):
        return _error('对话格式有误，请新建对话后重试。', 400)

    deadline = time.monotonic() + TIMEOUT
    try:
        with requests.Session() as client:
            client.trust_env = False
            client.headers.update({'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
            options = {'timeout': (8, 12 if check_only else TIMEOUT), 'allow_redirects': False, 'stream': True}
            if check_only:
                upstream = client.get(BASE_URL + '/models', **options)
            else:
                upstream = client.post(BASE_URL + '/chat/completions', data=body, **options)
            if upstream.status_code != 200:
                upstream.close()
                if upstream.status_code == 429:
                    return _error('模型正忙，请稍后重试。', 429)
                if upstream.status_code in (400, 413):
                    return _error('模型无法处理这段对话，请缩短内容或新建对话。', 400)
                if upstream.status_code in (401, 403):
                    return _error('模型服务鉴权失败，请联系管理员。', 502)
                return _error('模型服务暂不可用，请稍后重试。', 502)
            if check_only:
                with upstream:
                    if any(item.get('id') == MODEL for item in upstream.json()['data']):
                        return jsonify(available=True)
                    return _error('模型尚未就绪，请稍后重试。', 503)
            response = Response(_stream(upstream, deadline), mimetype='text/event-stream')
            response.headers['X-Accel-Buffering'] = 'no'
            response.call_on_close(upstream.close)
            return response
    except requests.Timeout:
        return _error('模型响应超时，请稍后重试。', 504)
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return _error('暂时无法连接模型服务，请稍后重试。', 502)
