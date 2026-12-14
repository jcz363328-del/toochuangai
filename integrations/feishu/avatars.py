"""Profile photos returned by Feishu sign-in and contact lookups."""


def feishu_avatar_url(value):
    """Prefer a small HTTPS photo for circular avatars in the UI."""
    sizes = ('avatar_72', 'avatar_240', 'avatar_640', 'avatar_origin')
    urls = (value.get(size) for size in sizes) if isinstance(value, dict) else (value,)
    return next((url for url in urls if isinstance(url, str) and url.startswith('https://')), '')
