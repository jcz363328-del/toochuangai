"""Durable, serial generation of browser-friendly training videos."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from secret_settings import relocate_storage_path
from core.training_library import course_root, cache_source_path

FOLDERS = {
    'enterprise-ai': '企业级AI运营体系的构建和落地',
    'strategy': '3.17-战略分解培训',
    'rococo': '洛可可培训',
    'chuanshi': '2026-7-9传世启动仪式/视频',
}
EXTENSIONS = {'.mp4', '.mov', '.m4v', '.webm', '.avi', '.mkv'}


def resolve_source(course, relpath):
    root = course_root(course, relocate_storage_path).resolve()
    relative = str(relpath).replace('\\', '/')
    source = (root / relative).resolve()
    if not source.is_relative_to(root) or source.suffix.lower() not in EXTENSIONS or not source.is_file():
        raise FileNotFoundError('视频不存在')
    return source


def cache_root():
    return Path(relocate_storage_path('D:/tuchuangai/_training_streams'))


def identity(source):
    stat = source.stat()
    canonical = cache_source_path(source, relocate_storage_path)
    return hashlib.sha256(f'1080p-v1\n{canonical}\n{stat.st_size}\n{stat.st_mtime_ns}'.encode()).hexdigest()


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        json.dump(data, output, ensure_ascii=False)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def status(course, relpath, *, enqueue=False):
    source = resolve_source(course, relpath)
    key = identity(source)
    root = cache_root()
    output = root / (key + '.mp4')
    if output.is_file():
        return {'status': 'ready', 'size': output.stat().st_size}, output
    path = root / (key + '.json')
    try:
        job = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        job = {'course': course, 'relpath': relpath, 'status': 'not_requested'}
    if enqueue and job['status'] in {'not_requested', 'failed'}:
        job.update(status='queued', queued_at=time.time())
        atomic_json(path, job)
    return {'status': job['status']}, output


def encode_job(path):
    job = json.loads(path.read_text(encoding='utf-8'))
    source = resolve_source(job['course'], job['relpath'])
    if identity(source) != path.stem:
        job.update(status='failed', message='原视频已更新，请重新打开课程')
        atomic_json(path, job)
        return
    output = path.with_suffix('.mp4')
    temporary = path.with_suffix('.partial.mp4')
    log = path.with_suffix('.log')
    job.update(status='processing', started_at=time.time())
    atomic_json(path, job)
    command = [
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-threads', '8', '-filter_threads', '2',
        '-i', str(source), '-map', '0:v:0', '-map', '0:a:0?',
        '-vf', "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,fps=25",
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24', '-maxrate', '3500k',
        '-bufsize', '7000k', '-pix_fmt', 'yuv420p', '-g', '50', '-threads', '6',
        '-c:a', 'aac', '-b:a', '96k', '-ac', '2', '-movflags', '+faststart', str(temporary),
    ]
    try:
        with log.open('w', encoding='utf-8') as error_log:
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=error_log, timeout=86400)
        if identity(source) != path.stem:
            raise RuntimeError('Source changed during conversion')
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError('Empty video output')
        os.replace(temporary, output)
        job.update(status='ready', completed_at=time.time())
        print('Training stream ready:', path.stem, flush=True)
    except (subprocess.SubprocessError, OSError, RuntimeError):
        temporary.unlink(missing_ok=True)
        job.update(status='failed', completed_at=time.time())
        print('Training stream failed:', path.stem, flush=True)
    atomic_json(path, job)


def worker():
    import fcntl
    root = cache_root()
    root.mkdir(parents=True, exist_ok=True)
    # One encoder for all users; restarts resume only incomplete derived files.
    with (root / 'worker.lock').open('w') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.nice(10)
        while True:
            queued = []
            for path in root.glob('*.json'):
                try:
                    job = json.loads(path.read_text(encoding='utf-8'))
                    if job.get('status') in {'queued', 'processing'}:
                        queued.append((job.get('queued_at', 0), path))
                except (ValueError, OSError):
                    continue
            for _, path in sorted(queued):
                try:
                    encode_job(path)
                except Exception as error:
                    print('Training worker error:', type(error).__name__, flush=True)
                    try:
                        job = json.loads(path.read_text(encoding='utf-8'))
                        job['status'] = 'failed'
                        atomic_json(path, job)
                    except (ValueError, OSError):
                        pass
            time.sleep(3)


if __name__ == '__main__':
    worker()
