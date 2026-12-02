from collections import defaultdict
from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request

from core.database.bjc import sf_db
from department_permissions import require_permission
from Department.内容生产工厂.tiktok_purchase_recommendation import (
    adjusted_sales, get_sales_by_window, normalize_params, recommend_purchase, safe_float,
)


bp = Blueprint("walmart_replenishment", __name__)
PERMISSION = "walmart_replenishment"


@bp.get("/ai/walmart-replenishment")
@require_permission(PERMISSION)
def page():
    return render_template("运营部/walmart_replenishment.html")


@bp.post("/api/ai/walmart-replenishment/preview")
@require_permission(PERMISSION)
def preview():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(message="请提交有效的补货参数"), 400
    sales = body.get("sales", {})
    manual_history = body.get("history", {})
    if not isinstance(sales, dict) or not isinstance(manual_history, dict):
        return jsonify(message="日均销量格式无效"), 400
    params = normalize_params({key: body[key] for key in ("sales_window_days", "target_d", "trigger_d", "min_order_gap", "d_min_daily_sales") if key in body})
    inventory = sf_db("""
        SELECT SKU, SUM(CAST(ISNULL(ShuLiang,0) AS FLOAT)),
               SUM(CAST(ISNULL(ZaiTu,0) AS FLOAT)), MAX(RiQi)
        FROM v_KuCun1
        WHERE BuMen=N'沃尔玛' AND NULLIF(LTRIM(RTRIM(SKU)), '') IS NOT NULL
          AND RiQi=(SELECT MAX(RiQi) FROM v_KuCun1 WHERE BuMen=N'沃尔玛')
        GROUP BY SKU ORDER BY SKU
    """) or []
    sales_history = defaultdict(list)
    start = date.today() - timedelta(days=15)
    for sku, day, quantity in sf_db(f"""
        SELECT LTRIM(RTRIM(s.SKU)), CAST(s.DingGouRiQi AS date), SUM(ISNULL(s.XiaoLiang, 0))
        FROM TK_DingDan s
        -- Walmart inventory is registered under 601; recent orders are imported under 602.
        WHERE s.Dian IN (601, 602)
          AND s.DingGouRiQi >= '{start.isoformat()}' AND s.DingGouRiQi < CAST(GETDATE() AS date)
        GROUP BY LTRIM(RTRIM(s.SKU)), CAST(s.DingGouRiQi AS date)
        ORDER BY CAST(s.DingGouRiQi AS date)
    """) or []:
        sales_history[str(sku).strip()].append((day, safe_float(quantity)))
    categories = {str(sku).strip(): category for sku, category in sf_db("""
        SELECT f.SKU, MAX(f.FenLei) FROM v_FenLei f
        WHERE EXISTS (SELECT 1 FROM v_PinPaiDianPu p WHERE p.Dian=f.Dian AND p.BuMen=N'沃尔玛')
        GROUP BY f.SKU
    """) or []}
    clearance = {str(sku).strip() for sku in sf_db("""
        SELECT DISTINCT q.SKU FROM QingHuo q
        WHERE EXISTS (SELECT 1 FROM v_KuCun1 i WHERE i.BuMen=N'沃尔玛' AND i.SKU=q.SKU)
    """) or []}
    rows = []
    for sku, stock, transit, day in inventory:
        sku = str(sku).strip()
        daily = max(0, safe_float(sales[sku])) if sku in sales else None
        history = sales_history[sku]
        supplied = manual_history.get(sku)
        if supplied is not None:
            if not isinstance(supplied, list) or not 1 <= len(supplied) <= 15 or any(safe_float(q, -1) < 0 for q in supplied):
                return jsonify(message=f"{sku} 的逐日销量须为 1 至 15 个非负数字"), 400
            history = list(enumerate(map(safe_float, supplied)))
        quantity = days = None
        effective_daily = None
        note = "待提供沃尔玛逐日销量或日均销量"
        category = categories.get(sku) or "D"
        if history or daily is not None:
            base_daily, _ = get_sales_by_window(history, daily or 0, params["sales_window_days"])
            effective_daily = round(adjusted_sales(history, base_daily, params)[0], 2)
            quantity, days, note = recommend_purchase(
                {"分类": category, "日均销量": daily, "总库存": stock, "采购在途": transit,
                 "清货灰色标记": sku in clearance}, history, params
            )
        rows.append(dict(sku=sku, stock=stock, transit=transit, daily=daily,
                         effective_daily=effective_daily, category=category, history_days=len(history),
                         quantity=quantity, days=days, note=note))
    return jsonify(rows=rows, date=inventory[0][3].isoformat()[:10] if inventory else None)
