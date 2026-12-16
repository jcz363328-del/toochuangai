"""Local model adapter for Toonflow. Only the existing Python services hold upstream keys."""
from __future__ import annotations

import base64
from email.utils import parsedate_to_datetime
import hmac
import math
from pathlib import Path
import re
import time

import requests

from core.config.secret_settings import ai_runtime_config, env
from Department.内容生产工厂.seedance_models import MODEL_ALLOWED_RESOLUTIONS, MODEL_SEEDANCE_2_FAST
from Department.视觉设计部.xiaoha.canvas_api_proxy import (
    CanvasRequestError, canvas_request, generate_canvas_images, proxy_canvas_text, read_canvas_payload,
)
from Department.视觉设计部.xiaoha.generation_settings import IMAGE_MODELS, SEEDREAM_MODEL, resolution_options
from Department.视觉设计部.xiaoha.request_limits import RequestQueueFull


STATE = (Path('/toonflow-state') if env('TC_CONTAINER_MODE') == '1'
         else Path(__file__).resolve().parents[3] / '_non_code_files' / 'toonflow')
RATIOS = ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9']
DURATIONS = list(range(4, 16))


def model_token():
    key = (STATE / 'proxy.key').read_bytes().strip()
    if len(key) != 64:
        raise ValueError('Invalid Toonflow service key')
    return hmac.digest(key, b'toonflow:models:v1', 'sha256').hex()


def video_key():
    return env('SEEDANCE_API_KEY') or env('VOLCENGINE_API_KEY')


def catalog(site):
    ai = ai_runtime_config()
    text = {}
    if ai['api_key'] and ai['base_url']:
        for name in (ai['text_model'], ai['vision_model']):
            if name:
                text[name] = name.split('/')[-1]
    images = {}
    if site.load_omnia_api_key():
        text.update({name: name for name in site.INFINITE_CANVAS_TEXT_MODELS})
        images.update(site.OMNIA_IMAGE_MODEL_LABELS)
    if site.load_ark_api_key():
        images[SEEDREAM_MODEL] = IMAGE_MODELS[SEEDREAM_MODEL]
    media = []
    for name, label in images.items():
        sizes = list(resolution_options(name))
        ratios = ['1:1', *sorted(set(site.GEMINI_IMAGE_ASPECT_RATIOS) - {'1:1'})]
        if name == site.NANO_BANANA_MODEL:
            ratios = [r for r in ratios if r not in ('1:8', '8:1')]
        if name.startswith('gpt-image-'):
            # Xiaoha's GPT presets use square sizes. Do not offer unsupported crops.
            ratios = ['1:1']
        if name.startswith('grok-'):
            ratios, sizes = ['1:1'], ['2K']
        media.append(dict(type='image', modelId=name, label=label, mode=['text', 'multiReference'],
                          imageSizes=sizes, imageRatios=ratios))
    if video_key():
        for name, resolutions in MODEL_ALLOWED_RESOLUTIONS.items():
            media.append(dict(type='video', modelId=name, audio='optional',
                              label='Seedance 2.0 Fast' if name == MODEL_SEEDANCE_2_FAST else 'Seedance 2.0',
                              mode=['text', 'endFrameOptional', ['imageReference:9', 'videoReference:3', 'audioReference:3']],
                              durationResolutionMap=[dict(duration=DURATIONS, resolution=sorted(resolutions, key=len), ratio=RATIOS)]))
    return {'text': [dict(id=name, label=label, reasoningEfforts=False) for name, label in text.items()], 'media': media}


