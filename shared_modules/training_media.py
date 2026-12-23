"""List and serve annual event and training media."""

from __future__ import annotations

import re


def _annual_moments_file_size_label(size_bytes):
    try:
        size_value = float(size_bytes or 0)
    except (TypeError, ValueError):
        size_value = 0
    if size_value >= 1024 * 1024 * 1024:
        return f"{size_value / (1024 * 1024 * 1024):.1f} GB"
    if size_value >= 1024 * 1024:
        return f"{size_value / (1024 * 1024):.1f} MB"
    if size_value >= 1024:
        return f"{size_value / 1024:.1f} KB"
    return f"{int(size_value)} B"


def _collect_annual_moment_files(
    folder,
    extensions,
    endpoint,
    *,
    _annual_moments_file_size_label,
    datetime,
    os,
    url_for,
):
    media_files = []
    if not os.path.isdir(folder):
        return media_files

    root_abs = os.path.abspath(folder)
    for current_root, dirs, files in os.walk(root_abs):
        dirs.sort()
        for name in sorted(files):
            file_abs = os.path.abspath(os.path.join(current_root, name))
            ext = os.path.splitext(name)[1].lower()
            if ext not in extensions or not os.path.isfile(file_abs):
                continue
            try:
                stat_info = os.stat(file_abs)
            except OSError:
                continue
            relpath = os.path.relpath(file_abs, root_abs).replace('\\', '/')
            rel_dir = os.path.dirname(relpath).replace('\\', '/')
            media_files.append({
                "name": name,
                "url": url_for(endpoint, relpath=relpath),
                "relpath": relpath,
                "folder_name": rel_dir if rel_dir else "根目录",
                "size": stat_info.st_size,
                "version": f'{stat_info.st_mtime_ns}-{stat_info.st_size}',
                "size_label": _annual_moments_file_size_label(stat_info.st_size),
                "modified_at": datetime.fromtimestamp(stat_info.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    return media_files


def _send_annual_moment_file(
    root_folder,
    relpath,
    allowed_extensions,
    *,
    os,
    redirect,
    send_from_directory,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))

    raw_rel = str(relpath or '').replace('\\', '/').strip()
    if not raw_rel:
        return "文件不存在", 404
    safe_rel = os.path.normpath(raw_rel).replace('\\', '/')
    if safe_rel in {'.', ''} or safe_rel.startswith('../') or safe_rel.startswith('/'):
        return "文件不存在", 404

    root_abs = os.path.abspath(root_folder)
    file_abs = os.path.abspath(os.path.join(root_abs, safe_rel))
    try:
        if os.path.commonpath([root_abs, file_abs]).lower() != root_abs.lower():
            return "文件不存在", 404
    except ValueError:
        return "文件不存在", 404

    safe_name = os.path.basename(file_abs)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in allowed_extensions:
        return "不支持的文件类型", 400
    if not os.path.isfile(file_abs):
        return "文件不存在", 404
    return send_from_directory(os.path.dirname(file_abs), safe_name, as_attachment=False, conditional=True)


def annual_moments(
    *,
    _ANNUAL_MOMENTS_IMAGE_DIR,
    _ANNUAL_MOMENTS_VIDEO_DIR,
    _IMAGE_EXTENSIONS,
    _VIDEO_EXTENSIONS,
    _collect_annual_moment_files,
    os,
    redirect,
    render_template,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))

    from flask import current_app, request
    from core.annual_moment_catalog import get_catalog
    from secret_settings import relocate_storage_path

    cache_folder = current_app.config.get('ANNUAL_MOMENTS_CATALOG_CACHE_DIR') or relocate_storage_path(
        'D:/tuchuangai/_annual_moment_catalog'
    )
    image_catalog = get_catalog(_ANNUAL_MOMENTS_IMAGE_DIR, _IMAGE_EXTENSIONS, cache_folder)
    video_catalog = get_catalog(_ANNUAL_MOMENTS_VIDEO_DIR, _VIDEO_EXTENSIONS, cache_folder)
    kind = request.args.get('kind', 'all')
    if kind not in {'all', 'image', 'video'}:
        kind = 'all'
    query = request.args.get('q', '').strip()
    keyword = query.casefold()
    matches = []
    for media_kind, catalog in [('image', image_catalog), ('video', video_catalog)]:
        if kind not in {'all', media_kind}:
            continue
        matches.extend((media_kind, item) for item in catalog['files']
                       if not keyword or keyword in (item['name'] + ' ' + item['folder_name']).casefold())
    page_size = 60
    total_pages = max(1, (len(matches) + page_size - 1) // page_size)
    page = min(total_pages, max(1, request.args.get('page', 1, type=int) or 1))
    selected = matches[(page - 1) * page_size:page * page_size]
    images, videos = [], []
    for media_kind, record in selected:
        item = dict(record)
        endpoint = 'annual_moment_image_file' if media_kind == 'image' else 'annual_moment_video_file'
        item['url'] = url_for(endpoint, relpath=item['relpath'])
        item['size_label'] = _annual_moments_file_size_label(item['size'])
        (images if media_kind == 'image' else videos).append(item)
    for image in images:
        # A versioned URL also invalidates the browser cache when an original changes.
        image['thumbnail_url'] = url_for(
            'annual_moment_image_thumbnail', relpath=image['relpath'],
            v=image['version'],
        )
    return render_template(
        '培训与活动/annual_moments.html',
        images=images,
        videos=videos,
        image_folder=_ANNUAL_MOMENTS_IMAGE_DIR,
        video_folder=_ANNUAL_MOMENTS_VIDEO_DIR,
        image_folder_exists=image_catalog['exists'],
        video_folder_exists=video_catalog['exists'],
        image_count=len(image_catalog['files']), video_count=len(video_catalog['files']),
        show_images=kind != 'video' and (bool(images) or not videos),
        show_videos=kind != 'image' and (bool(videos) or not images),
        active_filter=kind, search_query=query, page=page, total_pages=total_pages,
        result_count=len(matches),
        previous_url=url_for('annual_moments', page=page - 1, kind=kind, q=query) if page > 1 else None,
        next_url=url_for('annual_moments', page=page + 1, kind=kind, q=query) if page < total_pages else None,
    )


def annual_moment_image_file(
    relpath,
    *,
    _ANNUAL_MOMENTS_IMAGE_DIR,
    _IMAGE_EXTENSIONS,
    _send_annual_moment_file,
):
    return _send_annual_moment_file(_ANNUAL_MOMENTS_IMAGE_DIR, relpath, _IMAGE_EXTENSIONS)


def annual_moment_video_file(
    relpath,
    *,
    _ANNUAL_MOMENTS_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    _send_annual_moment_file,
):
    return _send_annual_moment_file(_ANNUAL_MOMENTS_VIDEO_DIR, relpath, _VIDEO_EXTENSIONS)


def training_videos(
    *,
    redirect,
    render_template,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))
    from core.training_library import discover_modules, LEGACY_ENDPOINTS
    modules = discover_modules()
    for module in modules:
        course = module['course']
        module['url'] = url_for(LEGACY_ENDPOINTS[course]) if course in LEGACY_ENDPOINTS else url_for('training_module', course=course)
    return render_template('培训与活动/training_videos.html', modules=modules)


def _prepare_course_videos(videos, course, url_for):
    for video in videos:
        video['status_url'] = url_for('training_playback_status', course=course, relpath=video['relpath'])
    return videos


def render_training_course(render_template, *, grouped_videos, **context):
    """Keep chapter order, but put clip (2) before clip (10) within each chapter."""
    def lesson_key(video):
        parts = re.split(r'([0-9]+)', video['name'].casefold())
        return [int(part) if i % 2 else part for i, part in enumerate(parts)]

    for group in grouped_videos:
        group['videos'].sort(key=lesson_key)
    return render_template('培训与活动/course_training_videos.html', grouped_videos=grouped_videos, **context)


def folder_training_videos(
    *, folder, page_title, endpoint, extensions, collect_files,
    redirect, render_template, session, url_for,
):
    if not session.get('feishu_user_id'):
        return redirect(url_for('feishu_auth'))
    groups = {}
    for video in _prepare_course_videos(collect_files(folder, extensions, endpoint), 'enterprise-ai', url_for):
        groups.setdefault(video['folder_name'], []).append(video)
    return render_training_course(
        render_template,
        page_title=page_title,
        grouped_videos=[{'folder_name': name, 'videos': videos} for name, videos in groups.items()],
        folder_path=folder,
    )


def chuanshi_training(
    *,
    _CHUANSHI_TRAINING_IMAGE_DIR,
    _CHUANSHI_TRAINING_VIDEO_DIR,
    _IMAGE_EXTENSIONS,
    _VIDEO_EXTENSIONS,
    _collect_annual_moment_files,
    os,
    redirect,
    render_template,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))

    images = _collect_annual_moment_files(
        _CHUANSHI_TRAINING_IMAGE_DIR,
        _IMAGE_EXTENSIONS,
        'chuanshi_training_image_file'
    )
    videos = _collect_annual_moment_files(
        _CHUANSHI_TRAINING_VIDEO_DIR,
        _VIDEO_EXTENSIONS,
        'chuanshi_training_video_file'
    )
    _prepare_course_videos(videos, 'chuanshi', url_for)
    module_folder = os.path.dirname(_CHUANSHI_TRAINING_VIDEO_DIR)
    module_course = 'module:' + os.path.basename(module_folder)
    for current, dirs, files in os.walk(module_folder):
        dirs[:] = sorted(name for name in dirs if not os.path.islink(os.path.join(current, name)))
        if os.path.abspath(current) == os.path.abspath(module_folder):
            dirs[:] = [name for name in dirs if os.path.abspath(os.path.join(current, name)) not in
                       {os.path.abspath(_CHUANSHI_TRAINING_VIDEO_DIR), os.path.abspath(_CHUANSHI_TRAINING_IMAGE_DIR)}]
        for name in sorted(files):
            path = os.path.join(current, name)
            if os.path.islink(path) or os.path.splitext(name)[1].lower() not in _VIDEO_EXTENSIONS:
                continue
            relative = os.path.relpath(path, module_folder).replace('\\', '/')
            videos.append({'name': name, 'folder_name': os.path.dirname(relative) or '根目录',
                           'url': url_for('training_module_file', course=module_course, relpath=relative),
                           'status_url': url_for('training_playback_status', course=module_course, relpath=relative),
                           'size_label': _annual_moments_file_size_label(os.path.getsize(path))})
    groups = {}
    for video in videos:
        groups.setdefault(video['folder_name'], []).append(video)
    return render_training_course(
        render_template,
        page_title='传世培训',
        grouped_videos=[{'folder_name': name, 'videos': items} for name, items in groups.items()],
        training_images=images,
        page_icon='fa-solid fa-photo-film',
        back_url=url_for('training_videos'),
        back_label='返回培训视频',
        activity_date='2026-07-09',
        images=images,
        videos=videos,
        image_folder=_CHUANSHI_TRAINING_IMAGE_DIR,
        video_folder=_CHUANSHI_TRAINING_VIDEO_DIR,
        image_folder_exists=os.path.isdir(_CHUANSHI_TRAINING_IMAGE_DIR),
        video_folder_exists=os.path.isdir(_CHUANSHI_TRAINING_VIDEO_DIR),
    )


