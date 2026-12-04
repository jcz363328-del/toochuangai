"""Developer-owned product sales with department-scoped developer selection."""

from __future__ import annotations

from datetime import date, timedelta
from functools import wraps
from typing import Any

import pytds
from flask import Blueprint, g, has_request_context, jsonify, render_template, request, session

from department_permissions import permission_manager, require_permission
from secret_settings import sql_server_config


developer_product_sales_bp = Blueprint("developer_product_sales", __name__)
PERMISSION_KEY = "ai_dept"
CUMULATIVE_START = date(2024, 6, 1)
PROGRESS_TARGET = 500_000
MAX_RANGE_DAYS = 366


def _parse_range(start_text: str, end_text: str) -> tuple[date, date]:
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except (TypeError, ValueError):
        raise ValueError("日期格式无效，请使用 YYYY-MM-DD")
    if start > end:
        raise ValueError("开始日期不能晚于结束日期")
    if end > date.today():
        raise ValueError("结束日期不能晚于今天")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ValueError("单次查询最多支持 366 天")
    return start, end


def _developer_name() -> str:
    request_state = getattr(g, "permission_debug_state", None) if has_request_context() else None
    switched_name = (
        str(request_state.get("user_name") or "").strip()
        if isinstance(request_state, dict)
        else ""
    )
    return str(
        switched_name
        or session.get("permission_debug_user_name")
        or session.get("feishu_user_name")
        or ""
    ).strip()


def _parse_store(value: str) -> int:
    try:
        store = int(str(value or "").strip())
    except (TypeError, ValueError):
        raise ValueError("店铺号必须为正整数")
    if store <= 0 or store > 999999:
        raise ValueError("店铺号必须为正整数")
    return store


def _can_select_developer() -> bool:
    if not session.get("feishu_user_id"):
        return False
    cached = getattr(g, "developer_sales_can_select", None)
    if cached is not None:
        return cached
    allowed = _developer_name() == "杨悦"
    if not allowed:
        try:
            switched = getattr(g, "permission_debug_state", None)
            if isinstance(switched, dict):
                names = switched.get("departments") or []
            else:
                rows = permission_manager.get_user_departments(session["feishu_user_id"]) or []
                names = [
                    str(row.get("name") or "").strip()
                    for row in rows
                    if isinstance(row, dict) and row.get("status") != "invalid"
                ]
                names, _ = permission_manager._resolve_effective_departments(names, PERMISSION_KEY)
            allowed = bool({"AI部", "流程与AI部"}.intersection(names))
        except Exception:
            allowed = False
    g.developer_sales_can_select = allowed
    return allowed


def _require_sales_permission(view):
    legacy_view = require_permission(PERMISSION_KEY)(view)

    @wraps(view)
    def wrapped(*args, **kwargs):
        if _can_select_developer():
            return view(*args, **kwargs)
        return legacy_view(*args, **kwargs)

    return wrapped


def _selected_developer() -> str:
    current = _developer_name()
    selected = request.args.get("developer", "").strip() or current
    if selected != current and not _can_select_developer():
        raise PermissionError("当前用户只能查询本人开发的产品")
    if not selected or len(selected) > 100:
        raise ValueError("请选择有效的开发人")
    return selected


def _load_developers() -> list[str]:
    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        cursor.execute("""
SELECT DISTINCT LTRIM(RTRIM(KaiFaRen))
FROM dbo.ZiDian
WHERE NULLIF(LTRIM(RTRIM(KaiFaRen)), N'') IS NOT NULL
ORDER BY 1
""")
        return [str(row[0]).strip() for row in cursor.fetchall() or []]


def _load_developer_stores(developer: str) -> list[dict[str, Any]]:
    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        cursor.execute("""
SELECT dp.Dian, MAX(LTRIM(RTRIM(dp.DianMing)))
FROM dbo.PinPaiDianPu AS dp
WHERE dp.Dian > 0 AND EXISTS (
    SELECT 1 FROM dbo.ZiDian AS zd
    WHERE zd.Dian = dp.Dian AND LTRIM(RTRIM(zd.KaiFaRen)) = %(developer)s
)
GROUP BY dp.Dian
ORDER BY dp.Dian
""", {"developer": developer})
        return [
            {"store": int(row[0]), "name": str(row[1] or "").strip()}
            for row in cursor.fetchall() or []
        ]


