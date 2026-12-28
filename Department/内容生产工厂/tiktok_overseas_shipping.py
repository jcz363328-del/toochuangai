"""TikTok 海外仓发货：按店铺、SKU、仓库统计，汇总行只供核对。"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import PatternFill

import daily_replenishment as base

SHEET = "海外仓发货"
SUMMARY = "全国美"
DETAILS = "_海外仓明细"
US_WAREHOUSES = ("FBT-US", "美东", "美西")
COLUMNS = [
    "仓库", "分类", "店", "SKU", "库存", "在途", "本地仓", "待到货", "销售量", "日均销量",
    "可售天数_库存", "可售天数_库存+在途", "发货量", "发货后可售天数", "K值", "产品备注",
    "本地仓原库存", "长库龄",
]


def site_sql(settings):
    # 站点表截止前天，发货表截止昨天。一次读取订单，分别统计，库存行决定发货表的仓库范围。
    site_start = settings["as_of_date"] - timedelta(days=settings["site_days"] + 1)
    site_end = settings["as_of_date"] - timedelta(days=2)
    start, end = settings["sales_start"], settings["sales_end"]
    return f"""/* daily_replenishment_tiktok:site_sales_inventory */
WITH Sales AS (
        SELECT SKU,FaHuoCang,
               SUM(CASE WHEN DingGouRiQi BETWEEN '{site_start}' AND '{site_end}' THEN XiaoLiang ELSE 0 END) SiteSales,
               MAX(CASE WHEN DingGouRiQi BETWEEN '{site_start}' AND '{site_end}' THEN 1 ELSE 0 END) HasSite,
               SUM(CASE WHEN DingGouRiQi >= '{start}' THEN XiaoLiang ELSE 0 END) ShipSales,
               SUM(CASE WHEN DingGouRiQi >= '{start}' AND LEFT(DanHao,2)<>'57' THEN XiaoLiang ELSE 0 END) Samples
          FROM v_TK_DingDan
         WHERE DingGouRiQi BETWEEN '{min(site_start, start)}' AND '{end}'
         GROUP BY SKU,FaHuoCang
), Inventory AS (
        SELECT ZhuSKU,Cang,Dian,SUM(ShuLiang) Stock,SUM(ZaiTu) Transit
          FROM v_TK_KuCun
         GROUP BY ZhuSKU,Cang,Dian
)
SELECT COALESCE(i.ZhuSKU,s.SKU) SKU,COALESCE(i.Cang,s.FaHuoCang) Warehouse,
       s.SiteSales,i.Stock,i.Transit,i.Dian,s.ShipSales,s.Samples
  FROM Inventory i FULL JOIN Sales s ON i.ZhuSKU=s.SKU AND i.Cang=s.FaHuoCang
 WHERE i.ZhuSKU IS NOT NULL OR s.HasSite=1
 ORDER BY SKU,Warehouse"""


AGE_SQL = """/* daily_replenishment_tiktok:warehouse_age */
SELECT SKU,Dian,Cang,KuLing,SUM(ShuLiang),SUM(ChangKuLing)
  FROM v_TK_KuLing
 GROUP BY SKU,Dian,Cang,KuLing
 ORDER BY SKU,Dian,Cang,KuLing"""


def coverage(stock, daily):
    if not stock:
        return 0
    if not daily:
        return 999
    return int((Decimal(str(stock)) / Decimal(str(daily))).to_integral_value(rounding=ROUND_HALF_UP))


def build_sheet(main, warehouse_rows, age_rows, notes, recent_days):
    products = {}
    for row in main["rows"]:
        values = dict(zip(main["columns"], row["values"]))
        key = str(values["店铺"]).strip(), values["SKU"]
        products[key] = values

    aged = defaultdict(int)
    bands = defaultdict(list)
    for sku, store, warehouse, band, stock, old in age_rows:
        key = str(store).strip(), str(sku).strip(), str(warehouse).strip()
        aged[key] += int(old or 0)
        bands[key].append(f"{band}：{stock or 0}")

    grouped = defaultdict(dict)
    for sku, warehouse, _, stock, transit, store, sales, samples in warehouse_rows:
        warehouse = str(warehouse or "").strip()
        key = str(store).strip(), str(sku).strip()
        if store is not None and key in products and warehouse and warehouse not in ("本地仓", SUMMARY):
            grouped[key][warehouse] = (stock or 0, transit or 0, sales or 0, samples or 0)

    rows, details = [], {}
    for key, product in products.items():
        warehouses = grouped.get(key, {})
        us = [warehouses[name] for name in US_WAREHOUSES if name in warehouses]
        if us:
            warehouses[SUMMARY] = tuple(map(sum, zip(*us)))
        local, pending = product["本地库存"], product["采购在途"]
        sku = product["SKU"]
        for warehouse, (stock, transit, sales, samples) in warehouses.items():
            daily = float((Decimal(str(sales)) / recent_days).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
            days = coverage(stock + transit, daily)
            age_key = (*key, warehouse)
            if samples or age_key in bands:
                details[str(len(rows))] = {"samples": int(samples), "age": "\n".join(bands[age_key])}
            rows.append([
                warehouse, product["分类"], product["店铺"], sku, stock, transit, local, pending,
                sales, daily, coverage(stock, daily), days, 0, days, product["K值"],
                "\n".join(notes.get(sku, [])), local, aged.get(age_key),
            ])
    return {"columns": COLUMNS, "rows": rows, "details": details, "purpose": "按仓库试算发货量与可售天数"}


def save_details(workbook, details, generation):
    sheet = workbook[SHEET]
    sheet.freeze_panes = "E2"
    for col, width in {"K": 18, "L": 23, "N": 18, "P": 34, "Q": 17, "R": 12}.items():
        sheet.column_dimensions[col].width = width
    if sheet.max_row > 1:
        for formula, color in [
            (f'AND(L2<{generation.get("ship_days", 35)},G2>0)', "FDE4E1"),
            (f'AND(L2<{generation.get("order_days", 45)},G2=0,H2=0)', "FFF1BD"),
        ]:
            sheet.conditional_formatting.add(f"L2:L{sheet.max_row}", FormulaRule(
                formula=[formula], fill=PatternFill("solid", fgColor=color)))
    if details:
        extra = workbook.create_sheet(DETAILS)
        extra.sheet_state = "hidden"
        extra.append(["行索引", "达人样品", "库龄明细"])
        for index, item in details.items():
            extra.append([int(index), item["samples"]])
            base._write_literal(extra.cell(extra.max_row, 3), item["age"])


def load_details(workbook):
    if DETAILS not in workbook.sheetnames:
        return {}
    return {str(index): {"samples": samples, "age": age or ""}
            for index, samples, age in workbook[DETAILS].iter_rows(min_row=2, max_col=3, values_only=True)}


TEMPLATE_HEADERS = [
    "*SKU", "店铺", "FNSKU", "三方仓SKU", "三方仓品名", "备货数量", "报关单价（USD）",
    "单箱数量（PCS）", "箱规长（cm）", "箱规宽（cm）", "箱规高（cm）", "商品包装重量（g）",
    "商品包装规格（cm）长", "商品包装规格（cm）宽", "商品包装规格（cm）高", "商品备注",
]


def export_templates(rows, items, write_stores):
    """按原表模板分仓导出。仅接受快照中可写的明细，备注从快照读取。"""
    available = {(str(row[2]).strip(), row[3], row[0]): row[15] for row in rows
                 if str(row[2]).strip() in write_stores and row[0] in (*US_WAREHOUSES, "FBT-UK")}
    if not isinstance(items, list) or not items:
        raise ValueError("请先填写发货量")
    by_warehouse = defaultdict(list)
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("发货明细格式不正确")
        store, sku, warehouse = (str(item.get(k, "")).strip() for k in ("store", "sku", "warehouse"))
        key = store, sku, warehouse
        if key not in available:
            raise ValueError("请检查店铺写入权限、仓库和 SKU，或刷新快照后重试")
        quantity = item.get("quantity")
        if type(quantity) is not int or not 0 < quantity <= 2147483647:
            raise ValueError("发货量必须是有效的正整数")
        by_warehouse[warehouse].append((sku, quantity, available.pop(key)))

    files = {}
    for warehouse, entries in by_warehouse.items():
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Sheet1"
        sheet.append(TEMPLATE_HEADERS)
        for index, (sku, quantity, note) in enumerate(entries, 2):
            for col, value in ((1, sku), (4, sku), (6, quantity), (16, note)):
                base._write_literal(sheet.cell(index, col), value)
        stream = BytesIO()
        workbook.save(stream)
        workbook.close()
        files[f"{warehouse}，{sum(qty for _, qty, _ in entries)}个.xlsx"] = stream.getvalue()
    if len(files) == 1:
        name, content = files.popitem()
        return name, BytesIO(content)
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as out:
        for name, content in files.items():
            out.writestr(name, content)
    archive.seek(0)
    return "海外仓备货单.zip", archive
