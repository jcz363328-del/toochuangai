"""Image choices captured per job, independently of subsequent UI changes."""
from contextvars import ContextVar
from functools import wraps
import inspect
from math import gcd, isqrt

SEEDREAM_MODEL = "doubao-seedream-5-5-261028"
SEEDREAM_MODEL_ALIASES = (SEEDREAM_MODEL, "seedream-5-5", "doubao-seedream-5-0-pro-260628",
                        "Dola-Seedream-5.0-pro", "bytedance-seed/seedream-4.5", "seedream-5-pro")


SEEDREAM_MIN_PIXELS = 921600
SEEDREAM_MAX_PIXELS = 8294400
SEEDREAM_MAX_LAYER_IMAGES = 100
SEEDREAM_DEFAULT_LAYER_IMAGES = 30


def seedream_size_for_canvas(width, height):
    if min(width, height) <= 0 or max(width, height) > 16 * min(width, height):
        raise ValueError(f"底稿 {width}×{height} 的比例超出 Seedream 的 1:16 至 16:1 范围。")
    scale = gcd(width, height)
    w, h = width // scale, height // scale
    unit = w * h
    smallest = isqrt((SEEDREAM_MIN_PIXELS - 1) // unit) + 1
    largest = isqrt(SEEDREAM_MAX_PIXELS // unit)
    if smallest > largest:
        raise ValueError(f"底稿 {width}×{height} 在 Seedream 像素范围内没有精确等比的整数尺寸。")
    scale = min(max(scale, smallest), largest)
    return f"{w * scale}x{h * scale}"


def is_seedream_model(model):
    return str(model or "").strip() in SEEDREAM_MODEL_ALIASES

IMAGE_MODELS = {
    "gemini-nano-banana-3": "Nano Banana 3",
    "gpt-image-2.6-sunburst": "GPT Image 2.6 Sunburst",
    SEEDREAM_MODEL: "Seedream 5.5（字节官方）",
}
DEFAULT_IMAGE_MODEL = "gemini-nano-banana-3"
DEFAULT_RESOLUTION = "2K"
_current_settings = ContextVar("xiaoha_image_settings", default=None)


def resolution_options(model):
    return ("1K", "1.5K", "2K") if is_seedream_model(model) else ("1K", "2K", "4K")


def default_resolution(feature_key, model):
    if feature_key == "hd_batch" and "4K" in resolution_options(model):
        return "4K"
    return DEFAULT_RESOLUTION


def with_job_image_settings(function):
    @wraps(function)
    def wrapped(context, *args, **kwargs):
        choices = dict(context.get("generation_settings") or {})
        if choices or context.get("output_mode") == "image":
            model = choices.get("model") or context.get("model") or DEFAULT_IMAGE_MODEL
            feature_key = (context.get("feature") or {}).get("key")
            choices["model"] = model
            choices["resolution"] = (
                choices.get("resolution") or context.get("resolution") or default_resolution(feature_key, model)
            )
        token = _current_settings.set(choices or None)
        try:
            return function(context, *args, **kwargs)
        finally:
            _current_settings.reset(token)
    return wrapped


def apply_image_settings(function):
    signature = inspect.signature(function)
    @wraps(function)
    def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        choices = _current_settings.get()
        if choices:
            bound.arguments["model"] = choices["model"]
            bound.arguments["resolution"] = choices["resolution"]
        elif not bound.arguments.get("resolution"):
            bound.arguments["resolution"] = DEFAULT_RESOLUTION
        if choices and "prompt" in bound.arguments:
            prompt = str(bound.arguments["prompt"])
            for old in ("原生 4K", "原生4K", "4K 高清", "4K高清"):
                prompt = prompt.replace(old, old.replace("4K", choices["resolution"]))
            bound.arguments["prompt"] = prompt
        return function(*bound.args, **bound.kwargs)
    return wrapped


def current_resolution(*, feature_key="", model=DEFAULT_IMAGE_MODEL):
    return (_current_settings.get() or {}).get("resolution") or default_resolution(feature_key, model)


def media_image_parameters(model, resolution="2K", aspect_ratio="1:1"):
    if is_seedream_model(model):
        raise ValueError("Seedream 5.5 必须使用字节官方接口。")
    if resolution not in resolution_options(model):
        raise ValueError("该模型不支持所选分辨率。")
    if model.startswith("gpt-image-"):
        # Published GPT presets use a different pixel budget from Gemini.
        size = {"1K": "1024x1024", "2K": "2048x2048", "4K": "2880x2880"}[resolution]
        if resolution == "4K" and aspect_ratio == "16:9":
            size = "3840x2160"
        return {"size": size, "quality": "high"}
    if model.startswith("grok-"):
        return {"n": 1}
    return {"aspect_ratio": aspect_ratio, "image_size": resolution}
