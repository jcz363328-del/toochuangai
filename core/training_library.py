"""Discover teaching modules from immediate children of the training directory."""
from pathlib import Path

from secret_settings import relocate_storage_path


LEGACY_FOLDERS = {
    'enterprise-ai': '企业级AI运营体系的构建和落地',
    'strategy': '3.17-战略分解培训',
    'rococo': '洛可可培训',
    'chuanshi': '2026-7-9传世启动仪式',
}
LEGACY_ENDPOINTS = {
    'enterprise-ai': 'enterprise_ai_training_videos',
    'strategy': 'strategy_training_videos',
    'rococo': 'rococo_training_videos',
    'chuanshi': 'chuanshi_training',
}


def library_root(relocate=None):
    return Path((relocate or relocate_storage_path)('D:/tuchuangai/培训视频'))


def module_root(course, relocate=None):
    relocate = relocate or relocate_storage_path
    name = course[len('module:'):] if course.startswith('module:') else LEGACY_FOLDERS.get(course, course)
    if not isinstance(name, str) or not name or name.startswith(('.', '_')) or any(c in name for c in '/\\:'):
        raise FileNotFoundError('课程不存在')
    root = library_root(relocate).resolve()
    path = root / name
    if path.is_symlink() or path.resolve().parent != root:
        raise FileNotFoundError('课程不存在')
    if path.is_dir():
        return path
    # Existing links continue to work before the one-time directory migration.
    if course in LEGACY_FOLDERS:
        old = Path(relocate('D:/tuchuangai/' + name))
        if old.is_dir():
            return old
    raise FileNotFoundError('课程不存在')


def course_root(course, relocate=None):
    path = module_root(course, relocate)
    return path / '视频' if course == 'chuanshi' else path


def discover_modules():
    root = library_root()
    if not root.is_dir():
        return []
    legacy = {name: key for key, name in LEGACY_FOLDERS.items()}
    return [{'name': path.name, 'course': legacy.get(path.name, 'module:' + path.name)}
            for path in sorted(root.iterdir(), key=lambda item: item.name.casefold())
            if path.is_dir() and not path.is_symlink() and not path.name.startswith(('.', '_'))]


def cache_source_path(source, relocate=None):
    """Keep existing derivatives valid when the four original directories move."""
    root = library_root(relocate).resolve()
    try:
        relative = source.relative_to(root)
    except ValueError:
        return source
    if relative.parts and relative.parts[0] in LEGACY_FOLDERS.values():
        return Path((relocate or relocate_storage_path)('D:/tuchuangai/' + relative.as_posix())).resolve()
    return source
