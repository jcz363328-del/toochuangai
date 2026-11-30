"""Per-user dashboard favorites on the persistent application volume."""

import hashlib
import json
import re
import tempfile
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from secret_settings import relocate_storage_path


BUCKETS = {'dashboard_favorites', 'dashboard_favorite_items', 'dashboard_hidden_default_favorites'}
LOCK = Lock()


def _key(item):
    return f'{item["menu"]}::{item["href"]}' if isinstance(item, dict) else item


def _clean(bucket, values):
    if not isinstance(values, list) or len(values) > 500:
        raise ValueError('收藏列表格式无效')
    items = {}
    for item in values:
        if bucket == 'dashboard_favorite_items':
            if not isinstance(item, dict):
                raise ValueError('收藏项格式无效')
            item = {key: str(item.get(key) or '').strip()[:2048]
                    for key in ('menu', 'href', 'search', 'permission', 'iconClass')}
            href = item['href']
            url = urlsplit(href)
            if not item['menu'] or not href.startswith('/') or href.startswith('//') or url.netloc or '\\' in href:
                continue
            if not re.fullmatch(r'[A-Za-z0-9 _-]{1,100}', item['iconClass']):
                item['iconClass'] = 'fa-solid fa-star'
            item['id'] = _key(item)
        elif not isinstance(item, str) or not item.strip() or len(item) > 200:
            continue
        items[_key(item)] = item
    return list(items.values())


def read_or_update(owner, change=None):
    root = Path(relocate_storage_path(r'D:\tuchuangai\dashboard-favorites'))
    path = root / (hashlib.sha256(owner.encode('utf-8')).hexdigest() + '.json')
    with LOCK:
        try:
            state = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            state = {}
        if change is None:
            return state
        bucket = change.get('bucket')
        if bucket not in BUCKETS:
            raise ValueError('收藏类别无效')
        if 'bootstrap' in change:
            if bucket in state:
                return state
            values = _clean(bucket, change['bootstrap'])
        else:
            removed = change.get('remove', [])
            if not isinstance(removed, list) or len(removed) > 500 or not all(isinstance(key, str) for key in removed):
                raise ValueError('取消收藏列表格式无效')
            removed = set(removed)
            items = {_key(item): item for item in state.get(bucket, []) if _key(item) not in removed}
            items.update((_key(item), item) for item in _clean(bucket, change.get('add', [])))
            values = _clean(bucket, list(items.values()))
        state[bucket] = values
        root.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=root, delete=False) as output:
                temp = Path(output.name)
                json.dump(state, output, ensure_ascii=False)
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return state
