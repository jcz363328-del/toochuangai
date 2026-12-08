from hashlib import sha256
from datetime import datetime, timezone
from collections import defaultdict
from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request

from core.database.bjc import sf_db
from department_permissions import require_permission
from core.replenishment_http import compress_replenishment_response
from .shipping_reference import reference_response
from Department.内容生产工厂.tiktok_purchase_recommendation import (
    adjusted_sales, get_sales_by_window, normalize_params, recommend_purchase, safe_float,
)


bp = Blueprint("walmart_replenishment", __name__)
bp.after_request(compress_replenishment_response)
PERMISSION = "walmart_replenishment"
INVENTORY_STORE = "601"
PURCHASE_PARAMETER_KEYS = (
    "sales_window_days", "target_d", "trigger_d", "target_u", "trigger_u", "min_order_gap", "d_min_daily_sales",
)


@bp.get("/ai/walmart-replenishment")
@require_permission(PERMISSION)
def page():
    return render_template("运营部/walmart_workspace.html", platform_name="沃尔玛", can_write=False,
                           snapshot={"available": False}, operator_stores=[], purchase_defaults=normalize_params(),
                           platform_workspace=request.args.get("embedded") != "1")


@bp.get("/api/ai/walmart-replenishment/shipping-p90")
@require_permission(PERMISSION)
def shipping_p90():
    return reference_response()


@bp.get("/ai/walmart-replenishment/inputs")
@require_permission(PERMISSION)
def inputs():
    return render_template("运营部/walmart_replenishment.html", purchase_defaults=normalize_params())


