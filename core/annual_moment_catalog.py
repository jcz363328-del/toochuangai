"""Persistent annual-media indexes with background refreshes for fast page opens."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
from threading import Lock, Thread
import time


REFRESH_SECONDS = 60
_LOCK = Lock()
_ENTRIES = {}
_LOGGER = logging.getLogger(__name__)


def _scan(folder, extensions):
    records = []
    pending = [folder]
    exists = os.path.isdir(folder)
    while exists and pending:
        current = pending.pop()
        with os.scandir(current) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name)
        directories = []
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                directories.append(entry.path)
                continue
            if os.path.splitext(entry.name)[1].lower() not in extensions:
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                stat = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            relative = os.path.relpath(entry.path, folder).replace('\\', '/')
            records.append({
                'name': entry.name, 'relpath': relative,
                'folder_name': os.path.dirname(relative) or '根目录',
                'size': stat.st_size, 'version': f'{stat.st_mtime_ns}-{stat.st_size}',
            })
        pending.extend(reversed(directories))
    return {'files': records, 'exists': exists, 'scanned_at': time.time()}


def _identity(folder, extensions, cache_folder):
    folder = os.path.abspath(folder)
    extensions = tuple(sorted(extensions))
    key = hashlib.sha256(json.dumps([folder, extensions]).encode()).hexdigest()
    return folder, extensions, Path(cache_folder) / (key + '.json')


def _persist(path, snapshot):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(snapshot, handle, ensure_ascii=False)
        os.replace(temporary, path)
    except OSError:
        _LOGGER.warning('Cannot persist annual media index', exc_info=True)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def refresh_catalog(folder, extensions, cache_folder):
    """Rebuild explicitly for deployment warmup; normal requests use get_catalog."""
    folder, extensions, path = _identity(folder, extensions, cache_folder)
    snapshot = _scan(folder, extensions)
    snapshot['root'] = folder
    _persist(path, snapshot)
    with _LOCK:
        _ENTRIES[str(path)] = {'data': snapshot, 'checked': time.monotonic(), 'refreshing': False}
    return snapshot


def _refresh(folder, extensions, cache_folder, key):
    try:
        refresh_catalog(folder, extensions, cache_folder)
    except Exception:
        _LOGGER.exception('Annual media refresh failed; keeping the previous index')
        with _LOCK:
            _ENTRIES[key]['refreshing'] = False
            _ENTRIES[key]['checked'] = time.monotonic()


def get_catalog(folder, extensions, cache_folder):
    folder, extensions, path = _identity(folder, extensions, cache_folder)
    key = str(path)
    with _LOCK:
        entry = _ENTRIES.get(key)
        if entry is None:
            try:
                snapshot = json.loads(path.read_text(encoding='utf-8'))
                if snapshot['root'] != folder or not isinstance(snapshot['files'], list):
                    raise ValueError('Invalid index')
                age = max(0, time.time() - snapshot['scanned_at'])
            except (OSError, ValueError, KeyError, TypeError):
                snapshot = _scan(folder, extensions)
                snapshot['root'] = folder
                _persist(path, snapshot)
                age = 0
            entry = {'data': snapshot, 'checked': time.monotonic() - age, 'refreshing': False}
            _ENTRIES[key] = entry
        snapshot = entry['data']
        refresh = time.monotonic() - entry['checked'] >= REFRESH_SECONDS and not entry['refreshing']
        if refresh:
            entry['refreshing'] = True
    if refresh:
        Thread(target=_refresh, args=(folder, extensions, cache_folder, key), daemon=True,
               name='annual-media-index').start()
    return snapshot
