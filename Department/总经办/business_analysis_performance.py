"""Financial metrics shared by the homepage, performance and store-tier views."""

from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone

from .business_analysis_fiscal_overview import (
    MONTH_PATTERN, _display_department, _fetch_raw_rows, _iso_date, _metric_store_keys,
)


class FinancialSnapshotUnavailable(ValueError):
    pass


def _metric(sales, profit, base):
    return {
        "sales": float(sales or 0),
        "grossProfit": float(profit) if profit is not None else None,
        "marginBase": float(base) if base is not None else None,
        "grossMargin": float(profit) / float(base) if profit is not None and base else None,
    }


def _aggregate(rows):
    rows = list(rows)
    missing = any(
        (row.get("grossProfit") is None or row.get("marginBase") is None)
        and row.get("sales") for row in rows
    )
    return _metric(
        sum(row.get("sales") or 0 for row in rows),
        None if missing else sum(row.get("grossProfit") or 0 for row in rows),
        None if missing else sum(row.get("marginBase") or 0 for row in rows),
    )


def _growth(current, previous, current_days, previous_days):
    return current / current_days / (previous / previous_days) - 1 if previous else None


def synchronize_performance(payload, period):
    """Replace the financial partition before applying the caller's access scope.

    Store tier/history and operational partitions retain their existing sources.
    The current month uses the exact homepage totals; comparisons are cut to the
    same elapsed days, using daily amounts saved in that same fiscal snapshot.
    """
    if not MONTH_PATTERN.fullmatch(period):
        raise FinancialSnapshotUnavailable("请选择有效的业绩月份。")
    year, month = map(int, period.split("-"))
    start_year = year if month >= 6 else year - 1
    fiscal_year = f"{start_year}-{start_year + 1}"
    raw = _fetch_raw_rows(fiscal_year)
    selected = [row for row in raw if _iso_date(row.get("PeriodStart"))[:7] == period]
    if not selected or any(
        "PreviousMonthDaily" not in row or "YearAgoDaily" not in row for row in selected
    ):
        raise FinancialSnapshotUnavailable("首页财务快照正在更新，请稍后刷新。")
    latest = max((_iso_date(row.get("LatestActualDate")) for row in raw), default="")
    last_day = monthrange(year, month)[1]
    # When this month has no imported data yet, keep a one-day comparison (the
    # existing dashboard convention), and report the actual cutoff separately.
    current_days = min(int(latest[8:10]), last_day) if latest[:7] == period else (
        last_day if latest[:7] > period else 1
    )
    previous_year, previous_month = (year, month - 1) if month > 1 else (year - 1, 12)
    periods = [
        {"key": key, "year": y, "month": m, "label": f"{y}-{m:02d}"}
        for key, y, m in (("current", year, month), ("previous", previous_year, previous_month),
                          ("yearAgo", year - 1, month))
    ]
    is_partial = current_days < last_day
    days = {
        item["key"]: min(current_days, monthrange(item["year"], item["month"])[1])
        if is_partial else monthrange(item["year"], item["month"])[1]
        for item in periods
    }
    result = deepcopy(payload)
    data = result.setdefault("data", {})
    old_stores = {int(row["store"]): row for row in data.get("performance", {}).get("stores", [])}
    stores, period_rows = [], []
    metric_stores = _metric_store_keys(raw)
    for row in selected:
        if str(row["Store"]).strip() not in metric_stores:
            continue
        store = int(row["Store"])
        detail = dict(old_stores.get(store, {}), store=store,
                      department=_display_department(row.get("Department")),
                      leader=row.get("Department"), operator=row.get("Operator"))
        metrics = {"current": _metric(row.get("Actual"), row.get("GrossProfit"), row.get("MarginBase"))}
        for key, field in (("previous", "PreviousMonthDaily"), ("yearAgo", "YearAgoDaily")):
            metrics[key] = _aggregate(day for day in row[field] if day["day"] <= days[key])
        detail.update(metrics)
        detail["momSalesGrowth"] = _growth(metrics["current"]["sales"], metrics["previous"]["sales"],
                                          days["current"], days["previous"])
        detail["yoySalesGrowth"] = _growth(metrics["current"]["sales"], metrics["yearAgo"]["sales"],
                                          days["current"], days["yearAgo"])
        stores.append(detail)
        for item in periods:
            period_rows.append({
                "periodKey": item["key"], "period": item["label"], "year": item["year"], "month": item["month"],
                "store": store, "department": detail["department"], "leader": detail["leader"],
                "operator": detail["operator"], **metrics[item["key"]],
            })
    groups = defaultdict(list)
    for row in stores:
        groups[row["department"]].append(row)
    departments = []
    for name, members in [("合计", stores), *sorted(groups.items())]:
        metrics = {key: _aggregate(row[key] for row in members) for key in days}
        departments.append({
            "name": name, "isTotal": name == "合计", **metrics,
            "momSalesGrowth": _growth(metrics["current"]["sales"], metrics["previous"]["sales"],
                                      days["current"], days["previous"]),
            "yoySalesGrowth": _growth(metrics["current"]["sales"], metrics["yearAgo"]["sales"],
                                      days["current"], days["yearAgo"]),
        })
    data["performance"] = {"periods": periods, "stores": stores, "periodRows": period_rows,
                           "departments": departments}
    data.setdefault("meta", {})["financialSnapshot"] = {
        "fiscalYear": fiscal_year, "period": period,
        "latestActualDate": min(latest, f"{period}-{last_day:02d}") if latest else None,
        "days": days, "source": "homepage-fiscal-snapshot",
    }
    result.setdefault("sources", {})["performance"] = {
        "mode": "daily-snapshot", "snapshot": "homepage-fiscal-snapshot",
        "latestActualDate": data["meta"]["financialSnapshot"]["latestActualDate"],
    }
    # These audit totals belong to the replaced financial partition.
    for key in ("sourceTotals", "curatedTotals", "reconciliation"):
        data["meta"].pop(key, None)
    return result


