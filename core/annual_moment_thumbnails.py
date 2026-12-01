"""Generate cached previews without changing annual event originals."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
from threading import Lock, BoundedSemaphore

from flask import Response, current_app, redirect, send_file, session, url_for
from PIL import Image, ImageOps, UnidentifiedImageError


THUMBNAIL_SIZE = (640, 640)
_LOCKS = [Lock() for _ in range(32)]
_ENCODERS = BoundedSemaphore(2)
_UNAVAILABLE = '''<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
<rect width="640" height="480" fill="#e5e7eb"/>
<text x="320" y="240" text-anchor="middle" fill="#64748b" font-size="24">暂无缩略图，点击查看原图</text>
</svg>'''


def resolve_source(root_folder, relpath, allowed_extensions):
    root = Path(root_folder).resolve()
    relative = str(relpath).replace('\\', '/')
    source = (root / relative).resolve()
    if (not source.is_relative_to(root) or not source.is_file()
            or source.suffix.lower() not in allowed_extensions):
        raise FileNotFoundError('图片不存在')
    return source


def cached_thumbnail(source, cache_folder):
    stat = source.stat()
    key = hashlib.sha256(
        f'640-jpeg-v1\n{source}\n{stat.st_size}\n{stat.st_mtime_ns}'.encode('utf-8')
    ).hexdigest()
    output = Path(cache_folder) / (key + '.jpg')
    with _LOCKS[int(key[:8], 16) % len(_LOCKS)]:
        if output.is_file():
            return output
        with _ENCODERS:
            output.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as original:
                # JPEG decoders can shrink before allocating the full photograph.
                original.draft('RGB', THUMBNAIL_SIZE)
                original.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
                preview = ImageOps.exif_transpose(original)
                if preview.mode in ('RGBA', 'LA') or 'transparency' in preview.info:
                    rgba = preview.convert('RGBA')
                    preview = Image.new('RGB', rgba.size, 'white')
                    preview.paste(rgba, mask=rgba.getchannel('A'))
                else:
                    preview = preview.convert('RGB')
                # Publish only completed files, including with multiple server processes.
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(dir=output.parent, suffix='.tmp', delete=False) as handle:
                        temporary = Path(handle.name)
                        preview.save(handle, 'JPEG', quality=78, optimize=True)
                    os.replace(temporary, output)
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
    return output


def serve_thumbnail(root_folder, relpath, allowed_extensions, cache_folder):
    if not session.get('feishu_user_id'):
        return redirect(url_for('feishu_auth'))
    try:
        source = resolve_source(root_folder, relpath, allowed_extensions)
    except (OSError, ValueError):
        return '文件不存在', 404
    try:
        output = cached_thumbnail(source, cache_folder)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        current_app.logger.warning('Annual image thumbnail unavailable: %s', source, exc_info=True)
        response = Response(_UNAVAILABLE, mimetype='image/svg+xml')
        response.headers['Cache-Control'] = 'private, max-age=300'
        return response
    response = send_file(output, mimetype='image/jpeg', conditional=True, max_age=3600)
    response.headers['Cache-Control'] = 'private, max-age=3600'
    return response