@bp.post("/api/ai/walmart-replenishment/preview")
@bp.get("/api/ai/walmart-replenishment/data", endpoint="data")
@require_permission(PERMISSION)
def preview():
    workspace = request.method == "GET"
    body = {} if workspace else request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(message="请提交有效的补货参数"), 400
    sales = body.get("sales", {})
    manual_history = body.get("history", {})
    if not isinstance(sales, dict) or not isinstance(manual_history, dict):
        return jsonify(message="日均销量格式无效"), 400
    # Share TikTok's defaults, trend adjustment, thresholds and purchase tiers.
    params = normalize_params({key: body[key] for key in PURCHASE_PARAMETER_KEYS if key in body})
    inventory = sf_db("""
        SELECT LTRIM(RTRIM(SKU)), SUM(CAST(ISNULL(WFSKeShou,0) AS FLOAT)),
               SUM(CAST(ISNULL(ZaiTu,0) AS FLOAT)), MAX(RiQi)
        FROM dbo.Walmart_WFS_KuCun
        WHERE NULLIF(LTRIM(RTRIM(SKU)), '') IS NOT NULL
          AND RiQi=(SELECT MAX(RiQi) FROM dbo.Walmart_WFS_KuCun)
        GROUP BY LTRIM(RTRIM(SKU)) ORDER BY LTRIM(RTRIM(SKU))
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
    categories = {str(sku).strip(): str(category or "D").strip().upper() for sku, category in sf_db("""
        SELECT f.SKU, MAX(f.FenLei) FROM v_FenLei f
        -- Inventory uses 601; Walmart classifications and orders use 602.
        WHERE f.Dian IN (601, 602)
        GROUP BY f.SKU
    """) or []}
    clearance = {str(sku).strip() for sku in sf_db("""
        SELECT DISTINCT q.SKU FROM QingHuo q
        WHERE EXISTS (SELECT 1 FROM dbo.Walmart_WFS_KuCun i
                      WHERE i.RiQi=(SELECT MAX(RiQi) FROM dbo.Walmart_WFS_KuCun)
                        AND LTRIM(RTRIM(i.SKU))=LTRIM(RTRIM(q.SKU)))
    """) or []}
    rows = []
    main_rows, trend_rows, comments, styles = [], [], {}, {}
    operator = "未分配"
    product_marks = defaultdict(set)
    if workspace:
        # The inventory feed belongs to store 601; 602 is only an order import ID.
        operators = sf_db(f"""
            SELECT DISTINCT LTRIM(RTRIM(YunYing)) FROM v_PinPaiDianPu
            WHERE BuMen=N'沃尔玛' AND Dian={int(INVENTORY_STORE)}
              AND NULLIF(LTRIM(RTRIM(YunYing)), '') IS NOT NULL
        """) or []
        operator = "、".join(sorted({str(name).strip() for name in operators})) or "未分配"
        for kind, sku in sf_db("""
            /* walmart_replenishment:product_marks */
            SELECT marks.Kind, LTRIM(RTRIM(marks.SKU)) FROM (
                SELECT 'mark-ocean' Kind, SKU FROM HaiYunSKU WHERE ZhengChang='Y'
                UNION ALL
                SELECT 'mark-expedite', SKU FROM CuiHuo_SKU
                WHERE ShenPi='Y' AND ShenPiShiJian>=DATEADD(day,-20,CAST(GETDATE() AS date))
                UNION ALL
                SELECT 'mark-new-local', ZhuSKU FROM v_到本地仓日期
                WHERE MinRiQi>=DATEADD(day,-90,CAST(GETDATE() AS date))
            ) marks
            WHERE EXISTS (SELECT 1 FROM dbo.Walmart_WFS_KuCun i
                          WHERE i.RiQi=(SELECT MAX(RiQi) FROM dbo.Walmart_WFS_KuCun)
                            AND LTRIM(RTRIM(i.SKU))=LTRIM(RTRIM(marks.SKU)))
        """) or []:
            product_marks[str(sku).strip()].add(kind)
    end = date.today() - timedelta(days=1)
    dates = [start + timedelta(days=index) for index in range(15)]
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
        category = categories.get(sku) or "未分类"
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
        if workspace:
            local_days = round(stock / effective_daily, 1) if effective_daily else None
            coverage = round((stock + transit) / effective_daily, 1) if effective_daily else None
            index = str(len(main_rows))
            main_rows.append([operator, INVENTORY_STORE, category, sku, stock, transit, effective_daily,
                              local_days, coverage, quantity, days])
            comments[index] = {"9": note}
            marks = set(product_marks[sku])
            if sku in clearance:
                marks.add("mark-clearance")
            if marks:
                styles[index] = {"3": sorted(marks)}
            if history:
                by_day = dict(history)
                trend_rows.append([sku, *(by_day.get(day, 0) for day in dates)])
    if workspace:
        response = jsonify(success=True, stores=[INVENTORY_STORE], generation={
            "sales_end": end.isoformat(), "sales_source": "沃尔玛订单",
            "inventory_source": "沃尔玛WFS库存",
            "purchase_parameters": {key: params[key] for key in PURCHASE_PARAMETER_KEYS},
        }, snapshot={"available": bool(inventory), "modified_at": str(inventory[0][3]) if inventory else ""},
            sheets={
                "日常补货": {"columns": ["运营", "店铺", "分类", "SKU", "总库存", "待到货", "日均销量",
                                        "不含待到货量的可售天数", "含待到货量的可售天数", "订货量", "订货后可售天数"],
                             "rows": main_rows, "comments": comments, "styles": styles,
                             "header_comments": {"4": "WFS可售库存，按SKU汇总，不含在途库存。",
                                                 "5": "WFS在途库存，单独计入含待到货量的可售天数。"}},
                "近15天销量": {"columns": ["SKU", *(day.isoformat() for day in dates)], "rows": trend_rows},
            })
        china_day = (datetime.now(timezone.utc) + timedelta(hours=8)).date().isoformat()
        response.set_etag(sha256(china_day.encode() + response.get_data()).hexdigest())
        response.headers["Cache-Control"] = "private, no-cache"
        response.vary.add("Cookie")
        return response.make_conditional(request)
    return jsonify(rows=rows, date=inventory[0][3].isoformat()[:10] if inventory else None,
                   purchase_parameters={key: params[key] for key in PURCHASE_PARAMETER_KEYS})
