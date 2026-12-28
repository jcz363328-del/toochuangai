"""Read-only daily slow-moving stock, independent of the replenishment workbook."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from flask import current_app, jsonify, request

from shared_modules.replenishment_sites import PAID_SALES


TABLES = {"amazon": "dbo.ZhiXiao", "tiktok": "dbo.ZhiXiao_TK"}
WINDOW = 14


def _stock_sql(platform, stores):
    table = TABLES[platform]
    # Retain NULL for a missing SKU/day. Real zeroes matter for new and cleared stock.
    series = ",\n       ".join(
        f"SUM(CASE WHEN RiQi=DATEADD(day,-{i},@day) THEN CAST(ZhiXiaoE AS decimal(19,4)) END) AS d{i}"
        for i in reversed(range(WINDOW))
    )
    return f"""/* replenishment:slow_moving:{platform} */
SET NOCOUNT ON;
DECLARE @day date = (SELECT MAX(RiQi) FROM {table});
WITH Stock AS (
 SELECT Dian,SKU,
       SUM(CASE WHEN RiQi=@day THEN CAST(KuCunE AS decimal(19,4)) END) AS Inventory,
       {series}
 FROM {table}
 WHERE RiQi BETWEEN DATEADD(day,-{WINDOW - 1},@day) AND @day AND Dian IN ({stores})
 GROUP BY Dian,SKU
), Shops AS (
 SELECT Dian,MAX(YunYing) AS OwnerName,MAX(DianMing) AS StoreName
 FROM dbo.v_PinPaiDianPu GROUP BY Dian
), Category AS (
 SELECT Dian,SKU,MAX(FenLei) AS Grade FROM dbo.v_FenLei GROUP BY Dian,SKU
)
SELECT @day,p.OwnerName,p.StoreName,c.Grade,z.PinMing,s.*
FROM Stock s
LEFT JOIN Shops p ON p.Dian=s.Dian
LEFT JOIN Category c ON c.Dian=s.Dian AND c.SKU=s.SKU
LEFT JOIN (SELECT SKU,MAX(PinMing) AS PinMing FROM dbo.ZiDian GROUP BY SKU) z ON z.SKU=s.SKU"""


def _sales_sql(platform, stores, day):
    if platform == "amazon":
        source, when, quantity = PAID_SALES, "RiQi", "HeSuanXiaoLiang"
        join = "JOIN"
    else:
        source, when, quantity = "dbo.TK_DingDan", "DingGouShiJian", "XiaoLiang"
        # Avoid scanning the TK order range separately for every slow SKU.
        join = "INNER HASH JOIN"
    return f"""/* replenishment:slow_moving_sales:{platform} */
SELECT slow.Dian,slow.SKU,
       SUM(CASE WHEN {when}>='{day - timedelta(days=6):%Y%m%d}' THEN {quantity} ELSE 0 END),
       SUM({quantity})
FROM {source} sales
{join} (
    SELECT DISTINCT Dian,SKU FROM {TABLES[platform]}
    WHERE RiQi='{day:%Y%m%d}' AND Dian IN ({stores})
) slow ON slow.Dian=sales.Dian AND slow.SKU=sales.SKU
WHERE sales.Dian IN ({stores}) AND {when}>='{day - timedelta(days=29):%Y%m%d}'
  AND {when}<'{day + timedelta(days=1):%Y%m%d}'
GROUP BY slow.Dian,slow.SKU"""


def _item_ratio_sql(platform, stores, day):
    suffix = "_TK" if platform == "tiktok" else ""
    cost_store = "Dian" if suffix else "[店]"
    # Amazon's warehouse function also returns components. Attribute them once
    # to their parent, retaining the exact SKU if no parent has been assigned.
    parent = "ZhuSKU" if suffix else "COALESCE(NULLIF(ZhuSKU,N''),SKU)"
    period = f"'{day - timedelta(days=29):%Y%m%d}','{day:%Y%m%d}'"
    return f"""/* replenishment:stock_sales_ratio:{platform} */
WITH Amounts AS (
 SELECT Dian,SKU,1 AS InStock,NULL AS StockAmount,NULL AS CostAmount
 FROM {TABLES[platform]}
 WHERE RiQi='{day:%Y%m%d}' AND Dian IN ({stores})
 UNION ALL
 SELECT Dian,{parent},0,[平均库存额],NULL
 FROM dbo.get_ave_KuCun{suffix}({period})
 WHERE Dian IN ({stores})
 UNION ALL
 SELECT {cost_store},SKU,0,NULL,[进价额]
 FROM dbo.get_XiaoShouChengBen{suffix}({period})
 WHERE {cost_store} IN ({stores})
)
SELECT Dian,SKU,SUM(StockAmount),SUM(CostAmount)
FROM Amounts GROUP BY Dian,SKU HAVING MAX(InStock)=1"""


def _attach_shop_ratios(shops, day, query_executor):
    # Only use shops in this platform's authorized stock report. The daily
    # store table combines platforms and records both amounts in 万元.
    stores = ",".join(sorted(shop["store"] for shop in shops))
    start = day - timedelta(days=WINDOW - 1)
    sql = f"""/* replenishment:daily_stock_sales_ratio */