def chuanshi_training_image_file(
    relpath,
    *,
    _CHUANSHI_TRAINING_IMAGE_DIR,
    _IMAGE_EXTENSIONS,
    _send_annual_moment_file,
):
    return _send_annual_moment_file(_CHUANSHI_TRAINING_IMAGE_DIR, relpath, _IMAGE_EXTENSIONS)


def chuanshi_training_video_file(
    relpath,
    *,
    _CHUANSHI_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    _send_annual_moment_file,
):
    return _send_annual_moment_file(_CHUANSHI_TRAINING_VIDEO_DIR, relpath, _VIDEO_EXTENSIONS)


def strategy_training_videos(
    *,
    _STRATEGY_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    redirect,
    render_template,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))
    folder = _STRATEGY_TRAINING_VIDEO_DIR
    grouped_videos = []
    if os.path.isdir(folder):
        for current_root, dirs, files in os.walk(folder):
            dirs.sort()
            rel_dir = os.path.relpath(current_root, folder)
            videos = []
            for name in sorted(files):
                file_path = os.path.join(current_root, name)
                ext = os.path.splitext(name)[1].lower()
                if not os.path.isfile(file_path) or ext not in _VIDEO_EXTENSIONS:
                    continue
                if rel_dir in {'.', ''}:
                    video_url = url_for('strategy_training_video_file', filename=name)
                    folder_name = '根目录'
                else:
                    rel_file = os.path.join(rel_dir, name).replace('\\', '/')
                    video_url = url_for('strategy_training_video_file_by_path', relpath=rel_file)
                    folder_name = rel_dir.replace('\\', '/')
                rel_file = os.path.relpath(file_path, folder).replace('\\', '/')
                videos.append({
                    'name': name, 'url': video_url, 'relpath': rel_file,
                    'status_url': url_for('training_playback_status', course='strategy', relpath=rel_file),
                    'size_label': _annual_moments_file_size_label(os.path.getsize(file_path)),
                })
            if videos:
                grouped_videos.append({
                    "folder_name": folder_name,
                    "videos": videos
                })
    return render_training_course(
        render_template,
        page_title='战略分解培训视频',
        grouped_videos=grouped_videos,
        folder_path=folder
    )


