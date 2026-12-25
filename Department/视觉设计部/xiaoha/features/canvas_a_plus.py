"""A+ canvas nodes reuse the existing A+ job implementations and history storage."""
FEATURE_KEYS = {
    'poster_fusion',
    'mobile_adaptation',
    "seedream_coordinate_edit",
    'seedream_layers', 'seedream_mark_edit',
    'a_plus_reference_lab', 'a_plus_style_model_replace',
    'a_plus_first_screen_selling_points', 'amazon_to_walmart_a_plus',
    'a_plus_hero_style_reverse',
}


def build_context(site, feature, files, prompt, username):
    key = feature['key']
    minimum = int(feature.get('min_images') or 1)
    maximum = int(feature.get('max_input_images') or 10)
    if key in {'amazon_to_walmart_a_plus', 'seedream_layers'}:
        maximum = 1
    if key == 'seedream_mark_edit':
        maximum = 9  # The worker inserts the annotated original as the second image.
    if not minimum <= len(files) <= maximum:
        raise ValueError(f"{feature['name']}需要连接{minimum}到{maximum}张图片，按连接顺序确定主体和参考。")
    layout = site.get_main_image_a_plus_layout()
    context = {
        'feature': dict(feature), 'model': site.NANO_BANANA_MODEL,
        'prompt': site.build_prompt(feature, prompt, site.DEFAULT_ASPECT_RATIO, ''),
        'custom_prompt': prompt, 'uploaded_files': files,
        'output_mode': 'image', 'max_output_images': 1,
        'target_size': tuple(feature.get('target_size') or layout['target_size']),
        'aspect_ratio': site.DEFAULT_ASPECT_RATIO, 'account_name': username,
        'main_image_a_plus_mode': site.MAIN_IMAGE_A_PLUS_MODE_FREE,
        'hero_reverse_count': 1, 'hero_reverse_size': [0, 0],
        'a_plus_first_screen_requirements': prompt,
        'a_plus_first_screen_keep_height': 0,
    }
    if key == 'a_plus_reference_lab':
        style = site.resolve_a_plus_reference_style('auto', prompt)
        context['a_plus_reference_lab_style_key'] = style
        context['a_plus_source_repair_enabled'] = False
        context['prompt'] += "\n" + site.build_a_plus_reference_lab_instruction(
            style, layout['key'], len(files), 0, prompt, auto_repair_crops=False)
    if key == 'a_plus_first_screen_selling_points':
        context['target_size'] = site.get_uploaded_input_dimensions(files[0])
    return context


def run_node(site, feature, files, prompt, username, method=None, font_boxes=None, primary_reference_percent=80,
             seedream_settings=None, poster_selections=None, selling_point_order=None, mobile_screen_count=None):
    if feature['key'] not in FEATURE_KEYS:
        raise ValueError('不支持的A+画布功能')
    if feature['key'] == 'mobile_adaptation':
        from .mobile_adaptation import build_context as mobile_context
        if len(files) != 1:
            raise ValueError("手机版适配需要且仅支持一张原图")
        source = site.image_bytes_to_data_url(files[0]['data'], files[0]['type'])
        return site.run_feature_job(mobile_context(site, feature, source, mobile_screen_count, username))
    if feature['key'] == 'a_plus_first_screen_selling_points':
        feature = dict(feature, selling_point_order=selling_point_order)
    context = build_context(site, feature, files, prompt, username)
    if feature['key'] in {'seedream_layers', 'seedream_mark_edit'}:
        context.update(build_seedream_settings(site, feature['key'], prompt, seedream_settings))
    if feature['key'] == 'poster_fusion':
        from .poster_fusion import build_prompt
        context['poster_fusion_notes'] = prompt
        context['poster_fusion_primary_reference_percent'] = primary_reference_percent
        context['poster_fusion_selections'] = poster_selections
        context['prompt'] = build_prompt(prompt, primary_reference_percent, poster_selections, len(files))
        context['aspect_ratio'] = '4:3'
    if feature['key'] == 'seedream_coordinate_edit':
        from ..generation_settings import seedream_size_for_canvas
        from .seedream_tools import validate_marks
        if len(files) != 2 or not isinstance(font_boxes, list) or not font_boxes:
            raise ValueError("请上传原图、字体参考图并框选文字")
        if any(not isinstance(box, list) or len(box) != 4 for box in font_boxes):
            raise ValueError("文字选框无效")
        context['seedream_marks'] = validate_marks([{"type": "rect", "points": [box[:2], box[2:]]} for box in font_boxes], coordinates=True)
        context['model'] = site.ARK_SEEDREAM_MODEL
        width, height = site.get_uploaded_input_dimensions(files[0])
        context['seedream_options'] = {'size': seedream_size_for_canvas(width, height)}
        context['prompt'] = "仅将图1选框内文字的字体改成图2参考字形。保持原文字、位置、颜色、背景和框外内容。" + prompt
    if feature['key'] == 'a_plus_first_screen_selling_points':
        if method == 'seedream-5-5':
            context['model'] = site.ARK_SEEDREAM_MODEL
        elif method not in (None, 'nano-banana-2', 'nano-banana-3'):
            raise ValueError('不支持的卖点融合模型')
    if feature['key'] == 'a_plus_hero_style_reverse':
        analysis = site.analyze_hero_style_reverse_reference(files[0], prompt)
        context['prompt'] = str(analysis.get('prompt') or '').strip()
        if not context['prompt']:
            raise RuntimeError('首屏风格逆向未返回可用提示词')
    result = site.run_feature_job(context)
    images = list(result.get('images') or [])
    if not images:
        raise RuntimeError('A+功能未返回图片，请查看任务错误后重试。')
    return result


