"""Provide authenticated infinite canvas bootstrap configuration."""

from __future__ import annotations
import hashlib


def api_infinite_canvas_bootstrap_config(
    *,
    username,
    auth_token,
    _INFINITE_CANVAS_LEGACY_IMAGE_MODELS,
    _INFINITE_CANVAS_OMNIAKEY_IMAGE_MODELS,
    _INFINITE_CANVAS_OMNIAKEY_MODEL,
    _INFINITE_CANVAS_OPENROUTER_IMAGE_MODELS,
    _INFINITE_CANVAS_OPENROUTER_TEXT_MODELS,
    env,
    jsonify,
):
    from .xiaoha.canvas_api_proxy import build_canvas_token
    from .xiaoha.generation_settings import SEEDREAM_MODEL, is_seedream_model
    if not username or not auth_token:
        return jsonify({'success': False, 'message': '缺少画布用户凭证，请重新登录'}), 403
    canvas_token = build_canvas_token(username, auth_token)
    api_key = str(env('OPENROUTER_API_KEY') or '').strip()
    omnia_api_key = str(env('OMNIAKEY_API_KEY') or '').strip()
    ark_available = bool(str(env('ARK_API_KEY') or '').strip())
    omnia_base_url = str(env('OMNIAKEY_BASE_URL') or 'https://api.omniakey.com').strip().rstrip('/')
    if omnia_base_url.lower().endswith('/v1'):
        omnia_base_url = omnia_base_url[:-3]
    if not api_key and not omnia_api_key and not ark_available:
        return jsonify({
            'success': False,
            'message': '图片服务 API Key 未配置',
        }), 503

    legacy_nano_model = 'google/gemini-nano-banana-2.1'
    legacy_image_models = [legacy_nano_model, *[model for model in _INFINITE_CANVAS_LEGACY_IMAGE_MODELS if not is_seedream_model(model)]]
    omnia_image_models = list(_INFINITE_CANVAS_OMNIAKEY_IMAGE_MODELS)
    openrouter_image_models = [model for model in _INFINITE_CANVAS_OPENROUTER_IMAGE_MODELS if not is_seedream_model(model)]
    text_models = list(_INFINITE_CANVAS_OPENROUTER_TEXT_MODELS)
    legacy_channel = {
        'id': 'xiaoha-openrouter',
        'name': '小哈 OpenRouter',
        'baseUrl': 'https://openrouter.ai/api/v1',
        'apiKey': api_key,
        'apiFormat': 'openai',
        'models': [*legacy_image_models, *text_models],
    }
    channels = [
        {
            'id': 'xiaoha-omnia',
            'name': '小哈 OmniaKey',
            'baseUrl': f'{omnia_base_url}/v1',
            'apiKey': omnia_api_key,
            'apiFormat': 'openai',
            'models': omnia_image_models,
        },
        {
            'id': 'xiaoha-openrouter',
            'name': '小哈 OpenRouter',
            'baseUrl': 'https://openrouter.ai/api/v1',
            'apiKey': api_key,
            'apiFormat': 'openai',
            'models': openrouter_image_models + text_models,
        },
    ]
    seedream_models = [SEEDREAM_MODEL] if ark_available else []
    if seedream_models:
        channels.append({
            'id': 'xiaoha-seedream', 'name': 'Seedream 5.5 · 字节官方',
            'baseUrl': '/infinite-canvas/api/omnia/v1',
            'apiKey': canvas_token, 'apiFormat': 'openai',
            'models': seedream_models,
        })
    image_models = (omnia_image_models if omnia_api_key else []) + (openrouter_image_models if api_key else []) + seedream_models
    available_text_models = text_models if api_key else []
    return jsonify({
        'success': True,
        'config': {
            'configVersion': 'seedream-5-5-nano-banana-3-official-' + hashlib.sha256(canvas_token.encode()).hexdigest()[:12],
            'channel': legacy_channel,
            'channels': channels,
            'imageModel': legacy_nano_model,
            'imageModelNext': _INFINITE_CANVAS_OMNIAKEY_MODEL if omnia_api_key else SEEDREAM_MODEL if ark_available else legacy_nano_model,
            'textModel': available_text_models[0] if available_text_models else '',
            'videoModel': '',
            'audioModel': '',
            'imageModels': (legacy_image_models if api_key else []) + seedream_models,
            'imageModelsNext': image_models,
            'textModels': available_text_models,
            'videoModels': [],
            'audioModels': [],
        },
    })