def strategy_training_video_file(
    filename,
    *,
    _STRATEGY_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    redirect,
    send_from_directory,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))
    safe_name = os.path.basename(str(filename or ""))
    if not safe_name:
        return "文件不存在", 404
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in _VIDEO_EXTENSIONS:
        return "不支持的文件类型", 400
    file_path = os.path.join(_STRATEGY_TRAINING_VIDEO_DIR, safe_name)
    if not os.path.isfile(file_path):
        return "文件不存在", 404
    return send_from_directory(_STRATEGY_TRAINING_VIDEO_DIR, safe_name, as_attachment=False)


def strategy_training_video_file_in_folder(
    folder,
    filename,
    *,
    _STRATEGY_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    redirect,
    send_from_directory,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))
    safe_folder = os.path.basename(str(folder or ""))
    safe_name = os.path.basename(str(filename or ""))
    if not safe_folder or not safe_name:
        return "文件不存在", 404
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in _VIDEO_EXTENSIONS:
        return "不支持的文件类型", 400
    target_dir = os.path.join(_STRATEGY_TRAINING_VIDEO_DIR, safe_folder)
    file_path = os.path.join(target_dir, safe_name)
    if not os.path.isdir(target_dir) or not os.path.isfile(file_path):
        return "文件不存在", 404
    return send_from_directory(target_dir, safe_name, as_attachment=False)