class TextRateLimit(CanvasRequestError):
    """Only a rejected text request can be retried by the caller."""

    def __init__(self, response):
        # Do not expose raw provider errors. They can contain account or request data.
        try:
            data = response.json()
        except ValueError:
            data = {}
        error = data.get('error', data) if isinstance(data, dict) else {}
        reason = str(error).lower()
        self.retry_after = None
        if any(code in reason for code in ('insufficient_quota', 'insufficient balance', '余额不足', '配额已用尽')):
            super().__init__('文本模型可用额度不足，请检查服务商账户或选择其他模型。', 429)
            return
        if any(code in reason for code in ('requests per day', 'tokens per day', 'daily limit', '每日限额')):
            super().__init__('文本模型已达到每日用量上限，请等待额度恢复或选择其他模型。', 429)
            return
        hint = response.headers.get('Retry-After', '').strip()
        try:
            seconds = int(hint) if hint.isdigit() else math.ceil(parsedate_to_datetime(hint).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            seconds = 0
        self.retry_after = max(0, seconds)
        wait = f'{self.retry_after} 秒后' if self.retry_after else '稍后'
        super().__init__(f'文本模型触发限流（HTTP 429），请{wait}在当前会话重试，或选择其他模型。', 429)


def stream_text(handler, site, body):
    if body.get('model') in site.INFINITE_CANVAS_TEXT_MODELS:
        return proxy_canvas_text(handler, site, '/chat/completions', body)
    ai = ai_runtime_config()
    if not ai['api_key'] or not ai['base_url'] or not body.get('model') or body['model'] not in (ai['text_model'], ai['vision_model']):
        raise CanvasRequestError('请选择图创已配置的文本模型')
    headers = {'Authorization': 'Bearer ' + ai['api_key']}
    with requests.post(ai['base_url'].rstrip('/') + '/chat/completions', json=body, headers=headers,
                       stream=True, timeout=(15, 300), allow_redirects=False) as upstream:
        if upstream.status_code == 429:
            raise TextRateLimit(upstream)
        if upstream.status_code != 200:
            raise CanvasRequestError(f'图创文本模型请求失败（HTTP {upstream.status_code}）', 502)
        handler.send_response(200)
        handler.send_header('Content-Type', upstream.headers.get('Content-Type', 'text/event-stream'))
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('Connection', 'close')
        handler.close_connection = True
        handler.end_headers()
        handler._canvas_response_started = True
        for chunk in upstream.iter_content(chunk_size=1024):
            if chunk:
                handler.wfile.write(chunk)
                handler.wfile.flush()


def reference(item, kind):
    mime = item.get('mimeType', '')
    if item.get('type') != 'base64' or not re.fullmatch(kind + r'/[a-zA-Z0-9.+-]+', mime):
        raise CanvasRequestError('参考素材格式错误')
    data = item.get('data', '')
    if not data or not data.isascii():
        raise CanvasRequestError('参考素材为空或编码错误')
    return mime, data


def generate_image(site, body, model):
    ratio = body.get('ratio') or '1:1'
    size = body.get('size') or '2K'
    if ratio not in model['imageRatios'] or size not in model['imageSizes']:
        raise CanvasRequestError('该模型不支持所选比例或分辨率')
    w, h = map(int, ratio.split(':'))
    edge = {'1K': 1024, '1.5K': 1536, '2K': 2048, '4K': 4096}[size]
    scale = math.floor(edge / math.sqrt(w * h) / 2) * 2
    params = {'prompt': body['prompt'], 'model': model['modelId'], 'size': f'{w * scale}x{h * scale}'}
    images = body.get('images') or []
    if len(images) > (10 if model['modelId'] == SEEDREAM_MODEL else 15):
        raise CanvasRequestError('参考图数量超出模型限制')
    files = []
    for index, image in enumerate(images):
        mime, data = reference(image, 'image')
        files.append({'name': f'reference{index}.{mime.split("/")[-1]}', 'type': mime,
                      'data': base64.b64decode(data, validate=True)})
    endpoint = '/images/edits' if files else '/images/generations'
    result = generate_canvas_images(site, endpoint, params, files)
    return {'assets': [dict(type='base64', mediaType='image', mimeType='image/png', data=item['b64_json'])
                       for item in result['data']]}


def video_content(body):
    prompt = str(body.get('prompt') or '').strip()
    if not prompt:
        raise CanvasRequestError('请输入视频提示词')
    labels = {'image': '图片', 'video': '视频', 'audio': '音频', 'firstFrame': '首帧', 'lastFrame': '尾帧'}
    for index, ref in enumerate(body.get('referenceOrder') or [], 1):
        kind = ref['type']
        label = labels.get(kind, f'参考{index}')
        if 'index' in ref:
            label += str(ref['index'] + 1)
        prompt = prompt.replace('{{ref ' + str(index) + '}}', label)
    content = [{'type': 'text', 'text': prompt}]

    def append(item, kind, role):
        mime, data = reference(item, kind)
        field = kind + '_url'
        content.append({'type': field, 'role': role, field: {'url': f'data:{mime};base64,{data}'}})

    first, last = body.get('firstFrame'), body.get('lastFrame')
    if last and not first:
        raise CanvasRequestError('使用尾帧时请同时指定首帧')
    if first:
        append(first, 'image', 'first_frame')
    if last:
        append(last, 'image', 'last_frame')
    for kind, limit in [('image', 9), ('video', 3), ('audio', 3)]:
        items = body.get(kind + 's') or []
        if len(items) > limit or (items and first):
            raise CanvasRequestError('请检查参考素材数量，首尾帧模式不能混用其他参考素材')
        for item in items:
            append(item, kind, 'reference_' + kind)
    return content


def video_task(body, *, poll=False):
    url = env('SEEDANCE_BASE_URL', 'https://ark.cn-beijing.volces.com/api/v3').rstrip('/') + '/content/generations/tasks'
    if not video_key():
        raise CanvasRequestError('未配置 Seedance 服务', 503)
    headers = {'Authorization': 'Bearer ' + video_key()}
    if poll:
        task_id = body.get('taskId', '')
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,160}', task_id):
            raise CanvasRequestError('视频任务编号无效')
        if not hmac.compare_digest(video_receipt(task_id)['proof'], body.get('proof', '')):
            raise CanvasRequestError('请使用 Toonflow 原视频任务查询', 403)
        response = requests.get(url + '/' + task_id, headers=headers, timeout=45, allow_redirects=False)
    else:
        model = body['model']
        ratio, duration = body.get('ratio') or '16:9', body.get('duration') or 5
        resolution = body.get('resolution') or '720p'
        if ratio not in RATIOS or duration not in DURATIONS or resolution not in MODEL_ALLOWED_RESOLUTIONS.get(model, ()):
            raise CanvasRequestError('请检查 Seedance 视频比例、时长和分辨率')
        payload = dict(model=model, content=video_content(body), ratio=ratio, duration=duration,
                       resolution=resolution, generate_audio=bool(body.get('generateAudio')), watermark=True)
        response = requests.post(url, headers=headers, json=payload, timeout=60, allow_redirects=False)
    if not 200 <= response.status_code < 300:
        raise CanvasRequestError(f'Seedance 请求失败（HTTP {response.status_code}）', 502)
    data = response.json()
    if not poll:
        if not data.get('id'):
            raise CanvasRequestError('未收到视频任务编号，请先核对生成记录，避免重复提交', 502)
        return video_receipt(data['id'])
    if data.get('status') in ('failed', 'cancelled', 'canceled', 'expired'):
        return {'failed': True}
    result = (data.get('content') or {}).get('video_url')
    if not result:
        return {'pending': True}
    return {'assets': [dict(type='url', mediaType='video', mimeType='video/mp4', url=result)]}