SELECT Dian,RiQi,PingJunKuCunE,XiaoShouChengBen,CunXiaoBi_30Tian
FROM dbo.[每天的存销比]
WHERE Dian IN ({stores}) AND RiQi BETWEEN '{start:%Y%m%d}' AND '{day:%Y%m%d}'"""
    by_store = {shop["store"]: shop for shop in shops}
    for store, when, average, cost, ratio in query_executor(sql) or []:
        shop = by_store.get(str(store).strip())
        index = (date.fromisoformat(str(when)) - start).days
        if not shop or not 0 <= index < WINDOW:
            continue
        entry = {
            "average": _money(average * 10000) if average is not None else None,
            "cost": _money(cost * 10000) if cost is not None else None,
            "ratio": _money(ratio) if cost and cost > 0 else None,
        }
        shop.setdefault("ratio_history", [None] * WINDOW)[index] = entry
        if index == WINDOW - 1:
            shop.update(entry)


def _money(value):
    return None if value is None else float(round(value, 2))


def _text(value):
    return str(value or "").strip()


def _allowed_stores(read_stores):
    # Store ids come exclusively from DianQuanXian, never from request parameters.
    return {str(store).strip() for store in read_stores if str(store).strip().isdecimal()}


def get_slow_moving(platform, read_stores, *, query_executor):
    allowed = _allowed_stores(read_stores)
    result = {"platform": platform, "dates": [], "stores": [], "items": []}
    if not allowed:
        return result
    stores = ",".join(sorted(allowed))
    rows = query_executor(_stock_sql(platform, stores)) or []
    shops = {}
    day = None
    for as_of, owner, name, grade, title, store, sku, inventory, *series in rows:
        store = str(store).strip()
        if store not in allowed:
            continue
        day = date.fromisoformat(str(as_of))
        shop = shops.setdefault(store, {
            "store": store, "name": _text(name), "owner": _text(owner),
            "inventory": None, "trend": [None] * WINDOW, "total": 0, "slow_count": 0,
        })
        # Sum all inventory before filtering details, including stock with no slow amount.
        for i, amount in enumerate(series):
            if amount is not None:
                shop["trend"][i] = (shop["trend"][i] or 0) + amount
        if inventory is None:
            continue
        shop["inventory"] = (shop["inventory"] or 0) + inventory
        shop["total"] += 1
        shop["slow_count"] += int((series[-1] or 0) > 0)
        result["items"].append({
            "store": store, "sku": _text(sku), "title": _text(title), "grade": _text(grade),
            "inventory": _money(inventory), "trend": list(map(_money, series)),
        })

    if day is None:
        return result
    result["dates"] = [(day - timedelta(days=i)).isoformat() for i in reversed(range(WINDOW))]
    for shop in shops.values():
        if shop["inventory"] is not None:
            shop["inventory"] = _money(shop["inventory"])
            shop["trend"] = list(map(_money, shop["trend"]))
            result["stores"].append(shop)

    if result["stores"]:
        try:
            _attach_shop_ratios(result["stores"], day, query_executor)
        except Exception:
            logging.getLogger(__name__).exception("Failed to load daily stock-to-sales ratios")
            result["ratio_unavailable"] = True
    return result


def _item_data(platform, read_stores, query_executor, query):
    allowed = _allowed_stores(read_stores)
    latest = query_executor(f"SELECT MAX(RiQi) FROM {TABLES[platform]}") if allowed else []
    if not latest or not latest[0]:
        return None, []
    day = date.fromisoformat(str(latest[0]))
    sql = query(platform, ",".join(sorted(allowed)), day)
    return day.isoformat(), [
        (str(store).strip(), _text(sku), a, b)
        for store, sku, a, b in query_executor(sql) or [] if str(store).strip() in allowed
    ]


def get_sales(platform, read_stores, *, query_executor):
    day, rows = _item_data(platform, read_stores, query_executor, _sales_sql)
    return {"date": day, "sales": [
        [store, sku, float(week or 0), float(month or 0)] for store, sku, week, month in rows
    ]}


def get_item_ratios(platform, read_stores, *, query_executor):
    day, rows = _item_data(platform, read_stores, query_executor, _item_ratio_sql)
    return {"date": day, "ratios": [
        [store, sku, _money(average), _money(cost)] for store, sku, average, cost in rows
    ]}


def slow_moving_response(platform, get_access, *, query_executor):
    try:
        load = {"sales": get_sales, "ratios": get_item_ratios}.get(request.args.get("view"), get_slow_moving)
        report = load(platform, get_access()["read_stores"], query_executor=query_executor)
        response = jsonify(success=True, **report)
    except Exception:
        current_app.logger.exception("Failed to load %s slow-moving report", platform)
        response = jsonify(success=False, message="暂时无法读取滞销数据，请稍后重试")
        response.status_code = 503
    response.headers["Cache-Control"] = "private, no-store"
    return response