def strategy_training_video_file_by_path(
    relpath,
    *,
    _STRATEGY_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    redirect,
    send_from_directory,
    session,
    url_for,
):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return redirect(url_for('feishu_auth'))
    raw_rel = str(relpath or '').replace('\\', '/').strip()
    if not raw_rel:
        return "文件不存在", 404
    safe_rel = os.path.normpath(raw_rel).replace('\\', '/')
    if safe_rel in {'.', ''} or safe_rel.startswith('../') or safe_rel.startswith('/'):
        return "文件不存在", 404
    root_abs = os.path.abspath(_STRATEGY_TRAINING_VIDEO_DIR)
    file_abs = os.path.abspath(os.path.join(root_abs, safe_rel))
    try:
        if os.path.commonpath([root_abs, file_abs]).lower() != root_abs.lower():
            return "文件不存在", 404
    except ValueError:
        return "文件不存在", 404
    safe_name = os.path.basename(file_abs)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in _VIDEO_EXTENSIONS:
        return "不支持的文件类型", 400
    if not os.path.isfile(file_abs):
        return "文件不存在", 404
    return send_from_directory(os.path.dirname(file_abs), safe_name, as_attachment=False)


def rococo_training_videos(
    *,
    _ROCOCO_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    render_template,
    url_for,
):
    root_folder = _ROCOCO_TRAINING_VIDEO_DIR
    grouped_videos = []
    if os.path.isdir(root_folder):
        for folder_name in sorted(os.listdir(root_folder)):
            folder_path = os.path.join(root_folder, folder_name)
            if not os.path.isdir(folder_path):
                continue
            videos = []
            for current_dir, dir_names, file_names in os.walk(folder_path):
                dir_names.sort()
                for name in sorted(file_names):
                    file_path = os.path.join(current_dir, name)
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in _VIDEO_EXTENSIONS:
                        continue
                    rel_file = os.path.relpath(file_path, root_folder).replace('\\', '/')
                    display_name = os.path.relpath(file_path, folder_path).replace('\\', ' / ')
                    videos.append({
                        'name': display_name,
                        'url': url_for('rococo_training_video_file_by_path', relpath=rel_file),
                        'status_url': url_for('training_playback_status', course='rococo', relpath=rel_file),
                        'size_label': _annual_moments_file_size_label(os.path.getsize(file_path)),
                    })
            grouped_videos.append({
                "folder_name": folder_name,
                "videos": videos
            })
    return render_training_course(
        render_template,
        page_title='洛可可培训',
        grouped_videos=grouped_videos,
        folder_path=root_folder
    )