def _query_sales(developer: str, store: int, start: date, end: date) -> dict[str, Any]:
    next_day = end + timedelta(days=1)
    params = {
        "developer": developer,
        "store": store,
        "start": start,
        "next_day": next_day,
        "cumulative_start": CUMULATIVE_START,
    }
    filter_sql = """
FROM dbo.v_MaoLiLv AS ml
WHERE ml.RiQi >= %(start)s AND ml.RiQi < %(next_day)s
  AND ml.Dian = %(store)s
  AND EXISTS (
      SELECT 1 FROM dbo.ZiDian AS zd
      WHERE zd.SKU = ml.SKU AND LTRIM(RTRIM(zd.KaiFaRen)) = %(developer)s
  )
"""
    summary_sql = """
SELECT
    ISNULL(SUM(CONVERT(decimal(28, 4), ml.XiaoShouE)), 0),
    ISNULL(SUM(CONVERT(decimal(28, 4), ml.MaoLiRun)), 0),
    CASE WHEN ISNULL(SUM(CONVERT(decimal(28, 4), ml.MaoLiLvFenMu)), 0) = 0 THEN NULL
         ELSE SUM(CONVERT(decimal(28, 4), ml.MaoLiRun)) /
              SUM(CONVERT(decimal(28, 4), ml.MaoLiLvFenMu)) END
""" + filter_sql
    daily_sql = """
SELECT
    CONVERT(date, ml.RiQi),
    ISNULL(SUM(CONVERT(decimal(28, 4), ml.XiaoShouE)), 0),
    ISNULL(SUM(CONVERT(decimal(28, 4), ml.MaoLiRun)), 0),
    CASE WHEN ISNULL(SUM(CONVERT(decimal(28, 4), ml.MaoLiLvFenMu)), 0) = 0 THEN NULL
         ELSE SUM(CONVERT(decimal(28, 4), ml.MaoLiRun)) /
              SUM(CONVERT(decimal(28, 4), ml.MaoLiLvFenMu)) END
""" + filter_sql + " GROUP BY CONVERT(date, ml.RiQi) ORDER BY CONVERT(date, ml.RiQi)"
    cumulative_sql = """
SELECT ISNULL(SUM(CONVERT(decimal(28, 4), lr.XiaoShouE)), 0)
FROM dbo.LiRun AS lr
WHERE lr.RiQi >= %(cumulative_start)s
  AND lr.Dian = %(store)s
  AND EXISTS (
      SELECT 1 FROM dbo.ZiDian AS zd
      WHERE zd.SKU = lr.SKU AND LTRIM(RTRIM(zd.KaiFaRen)) = %(developer)s
  )
"""

    with pytds.connect(**sql_server_config()) as connection:
        cursor = connection.cursor()
        cursor.execute(summary_sql, params)
        summary = cursor.fetchone() or (0, 0, None)
        cursor.execute(daily_sql, params)
        daily_rows = cursor.fetchall() or []
        cursor.execute(cumulative_sql, params)
        cumulative_row = cursor.fetchone() or (0,)

    cumulative_sales = float(cumulative_row[0] or 0)
    return {
        "developer": developer,
        "store": store,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "sales": round(float(summary[0] or 0), 2),
        "profit": round(float(summary[1] or 0), 2),
        "margin": None if summary[2] is None else float(summary[2]),
        "cumulative_start": CUMULATIVE_START.isoformat(),
        "cumulative_sales": round(cumulative_sales, 2),
        "progress_target": PROGRESS_TARGET,
        "progress": cumulative_sales / PROGRESS_TARGET,
        "daily": [
            {
                "date": (row[0] if isinstance(row[0], date) else date.fromisoformat(str(row[0])[:10])).isoformat(),
                "sales": round(float(row[1] or 0), 2),
                "profit": round(float(row[2] or 0), 2),
                "margin": None if row[3] is None else float(row[3]),
            }
            for row in daily_rows
        ],
    }


@developer_product_sales_bp.get("/ai/developer-product-sales")
@_require_sales_permission
def page():
    today = date.today()
    return render_template(
        "流程与AI部/developer_product_sales.html",
        developer=_developer_name(),
        can_select_developer=_can_select_developer(),
        default_start=(today - timedelta(days=29)).isoformat(),
        default_end=today.isoformat(),
    )


@developer_product_sales_bp.get("/api/ai/developer-product-sales/options")
@_require_sales_permission
def options():
    if not _can_select_developer():
        return jsonify({"success": False, "message": "当前用户无权选择开发人"}), 403
    try:
        developers = _load_developers()
        selected = request.args.get("developer", "").strip()
        if selected and selected not in developers:
            raise ValueError("请选择有效的开发人")
        if not selected and _developer_name() in developers:
            selected = _developer_name()
        stores = _load_developer_stores(selected) if selected else []
        return jsonify({"success": True, "developers": developers, "developer": selected, "stores": stores})
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception:
        return jsonify({"success": False, "message": "开发人及店铺加载失败，请稍后重试"}), 503


@developer_product_sales_bp.get("/api/ai/developer-product-sales")
@_require_sales_permission
def query():
    developer = _developer_name()
    if not developer:
        return jsonify({"success": False, "message": "未获取到当前飞书用户名，请重新登录"}), 401
    try:
        developer = _selected_developer()
        start, end = _parse_range(request.args.get("start", ""), request.args.get("end", ""))
        store_text = request.args.get("store", "").strip()
        if _can_select_developer():
            stores = _load_developer_stores(developer)
            if not stores:
                raise ValueError("该开发人在 PinPaiDianPu 中没有匹配店铺")
            if not store_text and len(stores) == 1:
                store_text = str(stores[0]["store"])
            store = _parse_store(store_text)
            if store not in {item["store"] for item in stores}:
                raise ValueError("所选店铺不属于当前开发人，请重新选择")
        else:
            store = _parse_store(store_text)
        return jsonify({"success": True, "data": _query_sales(developer, store, start, end)})
    except PermissionError as exc:
        return jsonify({"success": False, "message": str(exc)}), 403
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception:
        return jsonify({"success": False, "message": "产品销售数据查询失败，请稍后重试"}), 503