def refresh_financial_formulas(payload):
    """Rebuild traces after permission filtering, including comparable-day inputs."""
    data = payload["data"]
    metadata = data["meta"]["financialSnapshot"]
    days = metadata["days"]
    rows = data["performance"]["periodRows"]
    totals = {key: _aggregate(row for row in rows if row["periodKey"] == key) for key in days}
    values = {
        "salesCurrent": totals["current"]["sales"], "profitCurrent": totals["current"]["grossProfit"],
        "marginBaseCurrent": totals["current"]["marginBase"],
        "salesPrevious": totals["previous"]["sales"], "salesYearAgo": totals["yearAgo"]["sales"],
        "daysCurrent": days["current"], "daysPrevious": days["previous"], "daysYearAgo": days["yearAgo"],
    }
    definitions = [
        ("sales.current", "本期结算销售额", "USD", values["salesCurrent"], ["salesCurrent"]),
        ("profit.current", "本期毛利润", "USD", values["profitCurrent"], ["profitCurrent"]),
        ("margin.current", "本期毛利率", "ratio", totals["current"]["grossMargin"], ["profitCurrent", "marginBaseCurrent"]),
        ("growth.daily_mom", "日均环比", "ratio",
         _growth(values["salesCurrent"], values["salesPrevious"], days["current"], days["previous"]),
         ["salesCurrent", "daysCurrent", "salesPrevious", "daysPrevious"]),
        ("growth.yoy", "日均同比", "ratio",
         _growth(values["salesCurrent"], values["salesYearAgo"], days["current"], days["yearAgo"]),
         ["salesCurrent", "daysCurrent", "salesYearAgo", "daysYearAgo"]),
    ]
    old = {row["id"]: row for row in payload.get("formulas", [])}
    visible = data["meta"].get("accessScope", {}).get("canViewAmounts", True)
    formulas = []
    for formula_id, label, unit, value, inputs in definitions:
        formula = dict(old.get(formula_id, {}), id=formula_id, label=label, unit=unit,
                       value=value if visible or unit == "ratio" else None,
                       status="ok" if value is not None else "missing-input",
                       evaluatedAt=datetime.now(timezone.utc).isoformat())
        formula.setdefault("expression", label)
        formula["inputs"] = [
            {"key": key, "label": key, "value": values[key] if visible or key.startswith("days") else None,
             "source": "首页财务快照"} for key in inputs
        ]
        formulas.append(formula)
    ids = {row[0] for row in definitions}
    payload["formulas"] = formulas + [row for row in payload.get("formulas", []) if row["id"] not in ids]
    return payload