def rococo_training_video_file(
    folder,
    filename,
    *,
    _ROCOCO_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    send_from_directory,
):
    safe_folder = os.path.basename(str(folder or ""))
    safe_name = os.path.basename(str(filename or ""))
    if not safe_folder or not safe_name:
        return "文件不存在", 404
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in _VIDEO_EXTENSIONS:
        return "不支持的文件类型", 400
    target_dir = os.path.join(_ROCOCO_TRAINING_VIDEO_DIR, safe_folder)
    file_path = os.path.join(target_dir, safe_name)
    if not os.path.isdir(target_dir) or not os.path.isfile(file_path):
        return "文件不存在", 404
    return send_from_directory(target_dir, safe_name, as_attachment=False)


def rococo_training_video_file_by_path(
    relpath,
    *,
    _ROCOCO_TRAINING_VIDEO_DIR,
    _VIDEO_EXTENSIONS,
    os,
    send_from_directory,
):
    raw_rel = str(relpath or '').replace('\\', '/').strip()
    if not raw_rel:
        return "文件不存在", 404
    safe_rel = os.path.normpath(raw_rel).replace('\\', '/')
    if safe_rel in {'.', ''} or safe_rel.startswith('../') or safe_rel.startswith('/'):
        return "文件不存在", 404
    root_abs = os.path.abspath(_ROCOCO_TRAINING_VIDEO_DIR)
    file_abs = os.path.abspath(os.path.join(root_abs, safe_rel))
    try:
        if os.path.commonpath([root_abs, file_abs]).lower() != root_abs.lower():
            return "文件不存在", 404
    except ValueError:
        return "文件不存在", 404
    safe_name = os.path.basename(file_abs)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in _VIDEO_EXTENSIONS:
        return "不支持的文件类型", 400
    if not os.path.isfile(file_abs):
        return "文件不存在", 404
    return send_from_directory(os.path.dirname(file_abs), safe_name, as_attachment=False)