def video_receipt(task_id):
    # Workspace checkpoints are editable. Only poll tasks submitted by this adapter.
    proof = hmac.digest(model_token().encode(), ('seedance:' + task_id).encode(), 'sha256').hex()
    return {'taskId': task_id, 'proof': proof}


def serve(handler, site, endpoint):
    handler._canvas_response_started = False
    try:
        if handler.client_address[0] != '127.0.0.1' or not hmac.compare_digest(
                handler.headers.get('Authorization', ''), 'Bearer ' + model_token()):
            raise CanvasRequestError('无效的 Toonflow 服务凭证', 403)
        if endpoint == 'catalog':
            handler.send_json(catalog(site))
            return
        with canvas_request():
            body, files = read_canvas_payload(handler)
            if files:
                raise CanvasRequestError('请输入 JSON')
            if endpoint == 'chat/completions':
                return stream_text(handler, site, body)
            if endpoint == 'videoStatus':
                handler.send_json(video_task(body, poll=True))
                return
            model = next((m for m in catalog(site)['media']
                          if endpoint == m['type'] and body.get('model') == m['modelId']), None)
            if not model:
                raise CanvasRequestError('图创未配置所选媒体模型', 400)
            handler.send_json(generate_image(site, body, model) if endpoint == 'image' else video_task(body))
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return
    except Exception as exc:
        if handler._canvas_response_started:
            return
        status = exc.status if isinstance(exc, CanvasRequestError) else 429 if isinstance(exc, RequestQueueFull) else 502
        message = str(exc) if isinstance(exc, (CanvasRequestError, RequestQueueFull)) else '图创模型服务调用失败，请检查服务配置和任务记录'
        error = {'message': message}
        if isinstance(exc, TextRateLimit) and exc.retry_after is not None:
            error.update(code='rate_limit_exceeded', retry_after=exc.retry_after)
        handler.send_json({'error': error}, status=status)