def build_seedream_settings(site, key, prompt, settings):
    from ..generation_settings import SEEDREAM_DEFAULT_LAYER_IMAGES, SEEDREAM_MAX_LAYER_IMAGES
    from .seedream_tools import compose_edit_prompt, validate_marks
    settings = {} if settings is None else settings
    if not isinstance(settings, dict):
        raise ValueError('Seedream 设置格式无效')
    is_layers = key == 'seedream_layers'
    size = settings.get('size', 'auto' if is_layers else '2K')
    if size not in (['auto', '1K', '1.5K', '2K'] if is_layers else ['1K', '1.5K', '2K']):
        raise ValueError('不支持的 Seedream 分辨率')
    options = {'size': size, 'output_format': 'png', 'response_format': 'url'}
    context = {'model': site.ARK_SEEDREAM_MODEL, 'prompt': prompt, 'seedream_options': options}
    if is_layers:
        maximum = settings.get('maxImages', SEEDREAM_DEFAULT_LAYER_IMAGES)
        recognize = settings.get('textRecognition', False)
        if type(maximum) is not int or not 2 <= maximum <= SEEDREAM_MAX_LAYER_IMAGES:
            raise ValueError(f'最大图片数应在2–{SEEDREAM_MAX_LAYER_IMAGES}之间（含底图）')
        if type(recognize) is not bool:
            raise ValueError('识别图层文字设置无效')
        options['layer_decomposition_options'] = {'max_images': maximum, 'text_recognition': recognize}
    else:
        marks = validate_marks(settings.get('marks', []))
        notes = settings.get('regionNotes', {})
        if not isinstance(notes, dict) or any(not isinstance(value, str) for value in notes.values()):
            raise ValueError('标记区域要求格式无效')
        compose_edit_prompt(key, prompt, marks, notes)
        background = settings.get('background', 'opaque')
        if background not in {'opaque', 'auto', 'transparent'}:
            raise ValueError('背景类型无效')
        options['background'] = background
        context.update(seedream_marks=marks, seedream_region_notes=notes)
    return context


def prepare_psd_download(site, result, username):
    import uuid
    from pathlib import Path
    from urllib.parse import urlencode
    original = result.get('psd_path')
    if not original:
        return ''
    name = uuid.uuid4().hex + '.psd'
    directory = site.ensure_feature_output_dir('a_plus_canvas')
    (directory / name).write_bytes(Path(original).read_bytes())
    return '/infinite-canvas/api/a-plus-psd?' + urlencode({
        site.AUTH_QUERY_USER_KEY: username, site.AUTH_QUERY_TOKEN_KEY: site.build_auth_token(username),
        'file': name, 'asset_token': site.build_auth_token(username + ':a_plus_canvas:' + name),
    })


def serve_psd(handler, site, query_text):
    import hmac
    import re
    from urllib.parse import parse_qs
    query = parse_qs(query_text)
    username = (query.get(site.AUTH_QUERY_USER_KEY) or [''])[0]
    token = (query.get(site.AUTH_QUERY_TOKEN_KEY) or [''])[0]
    name = (query.get('file') or [''])[0]
    asset_token = (query.get('asset_token') or [''])[0]
    if (not username or not re.fullmatch(r'[0-9a-f]{32}\.psd', name)
            or not hmac.compare_digest(token, site.build_auth_token(username))
            or not hmac.compare_digest(asset_token, site.build_auth_token(username + ':a_plus_canvas:' + name))):
        handler.send_json({'success': False, 'message': '无效的PSD下载凭证'}, status=403)
        return
    path = site.ensure_feature_output_dir('a_plus_canvas') / name
    if not path.is_file():
        handler.send_json({'success': False, 'message': 'PSD文件不存在'}, status=404)
        return
    handler.send_response(200)
    handler.send_header('Content-Type', 'image/vnd.adobe.photoshop')
    handler.send_header('Content-Length', str(path.stat().st_size))
    handler.send_header('Content-Disposition', 'attachment; filename="A-plus.psd"')
    handler.send_header('Cache-Control', 'private, no-store')
    handler.end_headers()
    with path.open('rb') as stream:
        import shutil
        shutil.copyfileobj(stream, handler.wfile)
