"""Store-specific daily reviews for the Amazon replenishment center."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import hashlib
import json
import uuid

from . import daily_replenishment_operation as op

Error = op.base.DailyReplenishmentError


def assignments():
    """Use only live operating assignments with write access, never all store admins."""
    rows = op.base.sf_db("""
        SELECT DISTINCT p.Dian, LTRIM(RTRIM(p.YunYing)), d.LeiXing
        FROM dbo.v_PinPaiDianPu p
        LEFT JOIN dbo.DianQuanXian d ON d.Dian=p.Dian AND d.LeiXing=1
            AND LTRIM(RTRIM(d.YunYing))=LTRIM(RTRIM(p.YunYing))
        WHERE p.Dian > 0
    """)
    result = defaultdict(set)
    for number, name, writable in rows:
        operators = result[str(number)]
        if name and writable == 1:
            operators.add(name)
    return result


def assigned_operator(roster, store):
    names = roster.get(store, set())
    if len(names) != 1:
        raise Error("该店无可写的实际运营或有多位可写运营，请核对店铺分工")
    return next(iter(names))


def card_parameters(owner, *, target_owner=None):
    """Keep the store operator's sales window; only manual tests can use a different ABC target."""
    parameters, _ = op._operation_parameters(owner=owner)
    if target_owner and target_owner != owner:
        reviewer, _ = op._operation_parameters(owner=target_owner)
        parameters = dict(parameters, target_a=reviewer["target_a"], target_b=reviewer["target_b"],
                          target_c=reviewer["target_c"])
    return parameters


def main_snapshot(name, access, owner, *, target_owner=None):
    """Compute fresh advice, excluding manual quantities from the operator's editable snapshot."""
    path = op.get_shared_today_snapshot()
    if path is None:
        raise Error("请先在智能补货中心生成今日快照")
    source = op.load_snapshot_cached(path, copy_payload=False)
    generation = source["generation"]
    if not generation.get("shared_revision") or source.get("calculation_context") is None:
        raise Error("今日快照缺少计算依据，请重新生成")
    parameters = card_parameters(owner, target_owner=target_owner)
    # Keep all rows in the operator's normal scope: rule groups and confirmation indexes
    # must match the workspace. Other sheets are not needed to calculate order quantities.
    basis = {"generation": generation, "calculation_context": source["calculation_context"],
             "sheets": {op.base.SHEET_NAME: source["sheets"][op.base.SHEET_NAME]}}
    return op._recalculate_personal_quantities(name, owner, parameters, access, source_payload=basis)


def target_days(parameters):
    return {grade: parameters["target_" + grade.lower()] for grade in "ABC"}


def plan_for_store(payload, store, operator, day, trial=False, *, include_empty=False):
    generation = payload.get("generation", {})
    if day != date.today().isoformat() or generation.get("as_of_date") != day:
        raise Error("明细已过期，请查看今天的补货消息")
    sheet = payload["sheets"][op.base.SHEET_NAME]
    columns = sheet["columns"]
    inventory, pending, daily = (columns.index(key) for key in ("总库存", "待到货", "日均销量"))
    targets = target_days(generation.get("operation_parameters") or op.OPERATION_PARAMETER_DEFAULTS)
    category = columns.index("分类") if "分类" in columns else None
    items = []
    seen = set()
    for entry in op._purchase_plan_item_details(sheet):
        if entry["store"] != store or entry["purchaser"] != operator:
            continue
        sku, idx = entry["source_sku"], entry["row_index"]
        if sku in seen:
            raise Error("同店同运营存在重复 SKU，请核对后再处理")
        seen.add(sku)
        row = sheet["rows"][idx]
        stock, incoming, sales = (op.base._compact_number(row[i]) for i in (inventory, pending, daily))
        qty = entry["quantity"]
        grade = str(row[category] or "").strip()[:1].upper() if category is not None else ""
        items.append(dict(index=idx, sku=sku, quantity=qty, stock=stock, pending=incoming, daily=sales,
                          category=grade if grade in targets else "",
                          before=op.base._available_days(stock + incoming, sales),
                          after=op.base._available_days(stock + incoming + qty, sales)))
    if not items and not include_empty:
        return None
    items.sort(key=lambda item: (item["before"], item["sku"]))
    plan = dict(day=day, store=store, operator=operator, trial=trial, items=items, targets=targets,
                sales_end=generation.get("sales_end"), revision=generation.get("shared_revision"))
    if generation.get("sales_reference_max_days"):
        plan["sales_reference_days"] = generation["recent_days"]
    plan["version"] = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    return plan


def validate_confirmation(meta, confirmations, payload, name, access):
    if not isinstance(meta, dict) or meta.get("trial") is not False:
        raise Error("测试明细不能同步到赛狐")
    store, day = str(meta.get("store")), meta.get("day")
    if store not in access["write_stores"] or assigned_operator(assignments(), store) != name:
        raise Error("该店运营或权限已变化，请重新核对")
    plan = plan_for_store(payload, store, name, day)
    if not plan or meta.get("version") != plan["version"]:
        raise Error("补货数据已变化，请重新打开明细核对")
    candidates = {item["index"]: item for item in plan["items"]}
    for item in confirmations:
        if not isinstance(item, dict) or type(item.get("index")) is not int:
            raise Error("无效的补货行")
        original = candidates.get(item["index"])
        if not original or (item.get("store"), item.get("sku"), item.get("operator")) != (store, original["sku"], name):
            raise Error("所选商品与本店补货明细不一致")
        if type(item.get("quantity")) is not int or not 0 < item["quantity"] <= 2147483647:
            raise Error("下单量必须为有效的正整数")
    # Reopening this day's card must not create another plan.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"amazon-replenishment/{day}/{store}/{name}"))
