"""TikTok purchase recommendation rules adapted from the supplied TK engine."""

from __future__ import annotations

import math
from typing import Any


VALID_SALES_WINDOWS = (3, 7, 15)
DEFAULT_PARAMS = {
    "sales_window_days": 7,
    "target_a": 65,
    "target_b": 55,
    "target_c": 50,
    "target_d": 45,
    "trigger_a": 58,
    "trigger_b": 48,
    "trigger_c": 43,
    "trigger_d": 38,
    "min_order_gap": 70,
    "d_min_daily_sales": 3,
    "trend_enabled": True,
    "trend_rise_ratio": 1.30,
    "trend_fall_ratio": 0.75,
    "trend_max_multiplier": 1.50,
    "trend_min_multiplier": 0.60,
    "social_enabled": False,
    "social_sample_threshold": 5,
    "social_video_threshold": 3,
    "social_play_threshold": 50000,
    "social_buffer_days": 7,
}

NUMERIC_PARAMS = {key for key, value in DEFAULT_PARAMS.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
BOOL_PARAMS = {key for key, value in DEFAULT_PARAMS.items() if isinstance(value, bool)}
BLOCK_WORDS = ("不用下单", "清货", "停售", "下架", "停产")


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def normalize_params(params: dict[str, Any] | None = None) -> dict[str, Any]:
    result = DEFAULT_PARAMS.copy()
    for key, value in (params or {}).items():
        if key in NUMERIC_PARAMS:
            result[key] = safe_float(value, result[key])
        elif key in BOOL_PARAMS:
            result[key] = value if isinstance(value, bool) else str(value).lower() in {"1", "true", "y", "yes", "on"}
    window = int(result["sales_window_days"])
    result["sales_window_days"] = window if window in VALID_SALES_WINDOWS else 7
    for category in "ABCD":
        target_key = f"target_{category.lower()}"
        trigger_key = f"trigger_{category.lower()}"
        result[target_key] = max(0.0, result[target_key])
        result[trigger_key] = min(max(0.0, result[trigger_key]), result[target_key])
    for key in NUMERIC_PARAMS - {f"target_{c}" for c in "abcd"} - {f"trigger_{c}" for c in "abcd"}:
        result[key] = max(0.0, result[key])
    return result


def round_order_qty(raw_qty: float) -> int:
    if raw_qty <= 0:
        return 0
    if raw_qty <= 100:
        return 100
    if raw_qty <= 150:
        return 150
    if raw_qty <= 200:
        return 200
    step = 100 if raw_qty <= 6000 else 500
    return int(math.ceil(raw_qty / step) * step)


def get_sales_by_window(history: list[tuple[Any, float]], fallback: float, window_days: int) -> tuple[float, int]:
    selected = history[-window_days:]
    if not selected:
        return max(0.0, fallback), 0
    return max(0.0, sum(item[1] for item in selected) / len(selected)), len(selected)


def adjusted_sales(history: list[tuple[Any, float]], base_sales: float, params: dict[str, Any]) -> tuple[float, float, str]:
    if not params["trend_enabled"] or len(history) < 3 or base_sales <= 0:
        return base_sales, 1.0, ""
    recent = history[-3:]
    recent_avg = sum(item[1] for item in recent) / len(recent)
    ratio = recent_avg / base_sales if base_sales else 1.0
    if ratio >= params["trend_rise_ratio"]:
        multiplier = min(ratio, params["trend_max_multiplier"])
        return base_sales * multiplier, multiplier, f"近3天起量({ratio:.2f}倍)"
    if ratio <= params["trend_fall_ratio"]:
        multiplier = max(ratio, params["trend_min_multiplier"])
        return base_sales * multiplier, multiplier, f"近3天下滑({ratio:.2f}倍)"
    return base_sales, 1.0, ""


def _cell(row: dict[str, Any], name: str, default: Any = 0) -> Any:
    value = row.get(name, default)
    return default if value is None else value


def _social_signal(row: dict[str, Any], params: dict[str, Any]) -> tuple[bool, str]:
    samples = safe_float(_cell(row, "近期给达人发样品数"))
    videos = safe_float(_cell(row, "近期发布视频个数"))
    plays = safe_float(_cell(row, "近期发布视频播放量"))
    hits = []
    if samples >= params["social_sample_threshold"]:
        hits.append(f"寄样{samples:.0f}")
    if videos >= params["social_video_threshold"]:
        hits.append(f"视频{videos:.0f}")
    if plays >= params["social_play_threshold"]:
        hits.append(f"播放{plays:.0f}")
    return bool(hits), "/".join(hits)


def recommend_purchase(row: dict[str, Any], history: list[tuple[Any, float]], params: dict[str, Any]) -> tuple[int, float, str]:
    category = str(_cell(row, "分类", "D")).strip().upper()[:1] or "D"
    category = category if category in "ABCD" else "D"
    fallback_sales = safe_float(_cell(row, "日均销量"))
    base_sales, actual_days = get_sales_by_window(history, fallback_sales, params["sales_window_days"])
    daily_sales, _, trend_text = adjusted_sales(history, base_sales, params)
    total_stock = safe_float(_cell(row, "总库存"))
    if total_stock <= 0:
        total_stock = sum(safe_float(_cell(row, name)) for name in ("本地库存", "美东库存", "美西库存", "FBT-US库存", "FBT-UK库存"))
    purchase_transit = safe_float(_cell(row, "采购在途"))
    supply = total_stock + purchase_transit
    available_days = supply / daily_sales if daily_sales > 0 else (999.0 if supply > 0 else 0.0)
    target_days = params[f"target_{category.lower()}"]
    trigger_days = params[f"trigger_{category.lower()}"]
    social_hit, social_text = _social_signal(row, params)
    if params["social_enabled"] and social_hit and daily_sales > 0 and available_days <= trigger_days + 15:
        target_days += params["social_buffer_days"]

    raw_gap = max(0.0, target_days * daily_sales - supply)
    order_qty = 0
    order_reasons = []
    no_order_reasons = []
    remark = str(_cell(row, "备注", ""))

    if actual_days:
        order_reasons.append(f"近{params['sales_window_days']}天口径(实际{actual_days}天)")
    else:
        order_reasons.append("使用表内日均销量")
    if trend_text:
        order_reasons.append(trend_text)
    if social_hit:
        order_reasons.append(f"社媒信号:{social_text}")
    if any(word in remark for word in BLOCK_WORDS):
        no_order_reasons.append("备注命中停补/清货关键词")
    if bool(_cell(row, "清货灰色标记", False)):
        no_order_reasons.append("灰色标记，清货产品")
    if daily_sales <= 0:
        no_order_reasons.append("无有效销量")
    if category == "D" and daily_sales < params["d_min_daily_sales"]:
        no_order_reasons.append(f"D类日均销量<{params['d_min_daily_sales']:.1f}")
    if available_days > trigger_days:
        no_order_reasons.append(f"可售{available_days:.1f}天高于起补线{trigger_days:.1f}天")
    if raw_gap < params["min_order_gap"]:
        no_order_reasons.append(f"有效缺口{raw_gap:.0f}小于起补量{params['min_order_gap']:.0f}")

    if not no_order_reasons:
        order_qty = round_order_qty(raw_gap)
        order_reasons.append(f"补至{target_days:.1f}天")

    post_days = (supply + order_qty) / daily_sales if daily_sales > 0 else available_days
    reason = "；".join(no_order_reasons or order_reasons)
    formula = f"{target_days:.1f} × {daily_sales:.2f} − {total_stock:.0f} − {purchase_transit:.0f}，缺口 {raw_gap:.0f} 件"
    note = f"智能补货建议：{order_qty} 件\n{reason}\n计算过程：{formula}\n补货计算日均销量：{daily_sales:.8f}"
    return order_qty, round(post_days, 1), note
