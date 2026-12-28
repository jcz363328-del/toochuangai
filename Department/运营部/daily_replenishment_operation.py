from __future__ import annotations

import os
import json
import tempfile
import hashlib
import copy
import re
import sqlite3
from contextlib import closing, contextmanager
import shutil
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from threading import Lock, RLock
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from flask import Blueprint, current_app, g, has_request_context, jsonify, redirect, render_template, request, send_file, session, url_for
from openpyxl import load_workbook
from openpyxl.comments import Comment

import daily_replenishment as base
from integrations.sellfox import sellfox_purchase
from integrations import purchase_audit
from department_permissions import require_permission, is_local_superadmin, permission_manager
from bjc import dui_db
from tools import escape_sql_literal
from core.replenishment_http import compress_replenishment_response
from core.replenishment_navigation import default_replenishment_platform
from shared_modules.replenishment_sites import PAID_SALES, SALES_SOURCES, SITE_STOCK
from .shipping_reference import get_reference as get_shipping_reference, reference_response
from .replenishment_slow_moving import slow_moving_response


daily_replenishment_operation_bp = Blueprint("daily_replenishment_operation", __name__)
daily_replenishment_operation_bp.after_request(compress_replenishment_response)

PERMISSION_NAME = "daily_replenishment_operation"
FEISHU_TEST_REVIEWER = "周俊成"
SHEET_ORDER = ("库存明细", "在途", "日常补货", "FBA发货", "每日库存", "海运即将到货", "低毛利率")
_refresh_lock = RLock()
_snapshot_cache_lock = Lock()
_snapshot_cache: dict[str, tuple[int, dict[str, Any]]] = {}
_refresh_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="daily-replenishment-refresh")
_refresh_jobs_lock = Lock()
_refresh_jobs: dict[str, dict[str, Any]] = {}
SEA_SHIPPING_RECOMMENDATION_DAYS = 30
SEA_SHIPPING_RECOMMENDATION_MIN_AVG = 20.0
SEA_RECOMMENDATION_SHEET = "推荐海运"
SALES_TREND_SHEET = "近15天销量"
SNAPSHOT_SHEET_ORDER = (*SHEET_ORDER, SEA_RECOMMENDATION_SHEET, SALES_TREND_SHEET)
_SNAPSHOT_INPUTS = ("calculation_context", "low_margin_basis")


def _normalized_store(value: Any) -> str:
    return str(value or "").strip()


def get_store_permissions(user_name: str, *, query_executor=base.sf_db, allow_local_admin=True) -> dict[str, Any]:
    """按飞书用户名读取 DianQuanXian：2=阅读，1=增删改。"""
    if allow_local_admin and has_request_context() and is_local_superadmin() and session.get('feishu_user_id') and not getattr(g, 'permission_debug_state', None) and not session.get('permission_debug_user_open_id'):
        rows = query_executor("SELECT DISTINCT Dian FROM dbo.DianQuanXian WHERE Dian IS NOT NULL") or []
        stores = {_normalized_store(row[0] if isinstance(row, (list, tuple)) else row) for row in rows}
        stores.discard('')
        return {"read_stores": stores, "write_stores": stores, "can_write": True}
    normalized_name = str(user_name or "").split("（", 1)[0].strip()
    if not normalized_name:
        return {"read_stores": set(), "write_stores": set(), "can_write": False}
    safe_name = escape_sql_literal(normalized_name)
    rows = query_executor(
        "/* daily_replenishment_operation:store_permissions */\n"
        "SELECT DISTINCT Dian,LeiXing FROM dbo.DianQuanXian "
        f"WHERE LTRIM(RTRIM(YunYing))=N'{safe_name}' AND Dian IS NOT NULL AND LeiXing IN (1,2)"
    ) or []
    read_stores: set[str] = set()
    write_stores: set[str] = set()
    for row in rows:
        values = list(row) if isinstance(row, (list, tuple)) else [row]
        store = _normalized_store(values[0] if values else "")
        try:
            permission_type = int(values[1]) if len(values) > 1 else 0
        except (TypeError, ValueError):
            permission_type = 0
        if not store:
            continue
        if permission_type == 2:
            read_stores.add(store)
        elif permission_type == 1:
            write_stores.add(store)
            read_stores.add(store)
    return {
        "read_stores": read_stores,
        "write_stores": write_stores,
        "can_write": bool(write_stores),
    }


def get_operator_stores(user_name: str, *, query_executor=base.sf_db) -> set[str]:
    return set(get_store_permissions(user_name, query_executor=query_executor)["read_stores"])


def _visible_skus(stores: set[str], *, query_executor=base.sf_db) -> set[str]:
    if not stores:
        return set()
    literals = ",".join(f"N'{escape_sql_literal(store)}'" for store in sorted(stores))
    rows = query_executor(
        "/* daily_replenishment_operation:visible_skus */\n"
        "SELECT DISTINCT sd.SKU FROM dbo.SKUDian sd "
        f"WHERE LTRIM(RTRIM(CONVERT(NVARCHAR(100),sd.Dian))) IN ({literals}) "
        "AND sd.SKU IS NOT NULL"
    ) or []
    return {
        str(row[0] if isinstance(row, (list, tuple)) else row or "").lstrip("@").strip()
        for row in rows
        if str(row[0] if isinstance(row, (list, tuple)) else row or "").strip()
    }


def scoped_query_executor(user_name: str, *, query_executor=base.sf_db, allow_local_admin=True):
    """为当前运营人员构建仅返回其店铺数据的查询执行器。"""
    access = get_store_permissions(user_name, query_executor=query_executor, allow_local_admin=allow_local_admin)
    stores = set(access["read_stores"])
    visible_skus = _visible_skus(stores, query_executor=query_executor)
    access["visible_skus"] = visible_skus

    def execute(sql: str):
        # 运营部门用户均可进入功能；没有店铺映射时返回空数据，不放行全量数据。
        if not stores:
            return []
        rows = list(query_executor(sql) or [])
        marker = str(sql or "")
        if "daily_replenishment:core" in marker:
            return [row for row in rows if len(row) > 1 and _normalized_store(row[1]) in stores]
        if "daily_replenishment:sites" in marker:
            return [row for row in rows if row and str(row[0] or "").strip() in visible_skus]
        if "daily_replenishment:sheet_fba_shipping" in marker:
            return [row for row in rows if len(row) > 3 and _normalized_store(row[3]) in stores]
        if "daily_replenishment:sheet_ocean_arrivals" in marker:
            return [row for row in rows if len(row) > 2 and _normalized_store(row[2]) in stores]
        if "daily_replenishment:sheet_inventory_detail" in marker:
            return [row for row in rows if len(row) > 1 and str(row[1] or "").strip() in visible_skus]
        if "daily_replenishment:sheet_transit" in marker:
            return [
                row for row in rows
                if row and any(str(value or "").lstrip("@").strip() in visible_skus for value in row[:2])
            ]
        if "daily_replenishment:sheet_daily_inventory" in marker or "daily_replenishment:sheet_low_margin" in marker:
            return [row for row in rows if row and str(row[0] or "").strip() in visible_skus]
        if "daily_replenishment:smart_sales_history" in marker or "daily_replenishment:smart_sites" in marker:
            return [row for row in rows if row and str(row[0] or "").strip() in visible_skus]
        if "daily_replenishment:smart_margins" in marker:
            return [row for row in rows if row and str(row[0] or "").strip() in visible_skus]
        if "daily_replenishment:sea_shipping" in marker:
            return [row for row in rows if row and str(row[0] or "").lstrip("@").strip() in visible_skus]
        if "daily_replenishment:smart_status" in marker:
            return [
                row for row in rows
                if len(row) > 1 and str(row[1] or "").strip() in visible_skus
            ]
        return rows

    return execute, access


def _current_user_name(*, query_executor=base.sf_db) -> str:
    request_state = getattr(g, "permission_debug_state", None) if has_request_context() else None
    request_debug_name = (
        str(request_state.get("user_name") or "").strip()
        if isinstance(request_state, dict)
        else ""
    )
    name = str(
        request_debug_name
        or session.get("permission_debug_user_name")
        or session.get("feishu_user_name")
        or ""
    ).split("（", 1)[0].strip()
    if name and name not in {"用户", "飞书用户"}:
        return name

    request_debug_open_id = (
        str(request_state.get("user_open_id") or "").strip()
        if isinstance(request_state, dict)
        else ""
    )
    open_id = str(
        request_debug_open_id
        or session.get("permission_debug_user_open_id")
        or session.get("feishu_open_id")
        or session.get("feishu_user_id")
        or ""
    ).strip()
    if not open_id:
        return ""
    safe_open_id = escape_sql_literal(open_id)
    rows = query_executor(
        "/* daily_replenishment_operation:resolve_user_name */\n"
        "IF OBJECT_ID(N'dbo.feishu_id_tc', N'U') IS NOT NULL "
        f"SELECT TOP 1 YONGHU FROM dbo.feishu_id_tc WHERE FeiShu_ID=N'{safe_open_id}' "
        "ELSE IF OBJECT_ID(N'dbo.feishu_id', N'U') IS NOT NULL "
        f"SELECT TOP 1 YONGHU FROM dbo.feishu_id WHERE FeiShu_ID=N'{safe_open_id}'"
    ) or []
    if rows:
        first = rows[0] if isinstance(rows, list) else rows
        resolved = first[0] if isinstance(first, (list, tuple)) else first
        name = str(resolved or "").split("（", 1)[0].strip()
        if name:
            session["feishu_user_name"] = name
            return name
    return ""


def _snapshot_owner_key(user_name: str) -> str:
    normalized_name = str(user_name or "").split("（", 1)[0].strip()
    return hashlib.sha256((normalized_name + "|dianquanxian-v1").encode("utf-8")).hexdigest()[:20]


def get_output_dir(*, create: bool = False) -> Path:
    configured = current_app.config.get("DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR")
    raw = configured or os.environ.get("DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR")
    output_dir = Path(str(raw)).expanduser() if raw else base.get_output_dir() / "_日常补货运营"
    if create:
        output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def get_snapshot_path(snapshot_date: date | None = None, *, user_name: str = "") -> Path:
    target = snapshot_date or date.today()
    owner = _snapshot_owner_key(user_name)
    return get_output_dir() / "_每日快照" / owner / f"{target:%Y%m%d}日常补货运营.json"


def _existing_snapshot(path: Path) -> Path | None:
    if path.is_file():
        return path
    legacy = path.with_suffix(".xlsx")
    return legacy if legacy.is_file() else None


def save_json_snapshot(path: Path, payload: dict[str, Any], *, copy_cache: bool = True) -> None:
    """Atomically persist snapshot data, never response/user metadata.

    copy_cache=False is reserved for private replacements of read-only cache
    branches; ordinary callers retain defensive copying of mutable payloads.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".json", delete=False) as stream:
            temporary = Path(stream.name)
            # Encode once with the JSON accelerator instead of writing each
            # individual token through Python's streaming encoder.
            stream.write(json.dumps({"sheets": payload.get("sheets") or {},
                                     "generation": payload.get("generation") or {},
                                     **{key: payload[key] for key in _SNAPSHOT_INPUTS if key in payload}},
                                    ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=base._json_value))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    cache_snapshot_payload(path, payload, copy_payload=copy_cache)


def _copy_snapshot(source: Path, destination: Path) -> None:
    if source.suffix.lower() == destination.suffix.lower():
        shutil.copy2(source, destination)
        cache_snapshot_payload(destination, load_snapshot_cached(source, copy_payload=False),
                               copy_payload=False)
    else:
        save_json_snapshot(destination, load_snapshot_cached(source))


def get_today_snapshot(*, user_name: str = "") -> Path | None:
    path = get_snapshot_path(user_name=user_name)
    return _existing_snapshot(path)


def get_shared_today_snapshot() -> Path | None:
    """仅使用明确标记的全量共享快照，不从个人快照猜测全量数据。"""
    path = get_output_dir() / '_每日快照' / '_shared_full_v1' / f'{date.today():%Y%m%d}日常补货运营.json'
    return _existing_snapshot(path)


def get_shared_snapshot_path() -> Path:
    return get_output_dir() / '_每日快照' / '_shared_full_v1' / f'{date.today():%Y%m%d}日常补货运营.json'


def _scope_snapshot_payload(payload: dict[str, Any], access: dict[str, Any], *,
                            sheet_names: set[str] | None = None, share_cells: bool = False) -> dict[str, Any]:
    """Filter by DianQuanXian. Shared cells must stay read-only or be detached before editing."""
    copy_cell = (lambda value: value) if share_cells else copy.deepcopy
    scoped = {key: copy.deepcopy(value) for key, value in payload.items()
              if key != "sheets" and key not in _SNAPSHOT_INPUTS}
    scoped["sheets"] = {}
    stores = {_normalized_store(value) for value in access.get("read_stores") or set()}
    visible_skus = {str(value or "").lstrip("@").strip() for value in access.get("visible_skus") or set()}
    sheets = payload.get("sheets") or {}

    def keep_store(row: list[Any], index: int) -> bool:
        return len(row) > index and _normalized_store(row[index]) in stores

    def keep_sku(row: list[Any], indexes: tuple[int, ...]) -> bool:
        return any(
            len(row) > index and str(row[index] or "").lstrip("@").strip() in visible_skus
            for index in indexes
        )

    rules = {
        "库存明细": lambda row: keep_sku(row, (1,)),
        "在途": lambda row: keep_sku(row, (0, 1)),
        base.SHEET_NAME: lambda row: keep_store(row, 1),
        "FBA发货": lambda row: keep_store(row, 3),
        "每日库存": lambda row: keep_sku(row, (0,)),
        "海运即将到货": lambda row: keep_store(row, 2),
        "低毛利率": lambda row: keep_sku(row, (0,)),
        SEA_RECOMMENDATION_SHEET: lambda row: keep_sku(row, (0,)),
        SALES_TREND_SHEET: lambda row: keep_sku(row, (0,)),
    }
    for name, sheet in sheets.items():
        rule = rules.get(name)
        # Unknown sheets have no authorization rule and must never be exposed.
        if rule is None or (sheet_names is not None and name not in sheet_names):
            continue
        source_sheet = sheet
        sheet = {key: copy.deepcopy(value) for key, value in source_sheet.items()
                 if key not in ("rows", "comments", "styles")}
        scoped["sheets"][name] = sheet
        old_rows = source_sheet.get("rows") or []
        kept_indexes = [index for index, row in enumerate(old_rows) if rule(row)]
        sheet["rows"] = [copy_cell(old_rows[index]) for index in kept_indexes]
        comments = source_sheet.get("comments") or {}
        sheet["comments"] = {
            str(new_index): copy_cell(comments[str(old_index)])
            for new_index, old_index in enumerate(kept_indexes)
            if str(old_index) in comments
        }
        styles = source_sheet.get("styles") or {}
        sheet["styles"] = {
            str(new_index): copy_cell(styles[str(old_index)])
            for new_index, old_index in enumerate(kept_indexes)
            if str(old_index) in styles
        }
    return scoped


def _scoped_main_row_indexes(payload: dict[str, Any], access: dict[str, Any]) -> list[int]:
    """Return full-snapshot row indexes for the authorized 日常补货 rows."""
    sheet = (payload.get("sheets") or {}).get(base.SHEET_NAME) or {}
    columns = [str(value or "").strip() for value in sheet.get("columns") or []]
    try:
        store_index = columns.index("店铺")
    except ValueError as exc:
        raise base.DailyReplenishmentError("快照缺少“店铺”列，无法保存订货量") from exc
    stores = {_normalized_store(value) for value in access.get("read_stores") or set()}
    return [
        index
        for index, row in enumerate(sheet.get("rows") or [])
        if len(row) > store_index and _normalized_store(row[store_index]) in stores
    ]


def _coerce_order_quantity(value: Any, *, allow_zero: bool = True) -> int:
    number = base._as_number(value)
    if number is None or number < 0 or (not allow_zero and number <= 0):
        raise base.DailyReplenishmentError("订货量必须是大于 0 的整数" if not allow_zero else "订货量必须是大于等于 0 的整数")
    rounded = int(round(number))
    if abs(number - rounded) > 1e-9:
        raise base.DailyReplenishmentError("订货量必须是整数")
    return rounded


def _save_snapshot_quantity_changes(
    snapshot: Path,
    access: dict[str, Any],
    changes: list[dict[str, Any]],
) -> tuple[Path, int]:
    """Persist authorized quantity edits into the user's current snapshot."""
    if not changes:
        return snapshot, 0
    payload = load_snapshot_cached(snapshot, copy_payload=False)
    main = (payload.get("sheets") or {}).get(base.SHEET_NAME) or {}
    columns = [str(value or "").strip() for value in main.get("columns") or []]
    try:
        sku_index = columns.index("SKU")
        store_index = columns.index("店铺")
        operator_index = columns.index("运营")
        columns.index("订货量")
    except ValueError as exc:
        raise base.DailyReplenishmentError("快照缺少保存订货量所需的列") from exc
    rows = main.get("rows") or []
    scoped_indexes = _scoped_main_row_indexes(payload, access)
    resolved: dict[int, int] = {}
    for raw in changes:
        if not isinstance(raw, dict):
            raise base.DailyReplenishmentError("订货量修改明细格式不正确")
        try:
            scoped_index = int(raw.get("index"))
        except (TypeError, ValueError) as exc:
            raise base.DailyReplenishmentError("订货量修改缺少有效行号") from exc
        if scoped_index < 0 or scoped_index >= len(scoped_indexes):
            raise base.DailyReplenishmentError("订货量修改的行已失效，请刷新后重试")
        full_index = scoped_indexes[scoped_index]
        row = rows[full_index]
        expected = {
            "sku": str(row[sku_index] or "").strip(),
            "store": _normalized_store(row[store_index]),
            "operator": str(row[operator_index] or "").strip(),
        }
        for key in ("sku", "store", "operator"):
            if key in raw and str(raw.get(key) or "").strip() != expected[key]:
                raise base.DailyReplenishmentError("快照内容已变化，请刷新后再保存订货量")
        resolved[full_index] = _coerce_order_quantity(raw.get("quantity"), allow_zero=True)
    if not resolved:
        return snapshot, 0
    updated, changed = _with_order_quantities(payload, resolved)
    if changed:
        _write_order_quantities(snapshot, updated, changed)
    return snapshot, len(resolved)


def _with_order_quantities(payload, resolved):
    """Copy only edited rows and calculate each row's coverage from its own stock and velocity."""
    main = payload["sheets"][base.SHEET_NAME]
    columns = [str(value or "").strip() for value in main["columns"]]
    quantity_index = columns.index("订货量")
    rows = main["rows"]
    coverage_columns = ("总库存", "待到货", "日均销量", "订货后可售天数")
    after_days = {}
    if all(name in columns for name in coverage_columns):
        stock_index, pending_index, daily_index, after_index = (columns.index(name) for name in coverage_columns)
        after_days = {
            index: base._available_days(
                (base._as_number(rows[index][stock_index]) or 0)
                + (base._as_number(rows[index][pending_index]) or 0) + quantity,
                rows[index][daily_index],
            )
            for index, quantity in resolved.items()
        }
    changed = {index: quantity for index, quantity in resolved.items()
               if base._as_number(rows[index][quantity_index]) != quantity
               or (index in after_days and rows[index][after_index] != after_days[index])}
    if not changed:
        return payload, changed
    updated_rows = list(rows)
    for index, quantity in changed.items():
        updated_rows[index] = list(rows[index])
        updated_rows[index][quantity_index] = quantity
        if index in after_days:
            updated_rows[index][after_index] = after_days[index]
    updated_sheets = dict(payload["sheets"])
    updated_sheets[base.SHEET_NAME] = dict(main, rows=updated_rows)
    return dict(payload, sheets=updated_sheets), changed


def _write_order_quantities(snapshot, updated_payload, changed):
    if snapshot.suffix.lower() == ".json":
        save_json_snapshot(snapshot, updated_payload, copy_cache=False)
        return

    snapshot.parent.mkdir(parents=True, exist_ok=True)
    main = updated_payload["sheets"][base.SHEET_NAME]
    columns = [str(value or "").strip() for value in main["columns"]]
    quantity_column = columns.index("订货量") + 1
    after_index = columns.index("订货后可售天数") if "订货后可售天数" in columns else None
    workbook = load_workbook(snapshot)
    temp_path: Path | None = None
    try:
        if base.SHEET_NAME not in workbook.sheetnames:
            raise base.DailyReplenishmentError("快照缺少日常补货工作表")
        sheet = workbook[base.SHEET_NAME]
        for full_index, quantity in changed.items():
            sheet.cell(row=full_index + 2, column=quantity_column).value = quantity
            if after_index is not None:
                sheet.cell(row=full_index + 2, column=after_index + 1).value = main["rows"][full_index][after_index]
        with tempfile.NamedTemporaryFile(dir=snapshot.parent, suffix=".xlsx", delete=False) as tmp:
            temp_path = Path(tmp.name)
        workbook.save(temp_path)
        os.replace(temp_path, snapshot)
        temp_path = None
    finally:
        workbook.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    cache_snapshot_payload(snapshot, updated_payload, copy_payload=False)


def _apply_synced_quantities(payload, *, recalculated=False):
    """Apply the latest successful plan per original SKU, never a caller-supplied row identity."""
    generation = payload.get("generation") or {}
    since = 0 if recalculated else generation.get("sellfox_quantity_version", 0)
    day = date.today().isoformat()
    with _parameter_db() as db:
        updates = db.execute("SELECT version, sku, quantity FROM sellfox_quantities "
                             "WHERE day=? AND version>? ORDER BY version", (day, since)).fetchall()
    if not updates:
        return payload, {}
    main = payload["sheets"][base.SHEET_NAME]
    sku_col = main["columns"].index("SKU")
    quantities = {sku: qty for _, sku, qty in updates}
    resolved = {i: quantities[sku] for i, row in enumerate(main["rows"])
                if (sku := str(row[sku_col] or "").strip()) in quantities}
    if not resolved and not recalculated:
        return payload, {}
    updated, changed = _with_order_quantities(payload, resolved) if resolved else (payload, {})
    return dict(updated, generation=dict(generation, sellfox_quantity_version=updates[-1][0])), changed


def _catch_up_synced_quantities(path):
    """Materialize pending SKU changes on read so other users need no regeneration."""
    source = load_snapshot_cached(path, copy_payload=False)
    updated, changed = _apply_synced_quantities(source)
    if updated is source:
        return
    with _refresh_lock:
        latest = load_snapshot_cached(path, copy_payload=False)
        if latest is not source:
            updated, changed = _apply_synced_quantities(latest)
        if updated is not latest:
            _write_order_quantities(path, updated, changed)


def _resolve_snapshot_for_user(user_name: str, *, access=None, owner=None) -> tuple[Path | None, bool]:
    snapshot, shared = _select_snapshot_for_user(user_name, access=access, owner=owner)
    if snapshot is not None:
        _catch_up_synced_quantities(snapshot)
    return snapshot, shared


def _select_snapshot_for_user(user_name: str, *, access=None, owner=None) -> tuple[Path | None, bool]:
    shared = get_shared_today_snapshot()
    if owner is None:
        owner = _parameter_owner() if has_request_context() else ""
    if shared is not None and owner:
        source = load_snapshot_cached(shared, copy_payload=False)
        revision = source.get("generation", {}).get("shared_revision")
        if revision:
            if access is None:
                _, access = scoped_query_executor(user_name)
            parameters, _ = _operation_parameters(owner=owner)
            personal = _parameter_snapshot_path(owner)
            if _personal_snapshot_matches(personal, revision, owner, parameters, access):
                return personal, False
            # Keep current snapshots readable while a full refresh is running.
            # Recheck after acquiring the lock: another request may have rebuilt it.
            with _refresh_lock:
                shared = get_shared_today_snapshot()
                source = load_snapshot_cached(shared, copy_payload=False)
                revision = source["generation"]["shared_revision"]
                parameters, _ = _operation_parameters(owner=owner)
                if not _personal_snapshot_matches(personal, revision, owner, parameters, access):
                    payload = _recalculate_personal_quantities(user_name, owner, parameters, access, source_payload=source)
                    payload.pop("_quantity_updates", None)
                    # This private result is handed off to the read-only cache.
                    save_json_snapshot(personal, payload, copy_cache=False)
                return personal, False
    # Old snapshots remain readable until the first shared refresh after upgrade.
    if owner:
        personal = _existing_snapshot(_parameter_snapshot_path(owner))
        if personal is not None:
            return personal, False
    own = get_today_snapshot(user_name=user_name)
    if own is not None:
        generation = load_snapshot_cached(own, copy_payload=False).get("generation") or {}
        if generation.get("operation_owner") and generation.get("operation_owner") == owner:
            return own, False
    if shared is None:
        return own, False
    # 只保留基于本轮全量快照之后的个人订货量修改。
    if own is not None and own.stat().st_mtime_ns > shared.stat().st_mtime_ns:
        return own, False
    return shared, True


def _personal_snapshot_matches(path, revision, owner, parameters, access):
    existing = _existing_snapshot(path)
    if existing is None:
        return False
    generation = load_snapshot_cached(existing, copy_payload=False).get("generation") or {}
    return (generation.get("shared_revision") == revision
            and generation.get("operation_owner") == owner
            and generation.get("operation_parameters") == parameters
            and generation.get("operation_scope") == _access_scope_key(access))



OPERATION_PARAMETER_DEFAULTS = {
    "target_a": 80, "target_b": 65, "target_c": 55,
    "low_margin_listing_days": 60, "low_margin_recent_days": 30,
    "low_margin_threshold": 0.1,
}


def _parameter_owner() -> str:
    return str(session.get("feishu_user_id") or "").strip()


def _parameter_snapshot_path(owner: str) -> Path:
    return get_output_dir() / "_每日快照" / ("account_" + hashlib.sha256(owner.encode("utf-8")).hexdigest()[:24]) / f"{date.today():%Y%m%d}日常补货运营.json"


@contextmanager
def _parameter_db():
    with closing(sqlite3.connect(get_output_dir(create=True) / "operation_parameters.sqlite3", timeout=15)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS operation_parameters (owner TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS purchase_stores (owner TEXT PRIMARY KEY, stores TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS feishu_subscriptions (owner TEXT PRIMARY KEY)")
        db.execute("""CREATE TABLE IF NOT EXISTS sellfox_quantities (
            version INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, sku TEXT NOT NULL,
            quantity INTEGER NOT NULL, UNIQUE(day,sku))""")
        yield db


def subscribed_owners():
    with _parameter_db() as db:
        return {owner for owner, in db.execute("SELECT owner FROM feishu_subscriptions")}


def _saved_purchase_stores(owner: str) -> set[str] | None:
    """None follows the table filter until first configured. An empty selection buys nothing."""
    with _parameter_db() as db:
        row = db.execute("SELECT stores FROM purchase_stores WHERE owner=?", (owner,)).fetchone()
    return set(json.loads(row[0])) if row else None


def _write_parameters(db, owner, values, feishu_enabled=None, purchase_stores=None):
    db.execute("INSERT INTO operation_parameters(owner,payload) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET payload=excluded.payload",
               (owner, json.dumps(values)))
    if purchase_stores is not None:
        db.execute("INSERT INTO purchase_stores(owner,stores) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET stores=excluded.stores",
                   (owner, json.dumps(sorted(purchase_stores))))
    if feishu_enabled is True:
        db.execute("INSERT OR IGNORE INTO feishu_subscriptions(owner) VALUES (?)", (owner,))
    elif feishu_enabled is False:
        db.execute("DELETE FROM feishu_subscriptions WHERE owner=?", (owner,))


def _operation_parameters(*, owner: str, values=None):
    """Persist account settings in the mounted data directory, outside code/images."""
    if not owner:
        raise ValueError("请先登录")
    with _parameter_db() as db:
        if values is not None:
            _write_parameters(db, owner, values)
        row = db.execute("SELECT payload FROM operation_parameters WHERE owner=?", (owner,)).fetchone()
    return {**OPERATION_PARAMETER_DEFAULTS, **(json.loads(row[0]) if row else {})}, bool(row)


def _sales_reference(generation, parameters):
    """A rolling window ending at the last complete day of the shared snapshot."""
    end = base._coerce_date(generation.get("sales_end"))
    start = base._coerce_date(generation.get("sales_start"))
    limit = generation.get("sales_reference_max_days") or generation.get("recent_days")
    if not limit and start and end:
        limit = (end - start).days + 1
    if not limit or not end:
        defaults = _settings()
        limit = limit or defaults["recent_days"]
        end = end or defaults["sales_end"]
    limit = int(limit)
    days = min(limit, parameters.get("sales_reference_days", limit))
    return {"days": days, "max_days": limit, "end": end.isoformat(),
            "start": (end - timedelta(days=days - 1)).isoformat()}


def _current_sales_reference(parameters):
    shared = get_shared_today_snapshot()
    generation = load_snapshot_cached(shared, copy_payload=False).get("generation", {}) if shared else {}
    return _sales_reference(generation, parameters)


def _validate_operation_parameters(raw):
    if not isinstance(raw, dict) or set(raw) - {"sales_reference_days"} != set(OPERATION_PARAMETER_DEFAULTS):
        raise ValueError("请提供完整的运营参数")
    values = {}
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("参数必须为数字")
        if key == "low_margin_threshold":
            if not 0 <= value <= 1:
                raise ValueError("低毛利率阈值必须在0%到100%之间")
        elif not 1 <= value <= 365 or int(value) != value:
            raise ValueError("天数必须为1到365之间的整数")
        values[key] = float(value) if key == "low_margin_threshold" else int(value)
    return values


def _quantity_calculation_context(owner, settings, rows, generation):
    """Reuse a snapshot's algorithm inputs across target changes and service restarts."""
    import sqlite3
    from contextlib import closing
    import smart_replenishment
    shared = get_shared_today_snapshot()
    if generation.get("shared_revision") and shared is not None:
        source = load_snapshot_cached(shared, copy_payload=False)
        if source.get("generation", {}).get("shared_revision") == generation["shared_revision"]:
            context = source.get("calculation_context")
            if context is not None:
                return _decode_calculation_context(context)
    basis = {
        "version": 1,
        "generated_at": generation.get("generated_at"),
        "window": {key: settings[key] for key in ("as_of_date", "sales_start", "sales_end", "recent_days", "sales_source")},
        "rows": [[value for index, value in enumerate(row["values"]) if index not in (13, 14)] for row in rows],
    }
    fingerprint = hashlib.sha256(json.dumps(basis, ensure_ascii=False, default=str, sort_keys=True).encode()).hexdigest()
    with closing(sqlite3.connect(get_output_dir(create=True) / "operation_context.sqlite3", timeout=15)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS calculation_context (owner TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL)")
        cached = db.execute("SELECT payload FROM calculation_context WHERE owner=? AND fingerprint=?", (owner, fingerprint)).fetchone()
        if cached:
            context = json.loads(cached[0])
            for sku, history in context.get("history", {}).items():
                context["history"][sku] = [(base._coerce_date(day), qty) for day, qty in history]
            for key in ("ocean", "clearance"):
                context[key] = set(context.get(key) or [])
            return context
        context = smart_replenishment.build_context(settings, rows, query_executor=base.sf_db, restrict_skus=True, strict_queries=True)
        encoded = dict(context, ocean=sorted(context.get("ocean") or []), clearance=sorted(context.get("clearance") or []))
        db.execute("INSERT INTO calculation_context(owner,fingerprint,payload) VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE SET fingerprint=excluded.fingerprint,payload=excluded.payload", (owner, fingerprint, json.dumps(encoded, ensure_ascii=False, default=str)))
        db.commit()
    return context


def _decode_calculation_context(encoded, skus=None):
    # Sales history contains scalar dates/quantities; rebuild it directly, not
    # via a deepcopy that would immediately be replaced. Other inputs stay private.
    context = copy.deepcopy({key: value for key, value in encoded.items() if key not in ("history", "sites")})
    context["sites"] = {sku: [dict(site) for site in sites]
                        for sku, sites in encoded.get("sites", {}).items() if skus is None or sku in skus}
    parse_date = lru_cache(maxsize=4096)(base._coerce_date)
    context["history"] = {sku: [(parse_date(day), qty) for day, qty in history]
                          for sku, history in encoded.get("history", {}).items() if skus is None or sku in skus}
    for key in ("ocean", "clearance"):
        context[key] = set(context.get(key) or [])
    return context


def _apply_sales_reference(main, context, settings, generation, values, access):
    reference = _sales_reference(generation, values)
    days = reference["days"]
    if days == reference["max_days"]:
        if generation.pop("sales_reference_max_days", None):
            # Restore only the original sales cells. Keep edits such as notes, AB groups and shipments.
            path = get_shared_today_snapshot()
            source = load_snapshot_cached(path, copy_payload=False) if path else {}
            original = source.get("generation", {})
            if not original or original.get("shared_revision") != generation.get("shared_revision"):
                raise base.DailyReplenishmentError("快照已变化，请重新加载页面")
            shared = source["sheets"][base.SHEET_NAME]
            indexes = _scoped_main_row_indexes(source, access)
            main["columns"][7] = shared["columns"][7]
            for row, index in zip(main["rows"], indexes, strict=True):
                raw = shared["rows"][index]
                if raw[1:4] != row[1:4]:
                    raise base.DailyReplenishmentError("商品已变化，请重新加载页面")
                row[7:9], row[10:13] = raw[7:9], raw[10:13]
            generation.update(sales_start=reference["start"], sales_header=main["columns"][7], recent_days=days)
            settings.update(sales_start=date.fromisoformat(reference["start"]), sales_header=main["columns"][7], recent_days=days)
        return
    start, end = date.fromisoformat(reference["start"]), date.fromisoformat(reference["end"])
    dates = [start + timedelta(days=i) for i in range(days)]
    header = f"{start.month}.{start.day}-{end.month}.{end.day}销量"
    settings.update(sales_start=start, sales_end=end, recent_days=days, sales_header=header)
    generation.update(sales_start=reference["start"], sales_end=reference["end"], recent_days=days,
                      sales_header=header, sales_reference_max_days=reference["max_days"])
    main["columns"][7] = header
    context["window_days"] = days
    histories = context["history"]
    latest = context.setdefault("latest_sales", {})
    for row in main["rows"]:
        sku = str(row[3] or "").strip()
        by_day = dict(histories.get(sku, []))
        history = [(day, by_day.get(day, 0)) for day in dates]
        histories[sku] = history
        latest[sku] = history[-1][1]
        row[7] = base._compact_number(sum(qty for _, qty in history))
        daily = row[8] = base._daily_average(row[7], base._coerce_date(row[15]), settings)
        supply = base._compact_number(row[4]) + base._compact_number(row[6])
        row[10] = base._available_days(row[5], daily, zero_stock_is_zero=True)
        row[11] = base._available_days(row[4], daily)
        row[12] = base._available_days(supply, daily)
        row[14] = base._available_days(supply + base._compact_number(row[13]), daily)
        for site in context["sites"].get(sku, []):
            sales = site.get("sales_by_day")
            if sales is None or len(sales) < days or site.get("fba_units") is None:
                raise base.DailyReplenishmentError("今日快照缺少分站逐日销量，请先刷新一次补货数据再调整参考日期")
            rate = sum(sales[:days]) / days
            site["fba_sales"] = round(rate, 4)
            site["fba_days"] = round(site["fba_units"] / rate, 2) if rate > 0 else 999


def _recalculate_personal_quantities(user_name, owner, values, access, *, source_payload=None):
    """Recalculate quantities from the existing stock/sales snapshot only."""
    import smart_replenishment
    if source_payload is None:
        snapshot, _ = _resolve_snapshot_for_user(user_name, access=access)
        if snapshot is None:
            return None
        source_payload = load_snapshot_cached(snapshot, copy_payload=False)
    payload = _scope_snapshot_payload(source_payload, access, share_cells=True)
    main = payload.get("sheets", {}).get(base.SHEET_NAME)
    if main is None:
        return None
    # Only the main sheet's scalar values and order comments change in place.
    # The low-margin sheet gets a replacement list. All other cells are read-only.
    main["rows"] = [list(row) for row in main["rows"]]
    main["comments"] = {index: dict(notes) for index, notes in main["comments"].items()}
    settings = _settings(overrides=values)
    generation = payload.setdefault("generation", {})
    for key in ("as_of_date", "sales_start", "sales_end"):
        parsed = base._coerce_date(generation.get(key))
        if parsed:
            settings[key] = parsed
    for key in ("recent_days", "sales_source"):
        if generation.get(key) is not None:
            settings[key] = generation[key]
    rows = [{"values": row} for row in main.get("rows", [])]
    previous_cells = [(row["values"][13], row["values"][14], main.get("comments", {}).get(str(index), {}).get("13", "")) for index, row in enumerate(rows)]
    params = {key: settings[key] for key in ("target_a", "target_b", "target_c", "sea_target_a", "sea_target_b", "sea_target_c")}
    encoded_context = source_payload.get("calculation_context")
    skus = {str(row["values"][3] or "").strip() for row in rows}
    context = (_decode_calculation_context(encoded_context, skus) if encoded_context is not None
               else _quantity_calculation_context(owner, settings, rows, generation))
    _apply_sales_reference(main, context, settings, generation, values, access)
    suggestions = smart_replenishment.attach_suggestions(settings, rows, query_executor=base.sf_db, params=params, context=context)
    comments = main.setdefault("comments", {})
    for index, row in enumerate(rows):
        suggestion = suggestions.get(str(row["values"][3] or "").strip())
        if suggestion:
            cell = comments.setdefault(str(index), {})
            previous = str(cell.get("13") or "").split("智能补货建议：", 1)[0].rstrip()
            note = smart_replenishment.order_comment(suggestion)
            cell["13"] = f"{previous}\n\n{note}" if previous else note
    payload, _ = _apply_synced_quantities(payload, recalculated=True)
    main = payload["sheets"][base.SHEET_NAME]
    payload["_quantity_updates"] = [{"index": index, "sku": str(row[3] or "").strip(), "store": row[1],
                                      "quantity": row[13], "after_days": row[14], "comment": comments.get(str(index), {}).get("13", "")}
                                     for index, row in enumerate(main.get("rows") or [])
                                     if previous_cells[index] != (row[13], row[14], comments.get(str(index), {}).get("13", ""))]
    payload.setdefault("generation", {}).update(operation_owner=owner, operation_parameters=values,
                                                operation_scope=_access_scope_key(access))
    basis = source_payload.get("low_margin_basis")
    if basis is None and generation.get("shared_revision"):
        shared = get_shared_today_snapshot()
        source = load_snapshot_cached(shared, copy_payload=False) if shared else {}
        if source.get("generation", {}).get("shared_revision") == generation["shared_revision"]:
            basis = source.get("low_margin_basis")
    if basis is not None and "低毛利率" in payload["sheets"]:
        payload["sheets"]["低毛利率"]["rows"] = _personal_low_margin_rows(basis, settings, access)
    return payload


@daily_replenishment_operation_bp.route("/api/ai/daily-replenishment-operation/parameters", methods=("GET", "PUT"))
@require_permission(PERMISSION_NAME)
def operation_parameters():
    owner = _parameter_owner()
    if not owner:
        return jsonify(success=False, message="请先登录"), 401
    values = None
    enabled = None
    purchase_stores = None
    if request.method == "PUT":
        try:
            raw = request.get_json(silent=True)
            if isinstance(raw, dict):
                raw = raw.copy()
                if "feishu_enabled" in raw:
                    enabled = raw.pop("feishu_enabled")
                    if not isinstance(enabled, bool):
                        raise ValueError("飞书补货提醒开关无效")
                if "purchase_stores" in raw:
                    stores = raw.pop("purchase_stores")
                    if not isinstance(stores, list) or any(not isinstance(s, str) or not s.strip() for s in stores):
                        raise ValueError("采购店铺须为店铺编号列表")
                    purchase_stores = {s.strip() for s in stores}
            values = _validate_operation_parameters(raw)
        except (ValueError, OverflowError) as exc:
            return jsonify(success=False, message=str(exc)), 400
    updated = None
    updates = None
    if values is not None:
        try:
            with _refresh_lock:
                user_name = _current_user_name()
                _, access = scoped_query_executor(user_name)
                if purchase_stores is not None and not purchase_stores.issubset(access["write_stores"]):
                    return jsonify(success=False, message="采购店铺中包含无写权限的店铺，请刷新后重新选择"), 403
                if enabled and not access.get("write_stores"):
                    return jsonify(success=False, message="只有具备店铺写权限的运营可以开启飞书补货提醒"), 403
                previous, _ = _operation_parameters(owner=owner)
                reference = _current_sales_reference(previous)
                # Older clients omit this field. An explicit full window follows the shared default.
                days = values.get("sales_reference_days", reference["days"])
                if days > reference["max_days"]:
                    return jsonify(success=False, message=f"日均销量参考天数须在 1 到 {reference['max_days']} 天之间"), 400
                if days == reference["max_days"]:
                    values.pop("sales_reference_days", None)
                else:
                    values["sales_reference_days"] = days
                was_enabled = owner in subscribed_owners()
                reminder_changed = enabled is not None and enabled != was_enabled
                # Store preferences never affect the calculation or reset manual quantities.
                if previous != values or (purchase_stores is None and not reminder_changed):
                    updated = _recalculate_personal_quantities(user_name, owner, values, access)
                if updated is not None:
                    updates = updated.pop("_quantity_updates", [])
                with _parameter_db() as db:
                    _write_parameters(db, owner, values, enabled, purchase_stores)
                    if updated is not None:
                        snapshot = _parameter_snapshot_path(owner)
                        save_json_snapshot(snapshot, updated)
                parameters, saved = values, True
                if updated is not None:
                    meta = _snapshot_payload(snapshot, user_name=user_name)
                    meta["download_available"] = True
                    _attach_client_cache_meta(meta, snapshot, user_name, access)
                    updated.update(success=True, snapshot=meta, stores=sorted(access["read_stores"]))
        except base.DailyReplenishmentError as exc:
            return jsonify(success=False, message=str(exc)), 409
        except Exception:
            current_app.logger.exception("Failed to apply personal replenishment parameters")
            return jsonify(success=False, message="重算订货量失败，参数未应用，请重试"), 500
    else:
        parameters, saved = _operation_parameters(owner=owner)
        access = get_store_permissions(_current_user_name())
    writable = access["write_stores"]
    selected = _saved_purchase_stores(owner)
    subscribed = owner in subscribed_owners()
    from .replenishment_dispatch import notification_hint, schedule_notifications
    if subscribed and values is not None and (not was_enabled or previous != values):
        schedule_notifications(only_owner=owner)
    response = jsonify(success=True, parameters=parameters, saved=saved, feishu_enabled=subscribed,
                       sales_reference=_current_sales_reference(parameters),
                       write_stores=sorted(writable),
                       purchase_stores=sorted(selected & writable) if selected is not None else None,
                       feishu_hint=notification_hint(),
                       recalculated=updated is not None,
                       quantity_updates=updates, snapshot=updated.get("snapshot") if updated else None,
                       generation=updated.get("generation") if updated else None,
                       low_margin_sheet=updated.get("sheets", {}).get("低毛利率") if updated else None)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _local_test_target():
    """Legacy loopback simulation cards only. Never grants access to real purchases."""
    if (_parameter_owner() != "dev_admin_user_001" or not is_local_superadmin()
            or getattr(g, "permission_debug_state", None) or session.get("permission_debug_user_open_id")):
        return None
    store, _, name = os.getenv("REPLENISHMENT_FEISHU_LOCAL_TEST", "").partition(":")
    if re.fullmatch("[1-9][0-9]{0,8}", store) and name.strip():
        return store, name.strip()
    return None


def _is_test_reviewer():
    """Check the authenticated account, never a simulated identity or a display name alone."""
    owner = _parameter_owner()
    if (not owner.startswith("ou_") or is_local_superadmin() or session.get("local_dev_identity_override")
            or getattr(g, "permission_debug_state", None)
            or any(session.get(k) for k in ("permission_debug_user_open_id", "permission_debug_user_name",
                                            "permission_debug_departments"))
            or (session.get("feishu_open_id") and session["feishu_open_id"] != owner)):
        return False
    from .replenishment_dispatch import account
    try:
        return _current_user_name() == FEISHU_TEST_REVIEWER and account(FEISHU_TEST_REVIEWER)[0] == owner
    except Exception:
        current_app.logger.warning("无法核实手动补货卡操作人，已关闭入口", exc_info=True)
        return False


def _test_stores():
    if not _is_test_reviewer():
        return []
    from .replenishment_review import assignments
    try:
        writable = get_store_permissions(FEISHU_TEST_REVIEWER, allow_local_admin=False)["write_stores"]
        roster = assignments()
        return sorted((s for s in writable if re.fullmatch(r"[1-9][0-9]{0,8}", s)
                       and len(roster.get(s, ())) == 1), key=int)
    except Exception:
        current_app.logger.exception("加载手动补货卡店铺失败")
        return []


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/feishu-test")
@require_permission(PERMISSION_NAME)
def send_feishu_test():
    from .replenishment_dispatch import send_test
    if not _is_test_reviewer():
        return jsonify(success=False, message="当前账号无权发送手动补货卡"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"store"} or not re.fullmatch("[1-9][0-9]{0,8}", str(data["store"])):
        return jsonify(success=False, message="请选择一家有写权限的店铺"), 400
    store = str(data["store"])
    try:
        result = send_test(store, _parameter_owner())
    except PermissionError as exc:
        return jsonify(success=False, message=str(exc)), 403
    except base.DailyReplenishmentError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception("发送飞书补货测试卡时出现异常")
        return jsonify(success=False, message="未能确认发送结果，请先核对飞书消息"), 502
    targets = result.get("targets")
    target_text = (f"本次目标为 A 类 {targets['A']} 天、B 类 {targets['B']} 天、C 类 {targets['C']} 天。"
                   if targets else "")
    return jsonify(success=True, **result,
                   message=f"已发送给{FEISHU_TEST_REVIEWER}，{store} 号店共 {result['count']} 项、{result['quantity']:,} 件。"
                           f"{target_text}确认同步后才会创建真实采购计划。")


def _settings(source: Path | None = None, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = base.get_generation_settings(source)
    settings.update({key: OPERATION_PARAMETER_DEFAULTS[key] for key in ("target_a", "target_b", "target_c")})
    listing_days, recent_days, threshold = 60, 30, 0.1
    if source and source.is_file():
        try:
            workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
            try:
                if "低毛利率" in workbook.sheetnames:
                    sheet = workbook["低毛利率"]
                    listing_days = int(sheet["B1"].value or listing_days)
                    recent_days = int(sheet["B2"].value or recent_days)
                    threshold = float(sheet["B3"].value or threshold)
            finally:
                workbook.close()
        except Exception:
            pass
    settings.update(
        low_margin_listing_days=listing_days,
        low_margin_recent_days=recent_days,
        low_margin_threshold=threshold,
    )
    if overrides:
        for key in ("low_margin_listing_days", "low_margin_recent_days", "low_margin_threshold", "target_a", "target_b", "target_c"):
            if key in overrides and overrides[key] is not None:
                settings[key] = overrides[key]
    for category in ("a", "b", "c"):
        settings[f"sea_target_{category}"] = settings[f"target_{category}"]
    return settings


def _trend_window(settings: dict[str, Any]) -> tuple[date, date]:
    """走势区间：优先用前端传来的快照区间，缺省回退到当前生成参数。"""
    start = settings["sales_start"]
    end = settings["sales_end"]
    raw_start = str(request.args.get("start") or "").strip()
    raw_end = str(request.args.get("end") or "").strip()
    if raw_start and raw_end:
        try:
            start = date.fromisoformat(raw_start)
            end = date.fromisoformat(raw_end)
        except ValueError as exc:
            raise base.DailyReplenishmentError("日期参数应形如 YYYY-MM-DD") from exc
        if start > end:
            start, end = end, start
    span = (end - start).days + 1
    if span < 1 or span > 45:
        raise base.DailyReplenishmentError("走势区间需在 1 到 45 天之间")
    if end > date.today():
        raise base.DailyReplenishmentError("走势区间的结束日期不能晚于今天")
    return start, end


def generate_operation_dataset(source: Path | None = None, *, query_executor=base.sf_db, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = _settings(source, overrides)
    main = base.generate_database_dataset(settings, query_executor=query_executor)
    notes = query_executor(
        "/* daily_replenishment:clearance_notes */\n"
        "SELECT SKU,BeiZhu FROM dbo.ChanPinBeiZhu "
        "WHERE YorN='Y' AND (BeiZhu LIKE N'清货登记：%' OR BeiZhu LIKE N'运营备注：%') ORDER BY RiQi"
    ) or []
    by_sku: dict[str, list[str]] = {}
    for sku, note in notes:
        by_sku.setdefault(str(sku).strip(), []).append(str(note))
    for row in main.get("rows") or []:
        values = row["values"]
        for note in by_sku.get(str(values[3]).strip(), []):
            if note not in str(values[17] or ""):
                values[17] = "\n".join(filter(None, [values[17], note]))
    related = base.generate_button_sheets(settings, query_executor=query_executor)
    skus = {str(row["values"][3] or "").strip() for row in main.get("rows") or [] if len(row.get("values") or []) > 3}
    related[SALES_TREND_SHEET] = _sales_trend_snapshot_sheet(settings, skus, query_executor=query_executor)
    recommendations = _normalize_sea_shipping_rows(query_executor(_sea_shipping_recommendation_sql()) or [])
    related[SEA_RECOMMENDATION_SHEET] = {
        "columns": ["SKU", "日均销量"],
        "rows": [[item["sku"], item["avg_daily_sales"]] for item in recommendations],
        "purpose": "每日快照生成时计算的推荐海运",
    }
    return {
        "main": main,
        "sheets": related,
        "generation": dict(main.get("generation") or {}),
    }


def _shared_calculation_inputs(payload, settings, *, query_executor):
    """Freeze algorithm inputs once so all accounts use the same data version."""
    import smart_replenishment
    rows = [{"values": row} for row in payload["sheets"][base.SHEET_NAME]["rows"]]
    context = smart_replenishment.build_context(settings, rows, query_executor=query_executor, strict_queries=True)
    encoded = dict(context, ocean=sorted(context.get("ocean") or []), clearance=sorted(context.get("clearance") or []))
    payload["calculation_context"] = json.loads(json.dumps(encoded, ensure_ascii=False, default=str))
    cutoff = (settings["as_of_date"] - timedelta(days=365)).isoformat()
    basis = query_executor(f"""/* daily_replenishment_operation:low_margin_basis */
SELECT m.SKU,CONVERT(date,m.RiQi),SUM(m.XiaoShouE),SUM(m.MaoLiRun),SUM(m.MaoLiLvFenMu),s.FirstSale
  FROM v_MaoLiLv m
  JOIN (SELECT SKU,MIN(RiQi) AS FirstSale FROM GuangGao WHERE ShuLiang>0 GROUP BY SKU) s ON s.SKU=m.SKU
 WHERE m.RiQi>='{cutoff}' AND m.XiaoShouE<>0
 GROUP BY m.SKU,CONVERT(date,m.RiQi),s.FirstSale
 ORDER BY m.SKU,CONVERT(date,m.RiQi)""") or []
    payload["low_margin_basis"] = [[base._json_value(value) for value in row] for row in basis]


def _personal_low_margin_rows(basis, settings, access):
    today = settings["as_of_date"]
    listing_days = settings["low_margin_listing_days"]
    recent_days = settings["low_margin_recent_days"]
    threshold = settings["low_margin_threshold"]
    visible_skus = {str(sku).strip() for sku in access.get("visible_skus") or []}
    sales_cutoff = today - timedelta(days=recent_days)
    listing_cutoff = today - timedelta(days=listing_days)
    # A full year's shared basis repeats the same dates across many SKUs.
    # Parse each date once per calculation, after excluding inaccessible rows.
    parse_date = lru_cache(maxsize=4096)(base._coerce_date)
    totals = {}
    for sku, day, revenue, margin, denominator, first_sale in basis:
        sku = str(sku or "").strip()
        if sku not in visible_skus:
            continue
        day = parse_date(day)
        if day is None or day < sales_cutoff:
            continue
        first_sale = parse_date(first_sale)
        if first_sale is None or first_sale > listing_cutoff:
            continue
        current = totals.setdefault(sku, [0.0, 0.0, 0.0])
        for index, value in enumerate((revenue, margin, denominator)):
            current[index] += base._as_number(value) or 0.0
    result = []
    for sku, (revenue, margin, denominator) in sorted(totals.items()):
        ratio = margin / (denominator + 0.0001)
        if ratio <= threshold:
            result.append([sku, revenue, margin, ratio,
                           f"上架>{listing_days}天，近{recent_days}天毛利率<={threshold}"])
    return result


def save_operation_workbook(dataset: dict[str, Any], destination: Path) -> Path:
    if destination.suffix.lower() == ".json":
        save_json_snapshot(destination, _sheet_payload(dataset))
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    base._save_dataset_workbook(dataset["main"], destination)
    workbook = load_workbook(destination)
    try:
        for name in SNAPSHOT_SHEET_ORDER:
            if name == base.SHEET_NAME:
                continue
            if name in workbook.sheetnames:
                del workbook[name]
            sheet_data = dataset["sheets"].get(name)
            if not sheet_data:
                continue
            sheet = workbook.create_sheet(name)
            columns = list(sheet_data.get("columns") or [])
            rows = [list(row) for row in sheet_data.get("rows") or []]
            for column_index, value in enumerate(columns, 1):
                base._write_literal(sheet.cell(1, column_index), value)
            for row_index, values in enumerate(rows, 2):
                for column_index, value in enumerate(values, 1):
                    base._write_literal(sheet.cell(row_index, column_index), value)
            base._style_worksheet(sheet, len(rows) + 1, len(columns))
            if name in (SEA_RECOMMENDATION_SHEET, SALES_TREND_SHEET):
                sheet.sheet_state = "hidden"

        ordered = [workbook[name] for name in SNAPSHOT_SHEET_ORDER if name in workbook.sheetnames]
        remaining = [sheet for sheet in workbook.worksheets if sheet.title not in SNAPSHOT_SHEET_ORDER]
        workbook._sheets = ordered + remaining
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".xlsx", delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            workbook.save(temp_path)
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)
    finally:
        workbook.close()
    return destination


def _sheet_payload(dataset: dict[str, Any]) -> dict[str, Any]:
    main = base.serialize_dataset(dataset["main"])
    sheets = {
        name: {
            "columns": list(sheet.get("columns") or []),
            "rows": [[base._json_value(value) for value in row] for row in sheet.get("rows") or []],
            "purpose": str(sheet.get("purpose") or ""),
        }
        for name, sheet in dataset["sheets"].items()
    }
    sheets[base.SHEET_NAME] = {
        "columns": main["columns"],
        "rows": [row["values"] for row in main["rows"]],
        "header_comments": dict(main.get("header_comments") or {}),
        "comments": {
            str(index): dict(row.get("comments") or {})
            for index, row in enumerate(main["rows"])
            if row.get("comments")
        },
        "styles": {
            str(index): dict(row.get("styles") or {})
            for index, row in enumerate(main["rows"])
            if row.get("styles")
        },
        "purpose": "原运营版按钮生成的日常补货主表",
    }
    return {"sheets": sheets, "generation": main.get("generation") or {}}


def load_snapshot(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".json":
        with path.open(encoding="utf-8") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict) or not isinstance(payload.get("sheets"), dict):
            raise base.DailyReplenishmentError("快照格式无效")
        return payload
    main_dataset = base.load_daily_replenishment(path)
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        sheets: dict[str, Any] = {}
        for name in SNAPSHOT_SHEET_ORDER:
            if name not in workbook.sheetnames:
                continue
            sheet = workbook[name]
            values = list(sheet.iter_rows(values_only=True))
            if name == base.SHEET_NAME:
                serialized = base.serialize_dataset(main_dataset)
                sheets[name] = {
                    "columns": list(serialized.get("columns") or []),
                    "rows": [list(row.get("values") or []) for row in serialized.get("rows") or []],
                    "header_comments": dict(serialized.get("header_comments") or {}),
                    "comments": {
                        str(index): dict(row.get("comments") or {})
                        for index, row in enumerate(serialized.get("rows") or [])
                        if row.get("comments")
                    },
                    "styles": {
                        str(index): dict(row.get("styles") or {})
                        for index, row in enumerate(serialized.get("rows") or [])
                        if row.get("styles")
                    },
                    "purpose": "智能补货中心-亚马逊快照",
                }
            else:
                sheets[name] = {
                    "columns": [str(value or "") for value in (values[0] if values else [])],
                    "rows": [[base._json_value(value) for value in row] for row in values[1:] if any(value not in (None, "") for value in row)],
                    "header_comments": {},
                    "comments": {},
                    "styles": {},
                    "purpose": "智能补货中心-亚马逊快照",
                }
        generation: dict[str, Any] = {}
        if "_生成信息" in workbook.sheetnames:
            for key, value in workbook["_生成信息"].iter_rows(max_col=2, values_only=True):
                if key not in (None, ""):
                    generation[str(key)] = base._json_value(value)
        return {"sheets": sheets, "generation": generation}
    finally:
        workbook.close()


@lru_cache(maxsize=128)
def _snapshot_load_lock(cache_key: str):
    return Lock()


def load_snapshot_cached(path: Path, *, copy_payload: bool = True) -> dict[str, Any]:
    """Coalesce concurrent cold reads of the same snapshot, without blocking other accounts."""
    cache_key = str(path.resolve())
    with _snapshot_load_lock(cache_key):
        modified = path.stat().st_mtime_ns
        with _snapshot_cache_lock:
            cached = _snapshot_cache.get(cache_key)
        if cached and cached[0] == modified:
            payload = cached[1]
        else:
            payload = load_snapshot(path)
            # An atomic refresh may have published a newer file during parsing.
            if path.stat().st_mtime_ns == modified:
                with _snapshot_cache_lock:
                    _snapshot_cache[cache_key] = (modified, payload)
    # All shared references are read-only. Never hold a cache lock during a deep copy.
    return copy.deepcopy(payload) if copy_payload else payload


def cache_snapshot_payload(path: Path, payload: dict[str, Any], *, copy_payload: bool = True) -> None:
    cache_key = str(path.resolve())
    modified = path.stat().st_mtime_ns
    # A sheet update may reuse immutable data from the existing cache. Callers
    # retaining mutable payloads keep the defensive copy used by all other saves.
    snapshot = {"sheets": payload.get("sheets") or {},
                "generation": payload.get("generation") or {},
                **{key: payload[key] for key in _SNAPSHOT_INPUTS if key in payload}}
    cache_value = copy.deepcopy(snapshot) if copy_payload else snapshot
    with _snapshot_cache_lock:
        _snapshot_cache[cache_key] = (modified, cache_value)


def _snapshot_payload(path: Path | None = None, *, user_name: str = "") -> dict[str, Any]:
    snapshot = path or _resolve_snapshot_for_user(user_name)[0]
    if snapshot is None:
        return {"available": False, "date": date.today().isoformat()}
    stat = snapshot.stat()
    return {
        "available": True,
        "date": date.today().isoformat(),
        "name": snapshot.name,
        "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "size_mb": round(stat.st_size / 1024 / 1024, 2),
    }


def _access_scope_key(access: dict[str, Any]) -> str:
    stores = "\x1f".join(sorted(_normalized_store(value) for value in access.get("read_stores") or set()))
    skus = "\x1f".join(sorted(str(value or "").strip() for value in access.get("visible_skus") or set()))
    return hashlib.sha256(f"{stores}|{skus}".encode("utf-8")).hexdigest()[:16]


def _client_cache_prefix(owner: str) -> str:
    return f"daily-replenishment-operation:v4:{_snapshot_owner_key(owner)}:"


def _attach_client_cache_meta(
    meta: dict[str, Any],
    path: Path | None,
    user_name: str,
    access: dict[str, Any],
    *,
    owner: str | None = None,
) -> dict[str, Any]:
    """Bind browser cache data to the user, permission scope, and snapshot version."""
    if path is None or not path.is_file():
        return meta
    scope_hash = _access_scope_key(access)
    owner = owner or (_parameter_owner() if has_request_context() else user_name)
    prefix = _client_cache_prefix(owner)
    meta["client_cache_prefix"] = prefix
    meta["client_cache_key"] = f"{prefix}{path.stat().st_mtime_ns}:{scope_hash}"
    return meta


@daily_replenishment_operation_bp.route("/ai/replenishment-sidebar", methods=["GET", "POST"])
@require_permission(PERMISSION_NAME)
def replenishment_sidebar():
    from .replenishment_sidebar import sidebar_view
    response = current_app.make_response(sidebar_view())
    response.headers["Cache-Control"] = "no-store"
    return response


@daily_replenishment_operation_bp.get("/ai/daily-replenishment-operation")
@require_permission(PERMISSION_NAME)
def page():
    # Shared portal/favorite links choose a department default. Explicit platform
    # switches and embedded views must keep the platform the user selected.
    started = perf_counter()
    if (request.args.get('embedded') != '1' and request.args.get('platform') != 'amazon'
            and default_replenishment_platform(permission_manager) == 'tiktok'):
        response = redirect(url_for('daily_replenishment_tiktok.page'))
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers["Server-Timing"] = f"platform;dur={(perf_counter() - started) * 1000:.1f}"
        return response
    routed = perf_counter()
    user_name = _current_user_name()
    # Only the toolbar needs store rights. Leave SKU lookup, synchronization
    # and any personal rebuild to /data, even on a browser cache hit.
    access = get_store_permissions(user_name)
    test_stores = _test_stores() if access["can_write"] else []
    authorized = perf_counter()
    response = current_app.make_response(
        render_template(
            "运营部/daily_replenishment_operation.html",
            snapshot={"pending": True, "client_cache_prefix": _client_cache_prefix(_parameter_owner())},
            initial_data=None,
            operator_stores=sorted(access["read_stores"]),
            test_stores=test_stores,
            can_write=bool(access["can_write"]),
            platform_workspace=request.args.get("embedded") != "1",
        )
    )
    response.headers["Server-Timing"] = (
        f"platform;dur={(routed - started) * 1000:.1f}, stores;dur={(authorized - routed) * 1000:.1f}"
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/refresh")
@require_permission(PERMISSION_NAME)
def refresh():
    try:
        user_name = _current_user_name()
        _, access = scoped_query_executor(user_name)
        if not access["can_write"]:
            return jsonify({"success": False, "message": "当前用户在 DianQuanXian 中只有阅读权限，不能生成或刷新"}), 403
        stores = set(access["read_stores"])
        uploaded = request.files.get("file")
        overrides, _ = _operation_parameters(owner=_parameter_owner())
        for form_key, setting_key, caster in (
            ("targetDaysA", "target_a", int),
            ("targetDaysB", "target_b", int),
            ("targetDaysC", "target_c", int),
            ("listingDays", "low_margin_listing_days", int),
            ("recentDays", "low_margin_recent_days", int),
            ("marginThreshold", "low_margin_threshold", float),
        ):
            raw = (request.form.get(form_key) or "").strip()
            if raw:
                try:
                    overrides[setting_key] = caster(raw)
                    if setting_key in {"target_a", "target_b", "target_c"} and not 1 <= overrides[setting_key] <= 365:
                        return jsonify({"success": False, "message": "ABC类目标天数必须为1到365之间的整数"}), 400
                except ValueError:
                    return jsonify({"success": False, "message": "参数格式不正确"}), 400
        overrides = _validate_operation_parameters(overrides)
        owner = _parameter_owner()
        personal_snapshot = _parameter_snapshot_path(owner)
        source = None
        if uploaded and getattr(uploaded, "filename", ""):
            source = base.save_uploaded_workbook(uploaded)
        else:
            source = base.resolve_source_path()
        job_id = uuid.uuid4().hex
        app = current_app._get_current_object()
        with _refresh_jobs_lock:
            _refresh_jobs[job_id] = {"status": "queued", "user": user_name, "owner": owner}

        def run_job():
            try:
                # 后台线程没有请求上下文，必须自己压入应用上下文，
                # 否则 get_generation_settings 等读取 current_app.config 的调用会抛
                # “Working outside of application context”。
                with app.app_context():
                    with _refresh_jobs_lock:
                        _refresh_jobs[job_id]["status"] = "running"
                    with _refresh_lock:
                        dataset = generate_operation_dataset(source, query_executor=base.sf_db, overrides=dict(OPERATION_PARAMETER_DEFAULTS))
                        shared_payload = _sheet_payload(dataset)
                        shared_payload.setdefault("generation", {})["shared_revision"] = job_id
                        _shared_calculation_inputs(shared_payload, _settings(source, OPERATION_PARAMETER_DEFAULTS), query_executor=base.sf_db)
                        shared_payload, _ = _apply_synced_quantities(shared_payload, recalculated=True)
                        payload = _recalculate_personal_quantities(user_name, owner, overrides, access, source_payload=shared_payload)
                        payload.pop("_quantity_updates", None)
                        save_json_snapshot(get_shared_snapshot_path(), shared_payload)
                        snapshot = personal_snapshot
                        save_json_snapshot(snapshot, payload)
                    snapshot_meta = _snapshot_payload(snapshot, user_name=user_name)
                    payload = _scope_snapshot_payload(payload, access)
                    snapshot_meta['download_available'] = True
                    _attach_client_cache_meta(snapshot_meta, snapshot, user_name, access, owner=owner)
                    payload.update(success=True, stores=sorted(stores), snapshot=snapshot_meta)
                    with _refresh_jobs_lock:
                        _refresh_jobs[job_id].update(status="completed", payload=payload)
                    from .replenishment_dispatch import schedule_notifications
                    schedule_notifications(revision=job_id)
            except Exception as exc:
                app.logger.exception("Failed to refresh daily replenishment operation")
                with _refresh_jobs_lock:
                    _refresh_jobs[job_id].update(status="failed", message=str(exc))

        _refresh_executor.submit(run_job)
        return jsonify({"success": True, "jobId": job_id, "status": "queued", "message": "刷新任务已在后台开始，切换页面不会中断"}), 202
    except (base.DailyReplenishmentError, ValueError, OverflowError) as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        current_app.logger.exception("Failed to refresh daily replenishment operation")
        return jsonify({"success": False, "message": f"智能补货中心-亚马逊刷新失败：{exc}"}), 500


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/refresh/<job_id>")
@require_permission(PERMISSION_NAME)
def refresh_status(job_id):
    with _refresh_jobs_lock:
        job = _refresh_jobs.get(job_id)
        if not job or job.get("owner") != _parameter_owner():
            return jsonify({"success": False, "message": "刷新任务不存在"}), 404
        result = dict(job)
    if result.get("status") == "completed":
        _, access = scoped_query_executor(_current_user_name())
        payload = _scope_snapshot_payload(result["payload"], access)
        payload['stores'] = sorted(access['read_stores'])
        return jsonify(payload)
    return jsonify({"success": result.get("status") != "failed", "status": result.get("status"), "message": result.get("message", "")})


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/sellfox-version")
@require_permission(PERMISSION_NAME)
def sellfox_quantity_version():
    """The browser checks just a watermark. All rows still pass through the scoped data endpoint."""
    with _parameter_db() as db:
        version = db.execute("SELECT MAX(version) FROM sellfox_quantities WHERE day=?",
                             (date.today().isoformat(),)).fetchone()[0] or 0
    response = jsonify(version=version)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/data")
@require_permission(PERMISSION_NAME)
def data():
    started = perf_counter()
    user_name = _current_user_name()
    execute, access = scoped_query_executor(user_name)
    stores = set(access["read_stores"])
    authorized = perf_counter()
    snapshot, _ = _resolve_snapshot_for_user(user_name, access=access)
    timing = (f"scope;dur={(authorized - started) * 1000:.1f}, "
              f"snapshot;dur={(perf_counter() - authorized) * 1000:.1f}")
    if snapshot is None:
        return jsonify({"success": False, "message": "今日的智能补货中心-亚马逊快照尚未生成"}), 404, {"Server-Timing": timing}
    snapshot_meta = _snapshot_payload(snapshot, user_name=user_name)
    snapshot_meta["download_available"] = True
    _attach_client_cache_meta(snapshot_meta, snapshot, user_name, access)
    expected_version = request.args.get("version")
    if expected_version and expected_version != snapshot_meta.get("client_cache_key"):
        return jsonify(success=False, message="快照或店铺权限已变化，请重新加载页面", code="snapshot_changed"), 409
    selected_sheet = request.args.get("sheet")
    if selected_sheet and selected_sheet not in SNAPSHOT_SHEET_ORDER:
        return jsonify(success=False, message="未知工作表"), 400
    # Honor the browser's cached main sheet only after rechecking the account,
    # current store/SKU scope and the synchronized personal snapshot version.
    initial = not selected_sheet and request.args.get("view") == "initial"
    cache_key = snapshot_meta.get("client_cache_key") if initial else None
    if cache_key and not request.if_none_match.star_tag and request.if_none_match.contains_weak(cache_key):
        response = current_app.response_class(status=304)
        response.set_etag(cache_key, weak=True)
        response.headers["Server-Timing"] = timing
        response.headers["Cache-Control"] = "private, no-store"
        return response
    source = load_snapshot_cached(snapshot, copy_payload=False)
    wanted = {selected_sheet} if selected_sheet else ({base.SHEET_NAME} if initial else None)
    payload = _scope_snapshot_payload(source, access, sheet_names=wanted, share_cells=True)
    if selected_sheet and selected_sheet not in payload["sheets"]:
        return jsonify(success=False, message="当前快照不包含此工作表"), 404
    base.load_fba_today_arrivals(payload["sheets"], query_executor=execute)
    payload["available_sheets"] = [name for name in SNAPSHOT_SHEET_ORDER if name in source.get("sheets", {})]
    payload.update(success=True, stores=sorted(stores), snapshot=snapshot_meta)
    response = jsonify(payload)
    if cache_key:
        response.set_etag(cache_key, weak=True)
    response.headers["Server-Timing"] = timing
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _sea_shipping_recommendation_sql() -> str:
    """返回近 30 个完整销售日的海运推荐查询。"""
    return f"""/* daily_replenishment:sea_shipping_recommendations */
SELECT sales.SKU,
       ROUND(SUM(ISNULL(sales.HeSuanXiaoLiang,0))/{SEA_SHIPPING_RECOMMENDATION_DAYS}.0,1) AS AvgDailySales
  FROM {PAID_SALES} sales
  LEFT JOIN HaiYunSKU ocean
    ON LTRIM(RTRIM(ocean.SKU))=LTRIM(RTRIM(sales.SKU))
   AND ocean.ZhengChang=N'Y'
 WHERE sales.RiQi>=CONVERT(date,DATEADD(day,-31,GETDATE()))
   AND sales.RiQi<CONVERT(date,DATEADD(day,-1,GETDATE()))
   AND ocean.SKU IS NULL
 GROUP BY sales.SKU
HAVING SUM(ISNULL(sales.HeSuanXiaoLiang,0))>{SEA_SHIPPING_RECOMMENDATION_DAYS * SEA_SHIPPING_RECOMMENDATION_MIN_AVG:g}
 ORDER BY AvgDailySales DESC,sales.SKU"""


def _normalize_sea_shipping_rows(rows: list[Any]) -> list[dict[str, Any]]:
    recommendations: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        sku = str(raw[0] or "").lstrip("@").strip()
        try:
            average = float(raw[1])
        except (TypeError, ValueError):
            continue
        if not sku or average <= SEA_SHIPPING_RECOMMENDATION_MIN_AVG:
            continue
        recommendations.append({"sku": sku, "avg_daily_sales": round(average, 1)})
    return recommendations


def _sales_trend_snapshot_sheet(settings: dict[str, Any], skus: set[str], *, query_executor=base.sf_db) -> dict[str, Any]:
    """One grouped query per refresh, with a complete zero-filled 15-day series."""
    end = base._coerce_date(settings.get("sales_end")) or date.today() - timedelta(days=2)
    start = end - timedelta(days=14)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(15)]
    wanted = sorted(sku for sku in skus if sku)
    table, column = SALES_SOURCES.get(settings.get("sales_source"), SALES_SOURCES["付款"])
    totals: dict[str, dict[str, float]] = {}
    if wanted:
        literals = ",".join(f"N'{escape_sql_literal(sku, escape_percent=False)}'" for sku in wanted)
        sql = f"""/* daily_replenishment:snapshot_sales_trend */
SELECT SKU,CONVERT(date,RiQi),SUM(CAST(ISNULL({column},0) AS FLOAT))
  FROM {table}
 WHERE SKU IN ({literals}) AND RiQi>='{start.isoformat()}' AND RiQi<DATEADD(day,1,'{end.isoformat()}')
 GROUP BY SKU,CONVERT(date,RiQi)"""
        for raw in query_executor(sql) or []:
            if not isinstance(raw, (list, tuple)) or len(raw) < 3:
                continue
            sku = str(raw[0] or "").strip()
            day = base._coerce_date(raw[1])
            if sku not in skus or day is None or not start <= day <= end:
                continue
            key = day.isoformat()
            values = totals.setdefault(sku, {})
            values[key] = values.get(key, 0) + (base._as_number(raw[2]) or 0)
    return {
        "columns": ["SKU", *dates],
        "rows": [[sku, *[int(round(totals.get(sku, {}).get(day, 0))) for day in dates]] for sku in wanted],
        "purpose": "截至快照销量截止日的近15天逐日销量",
    }


def _write_snapshot_sheet(path: Path, *, rows: list[list[Any]] | None = None, removed_skus: set[str] | None = None, sheet_name: str = SEA_RECOMMENDATION_SHEET, columns: list[str] | None = None) -> bool:
    """Update one hidden data sheet, preserving every other snapshot sheet.

    The caller holds _refresh_lock so a refresh cannot replace this update.
    """
    if path.suffix.lower() == ".json":
        source = load_snapshot_cached(path, copy_payload=False)
        sheets = dict(source["sheets"])
        if rows is None:
            if sheet_name not in sheets:
                return False
            existing = sheets[sheet_name].get("rows") or []
            rows = [row for row in existing if row and str(row[0] or "").lstrip("@").strip() not in (removed_skus or set())]
            if len(rows) == len(existing):
                return False
        sheets[sheet_name] = {"columns": list(columns or ["SKU", "日均销量"]),
                              "rows": [list(row) for row in rows]}
        # Only the replacement sheet is new; all other cached sheets remain
        # read-only, avoiding two deep copies of the full shared snapshot.
        save_json_snapshot(path, dict(source, sheets=sheets), copy_cache=False)
        return True
    workbook = load_workbook(path)
    temp_path = None
    try:
        if rows is None:
            if sheet_name not in workbook.sheetnames:
                return False
            existing = list(workbook[sheet_name].iter_rows(min_row=2, values_only=True))
            rows = [list(row) for row in existing if row and str(row[0] or "").lstrip("@").strip() not in (removed_skus or set())]
            if len(rows) == len(existing):
                return False
        if sheet_name in workbook.sheetnames:
            del workbook[sheet_name]
        sheet = workbook.create_sheet(sheet_name)
        for index, values in enumerate([columns or ["SKU", "日均销量"], *rows], 1):
            for column, value in enumerate(values, 1):
                base._write_literal(sheet.cell(index, column), value)
        sheet.sheet_state = "hidden"
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as tmp:
            temp_path = Path(tmp.name)
        workbook.save(temp_path)
        os.replace(temp_path, path)
        with _snapshot_cache_lock:
            _snapshot_cache.pop(str(path.resolve()), None)
        return True
    finally:
        workbook.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def populate_sea_recommendation_snapshot(path: Path, *, query_executor=base.sf_db) -> bool:
    """One-time migration for an existing daily snapshot; never called on page reads."""
    with _refresh_lock:
        if SEA_RECOMMENDATION_SHEET in load_snapshot_cached(path).get("sheets", {}):
            return False
        items = _normalize_sea_shipping_rows(query_executor(_sea_shipping_recommendation_sql()) or [])
        return _write_snapshot_sheet(path, rows=[[item["sku"], item["avg_daily_sales"]] for item in items])


def _sea_shipping_insert_sql(skus: list[str]) -> str:
    values = ",".join(
        f"(N'{escape_sql_literal(sku, escape_percent=False)}')"
        for sku in skus
    )
    return f"""INSERT INTO dbo.HaiYunSKU ([SKU],[ZhengChang],[TianJiaShiJian],[ShanChuShiJian])
SELECT candidates.SKU,N'Y',GETDATE(),NULL
  FROM (VALUES {values}) candidates(SKU)
 WHERE NOT EXISTS (
       SELECT 1
         FROM dbo.HaiYunSKU existing
        WHERE LTRIM(RTRIM(existing.SKU))=candidates.SKU
          AND existing.ZhengChang=N'Y'
 )"""


@daily_replenishment_operation_bp.route(
    "/api/ai/daily-replenishment-operation/sea-shipping-recommendations",
    methods=("GET", "POST"),
)
@require_permission(PERMISSION_NAME)
def sea_shipping_recommendations():
    user_name = _current_user_name()
    execute, access = scoped_query_executor(user_name)
    visible_skus = {
        str(value or "").lstrip("@").strip()
        for value in access.get("visible_skus") or set()
        if str(value or "").strip()
    }
    if request.method == "GET":
        try:
            snapshot, _ = _resolve_snapshot_for_user(user_name, access=access)
            payload = load_snapshot_cached(snapshot) if snapshot is not None else {}
            sheet = (payload.get("sheets") or {}).get(SEA_RECOMMENDATION_SHEET)
            recommendations = [
                item for item in _normalize_sea_shipping_rows((sheet or {}).get("rows") or [])
                if item["sku"] in visible_skus
            ]
            return jsonify(
                success=True,
                items=recommendations,
                snapshot_ready=sheet is not None,
                days=SEA_SHIPPING_RECOMMENDATION_DAYS,
                threshold=SEA_SHIPPING_RECOMMENDATION_MIN_AVG,
            )
        except Exception as exc:
            current_app.logger.exception("Failed to load sea shipping recommendations")
            return jsonify({"success": False, "message": f"读取海运推荐失败：{exc}"}), 500

    if not access.get("can_write"):
        return jsonify({"success": False, "message": "当前用户没有写入海运计划的权限"}), 403
    body = request.get_json(silent=True) or {}
    raw_skus = body.get("skus") if isinstance(body, dict) else None
    if not isinstance(raw_skus, list):
        return jsonify({"success": False, "message": "请选择要加入海运计划的 SKU"}), 400
    selected: list[str] = []
    seen: set[str] = set()
    for raw in raw_skus:
        sku = str(raw or "").lstrip("@").strip()
        if sku and sku not in seen:
            selected.append(sku)
            seen.add(sku)
    if not selected:
        return jsonify({"success": False, "message": "请选择要加入海运计划的 SKU"}), 400
    if len(selected) > 500:
        return jsonify({"success": False, "message": "一次最多加入 500 个 SKU"}), 400
    if any(sku not in visible_skus for sku in selected):
        return jsonify({"success": False, "message": "所选 SKU 不在当前店铺权限范围内"}), 403
    try:
        with _refresh_lock:
            active_rows = execute(
                "/* daily_replenishment:sea_shipping_active */\n"
                "SELECT SKU FROM dbo.HaiYunSKU WHERE ZhengChang=N'Y'"
            )
            active = {
                str(row[0] if isinstance(row, (list, tuple)) else row or "").lstrip("@").strip()
                for row in active_rows or []
            }
            to_insert = [sku for sku in selected if sku not in active]
            if to_insert:
                dui_db(_sea_shipping_insert_sql(to_insert))
            paths = {get_shared_today_snapshot(), get_today_snapshot(user_name=user_name)}
            for snapshot in paths:
                if snapshot is not None:
                    _write_snapshot_sheet(snapshot, removed_skus=set(selected))
        return jsonify(
            success=True,
            added=len(to_insert),
            skipped=len(selected) - len(to_insert),
            skus=to_insert,
        )
    except Exception as exc:
        current_app.logger.exception("Failed to add sea shipping recommendations")
        return jsonify({"success": False, "message": f"加入海运计划失败：{exc}"}), 500


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/sales-trend")
@require_permission(PERMISSION_NAME)
def sales_trend():
    """返回 SKU 在快照销量区间内的逐日销量：单 SKU 供抽屉，多 SKU 供行内迷你走势。"""
    raw_skus = str(request.args.get("skus") or "").strip()
    raw_sku = str(request.args.get("sku") or "").strip()
    if raw_skus:
        wanted = [item.strip() for item in raw_skus.split(",") if item.strip()]
    elif raw_sku:
        wanted = [raw_sku]
    else:
        return jsonify({"success": False, "message": "缺少 SKU 参数"}), 400
    if len(wanted) > 200:
        return jsonify({"success": False, "message": "一次最多查询 200 个 SKU"}), 400
    user_name = _current_user_name()
    execute, access = scoped_query_executor(user_name)
    visible = access.get("visible_skus") or set()
    allowed = [sku for sku in wanted if sku in visible]
    if not allowed:
        return jsonify({"success": False, "message": "该 SKU 不在当前账号的店铺权限范围内"}), 403
    try:
        settings = _settings()
        start, end = _trend_window(settings)
    except base.DailyReplenishmentError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    table, column = SALES_SOURCES[settings["sales_source"]]
    in_list = ",".join(f"'{escape_sql_literal(sku, escape_percent=False)}'" for sku in allowed)
    sql = f"""/* daily_replenishment:sales_trend */
SELECT SKU,RiQi,SUM(CAST(ISNULL({column},0) AS FLOAT))
  FROM {table}
 WHERE SKU IN ({in_list})
   AND RiQi BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'
 GROUP BY SKU,RiQi
 ORDER BY SKU,RiQi"""
    try:
        rows = execute(sql) or []
    except Exception as exc:
        return jsonify({"success": False, "message": f"读取逐日销量失败：{exc}"}), 500

    by_sku: dict[str, dict[str, int]] = {}
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) < 3:
            continue
        sku = str(raw[0] or "").strip()
        day = base._coerce_date(raw[1])
        if not sku or day is None:
            continue
        by_sku.setdefault(sku, {})[day.isoformat()] = int(round(base._as_number(raw[2]) or 0))

    dates = []
    cursor = start
    while cursor <= end:
        dates.append(cursor.isoformat())
        cursor += timedelta(days=1)

    def series_for(sku: str) -> list[dict[str, Any]]:
        day_map = by_sku.get(sku, {})
        return [{"date": key, "qty": day_map.get(key, 0)} for key in dates]

    if raw_skus:
        series = {sku: series_for(sku) for sku in wanted}
        return jsonify(
            {
                "success": True,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "series": series,
                "source": settings["sales_source"],
            }
        )

    sku = wanted[0]
    days = series_for(sku)
    total = sum(item["qty"] for item in days)
    return jsonify(
        {
            "success": True,
            "sku": sku,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": days,
            "sum": total,
            "avg": round(total / len(days), 1) if days else 0,
            "source": settings["sales_source"],
        }
    )


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/clearance")
@require_permission(PERMISSION_NAME)
def register_clearance():
    user_name = _current_user_name()
    _, access = scoped_query_executor(user_name)
    body = request.get_json(silent=True)
    sku = str(body.get("sku") or "").strip() if isinstance(body, dict) else ""
    if not sku:
        return jsonify(success=False, message="请选择要标记清货的 SKU"), 400
    if not user_name or not access.get("can_write"):
        return jsonify(success=False, message="当前用户没有登记清货的权限"), 403
    try:
        with _refresh_lock:
            snapshot, is_shared = _resolve_snapshot_for_user(user_name, access=access)
            if snapshot is None:
                return jsonify(success=False, message="请先生成今日快照"), 404
            payload = load_snapshot(snapshot)
            main = payload["sheets"][base.SHEET_NAME]
            columns = main["columns"]
            sku_col, store_col = columns.index("SKU"), columns.index("店铺")
            matching = [row for row in main["rows"] if str(row[sku_col] or "").strip() == sku]
            if not any(_normalized_store(row[store_col]) in access.get("write_stores", set()) for row in matching):
                return jsonify(success=False, message="该 SKU 不在当前可写店铺范围内"), 403
            stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
            note = f"清货登记：{stamp}，登记人：{user_name}"
            # 清货状态和审计备注在同一事务内保存；重复点击保留首次登记记录。
            dui_db("""SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF NOT EXISTS (SELECT 1 FROM dbo.QingHuo WITH (UPDLOCK,HOLDLOCK) WHERE SKU=%s)
BEGIN
    INSERT INTO dbo.QingHuo (SKU,BeiZhu,TianJiaRiQi) VALUES (%s,%s,%s);
END;
IF NOT EXISTS (SELECT 1 FROM dbo.ChanPinBeiZhu WITH (UPDLOCK,HOLDLOCK)
               WHERE SKU=%s AND YorN='Y' AND BeiZhu LIKE N'清货登记：%%')
BEGIN
    INSERT INTO dbo.ChanPinBeiZhu (SKU,RiQi,BeiZhu,TianJiaRen,YorN)
    VALUES (%s,%s,%s,%s,'Y');
END;
COMMIT TRANSACTION;""", params=(sku, sku, note, stamp, sku, sku, stamp, note, user_name))
            # 读取数据库中的首次登记，避免重复请求改写登记时间。
            records = base.sf_db(
                "SELECT TOP 1 BeiZhu FROM dbo.ChanPinBeiZhu WHERE SKU=N'"
                + escape_sql_literal(sku) + "' AND YorN='Y' AND BeiZhu LIKE N'清货登记：%' ORDER BY RiQi"
            ) or []
            if records:
                note = str(records[0][0])
            if is_shared:
                own = get_snapshot_path(user_name=user_name)
                own.parent.mkdir(parents=True, exist_ok=True)
                _copy_snapshot(snapshot, own)
                snapshot = own
            for index, row in enumerate(main["rows"]):
                if str(row[sku_col] or "").strip() != sku:
                    continue
                remark_col = columns.index("备注")
                previous = str(row[remark_col] or "")
                if note not in previous:
                    row[remark_col] = "\n".join(filter(None, [previous, note]))
                order_col = columns.index("订货量")
                row[order_col] = 0
                main.setdefault("comments", {}).setdefault(str(index), {})[str(order_col)] = "智能补货建议：0 件（清货产品，不下单）\n" + note
                styles = main.setdefault("styles", {}).setdefault(str(index), {})
                for column in range(17):
                    tokens = list(styles.get(str(column), []))
                    if "mark-clearance" not in tokens:
                        tokens.append("mark-clearance")
                    styles[str(column)] = tokens
            snapshot = snapshot.with_suffix(".json")
            save_json_snapshot(snapshot, payload)
            updated = payload
            result = _scope_snapshot_payload(updated, access)
            cache_snapshot_payload(snapshot, updated)
            meta = _snapshot_payload(snapshot, user_name=user_name)
            _attach_client_cache_meta(meta, snapshot, user_name, access)
            result.update(snapshot=meta, stores=sorted(access["read_stores"]))
        result.update(success=True, message="已标记清货", note=note)
        return jsonify(result)
    except Exception as exc:
        current_app.logger.exception("Failed to register clearance")
        return jsonify(success=False, message=f"登记清货失败：{exc}"), 500


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/notes")
@require_permission(PERMISSION_NAME)
def add_note():
    user_name = _current_user_name()
    _, access = scoped_query_executor(user_name)
    if not user_name or not access.get("can_write"):
        return jsonify(success=False, message="当前用户没有添加备注的权限"), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(success=False, message="请输入 SKU 和备注"), 400
    sku, note = str(body.get("sku") or "").strip(), str(body.get("note") or "").strip()
    if not sku or not note or len(note) > 1000:
        return jsonify(success=False, message="请选择 SKU 并输入 1–1000 字的备注"), 400
    try:
        with _refresh_lock:
            snapshot, is_shared = _resolve_snapshot_for_user(user_name, access=access)
            if snapshot is None:
                return jsonify(success=False, message="请先生成今日快照"), 404
            payload = load_snapshot(snapshot)
            main = payload["sheets"][base.SHEET_NAME]
            columns = main["columns"]
            sku_col, store_col, remark_col = (columns.index(name) for name in ("SKU", "店铺", "备注"))
            matching = [i for i, row in enumerate(main["rows"])
                        if str(row[sku_col] or "").strip() == sku]
            if not any(_normalized_store(main["rows"][i][store_col]) in access.get("write_stores", set()) for i in matching):
                return jsonify(success=False, message="该 SKU 不在当前可写店铺范围内"), 403
            stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
            dui_db("INSERT INTO dbo.ChanPinBeiZhu (SKU,RiQi,BeiZhu,TianJiaRen,YorN) VALUES (%s,%s,%s,%s,'Y')",
                   params=(sku, stamp, f"运营备注：{note}（{user_name} · {stamp}）", user_name))
            if is_shared:
                own = get_snapshot_path(user_name=user_name)
                own.parent.mkdir(parents=True, exist_ok=True)
                _copy_snapshot(snapshot, own)
                snapshot = own
            for index in matching:
                previous = str(main["rows"][index][remark_col] or "")
                entry = f"运营备注：{note}（{user_name} · {stamp}）"
                main["rows"][index][remark_col] = "\n".join(filter(None, [previous, entry]))
            snapshot = snapshot.with_suffix(".json")
            save_json_snapshot(snapshot, payload)
            updated = payload
            cache_snapshot_payload(snapshot, updated)
            result = _scope_snapshot_payload(updated, access)
            meta = _snapshot_payload(snapshot, user_name=user_name)
            _attach_client_cache_meta(meta, snapshot, user_name, access)
            result.update(snapshot=meta, stores=sorted(access["read_stores"]), success=True, message="备注已保存")
        return jsonify(result)
    except Exception:
        current_app.logger.exception("Failed to add replenishment note")
        return jsonify(success=False, message="保存备注失败，请稍后重试"), 500


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/ab-product")
@require_permission(PERMISSION_NAME)
def set_ab_product():
    user_name = _current_user_name()
    _, access = scoped_query_executor(user_name)
    if not user_name or not access.get("can_write"):
        return jsonify(success=False, message="当前用户没有设置 AB 品的权限"), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(success=False, message="请输入 SKU、分组号和款号"), 400
    sku = str(body.get("sku") or "").strip()
    group, kind = body.get("group"), body.get("type")
    if (not sku or type(group) is not int or not 1 <= group <= 2147483647
            or type(kind) is not int or kind not in (1, 2)):
        return jsonify(success=False, message="分组号必须为正整数，款号须为 A 品（1）或 B 品（2）"), 400
    try:
        with _refresh_lock:
            snapshot, is_shared = _resolve_snapshot_for_user(user_name, access=access)
            if snapshot is None:
                return jsonify(success=False, message="请先生成今日快照"), 404
            payload = load_snapshot(snapshot)
            main = payload["sheets"][base.SHEET_NAME]
            columns = main["columns"]
            sku_col, store_col, ab_col = (columns.index(name) for name in ("SKU", "店铺", "AB品"))
            matching = [i for i, row in enumerate(main["rows"])
                        if str(row[sku_col] or "").strip() == sku]
            if not any(_normalized_store(main["rows"][i][store_col]) in access.get("write_stores", set()) for i in matching):
                return jsonify(success=False, message="该 SKU 不在当前可写店铺范围内"), 403
            dui_db("""SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF EXISTS (SELECT 1 FROM dbo.ABPin WITH (UPDLOCK,HOLDLOCK) WHERE SKU=%s AND FenZu=%s)
    UPDATE dbo.ABPin SET XuHao=%s WHERE SKU=%s AND FenZu=%s;
ELSE
    INSERT INTO dbo.ABPin (SKU,FenZu,XuHao) VALUES (%s,%s,%s);
COMMIT TRANSACTION;""", params=(sku, group, kind, sku, group, sku, group, kind))
            records = base.sf_db(
                "SELECT MIN(CONVERT(NVARCHAR(10),FenZu)+'-'+CONVERT(NVARCHAR(10),XuHao)) FROM dbo.ABPin WHERE SKU=N'"
                + escape_sql_literal(sku) + "'"
            ) or []
            ab_value = str(records[0][0]) if records and records[0][0] else f"{group}-{kind}"
            if is_shared:
                own = get_snapshot_path(user_name=user_name)
                own.parent.mkdir(parents=True, exist_ok=True)
                _copy_snapshot(snapshot, own)
                snapshot = own
            for index in matching:
                main["rows"][index][ab_col] = ab_value
            snapshot = snapshot.with_suffix(".json")
            save_json_snapshot(snapshot, payload)
            updated = payload
            cache_snapshot_payload(snapshot, updated)
            result = _scope_snapshot_payload(updated, access)
            meta = _snapshot_payload(snapshot, user_name=user_name)
            _attach_client_cache_meta(meta, snapshot, user_name, access)
            result.update(snapshot=meta, stores=sorted(access["read_stores"]), success=True, message="AB 品已保存；请生成 / 刷新快照以应用补货规则")
        return jsonify(result)
    except Exception:
        current_app.logger.exception("Failed to set replenishment AB product")
        return jsonify(success=False, message="保存 AB 品失败，请稍后重试"), 500


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/order-quantities")
@require_permission(PERMISSION_NAME)
def update_order_quantities():
    """Save edited 订货量 values back to the current operator snapshot."""
    try:
        user_name = _current_user_name()
        _, access = scoped_query_executor(user_name)
        if not access["can_write"]:
            return jsonify({"success": False, "message": "当前用户只有阅读权限，不能修改订货量"}), 403
        body = request.get_json(silent=True) or {}
        changes = body.get("changes") if isinstance(body, dict) else None
        if not isinstance(changes, list):
            return jsonify({"success": False, "message": "订货量修改明细格式不正确"}), 400
        snapshot, is_shared = _resolve_snapshot_for_user(user_name, access=access)
        if snapshot is None:
            return jsonify({"success": False, "message": "今日快照尚未生成，请先生成 / 刷新"}), 404
        with _refresh_lock:
            if is_shared:
                own_snapshot = get_snapshot_path(user_name=user_name)
                own_snapshot.parent.mkdir(parents=True, exist_ok=True)
                _copy_snapshot(snapshot, own_snapshot)
                snapshot = own_snapshot
            _save_snapshot_quantity_changes(snapshot, access, changes)
            payload = _scope_snapshot_payload(load_snapshot_cached(snapshot, copy_payload=False), access)
        snapshot_meta = _snapshot_payload(snapshot, user_name=user_name)
        _attach_client_cache_meta(snapshot_meta, snapshot, user_name, access)
        payload.update(success=True, stores=sorted(access["read_stores"]), snapshot=snapshot_meta)
        return jsonify(payload)
    except base.DailyReplenishmentError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        current_app.logger.exception("Failed to update daily replenishment order quantities")
        return jsonify({"success": False, "message": f"保存订货量失败：{exc}"}), 500


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/download")
@require_permission(PERMISSION_NAME)
def download():
    user_name = _current_user_name()
    execute, access = scoped_query_executor(user_name)
    snapshot, _ = _resolve_snapshot_for_user(user_name, access=access)
    if snapshot is None:
        return jsonify({"success": False, "message": "今日快照尚未生成"}), 404
    from io import BytesIO
    from openpyxl import Workbook
    payload = _scope_snapshot_payload(load_snapshot_cached(snapshot, copy_payload=False), access)
    base.load_fba_today_arrivals(payload["sheets"], query_executor=execute)
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, sheet in (payload.get('sheets') or {}).items():
        ws = workbook.create_sheet(name)
        for column, value in enumerate(sheet.get('columns') or [], 1):
            base._write_literal(ws.cell(1, column), value)
        for index, row in enumerate(sheet.get('rows') or [], 2):
            for column, value in enumerate(row, 1):
                base._write_literal(ws.cell(index, column), value)
        base._style_worksheet(ws, len(sheet.get('rows') or []) + 1, len(sheet.get('columns') or []))
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    stream.seek(0)
    return send_file(stream, as_attachment=True, download_name=snapshot.with_suffix(".xlsx").name,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', max_age=0)


# ---------------------------------------------------------------- 采购计划导入模板
# 复刻 Excel【日常补货】页「生成采购计划」按钮的口径：
#   订货量 > 10 的行 -> *SKU（有【下单SKU】就用它，否则原 SKU）
#   *计划采购量 = 订货量；商品备注 = "成品SKU：原 SKU" +（需下单里该 SKU 的备注）
#   店铺与采购方分别取快照里的店铺和运营负责人，采购仓库固定为青岛仓。
PURCHASE_PLAN_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "templates" / "import_purchase_plan_template.xlsx"
PURCHASE_PLAN_HEADERS = (
    "临时单号",
    "*SKU",
    "店铺",
    "FNSKU",
    "专属类型",
    "*采购仓库",
    "供应商",
    "采购方",
    "*计划采购量",
    "采购员",
    "预计到货时间",
    "商品备注",
    "创建时间",
    "单据备注",
)
PURCHASE_PLAN_WAREHOUSE = "青岛仓"
PURCHASE_PLAN_MIN_QTY = 10


def _purchase_plan_item_details(sheet_payload: dict[str, Any]) -> list[dict[str, Any]]:
    """从快照中挑出订货量大于阈值的行，并保留店铺及负责人。"""
    columns = [str(value or "").strip() for value in sheet_payload.get("columns") or []]
    try:
        sku_index = columns.index("SKU")
        qty_index = columns.index("订货量")
    except ValueError as exc:
        raise base.DailyReplenishmentError("快照缺少“SKU”或“订货量”列，无法生成采购计划") from exc
    operator_index = columns.index("运营") if "运营" in columns else None
    store_index = columns.index("店铺") if "店铺" in columns else None
    items: list[dict[str, Any]] = []
    for row_index, row in enumerate(sheet_payload.get("rows") or []):
        if not isinstance(row, (list, tuple)) or len(row) <= max(sku_index, qty_index):
            continue
        source_sku = str(row[sku_index] or "").strip()
        quantity = base._as_number(row[qty_index])
        if not source_sku or quantity is None or quantity <= PURCHASE_PLAN_MIN_QTY:
            continue
        operator = ""
        if operator_index is not None and operator_index < len(row):
            operator = str(row[operator_index] or "").strip()
        store = ""
        if store_index is not None and store_index < len(row):
            store = str(row[store_index] or "").strip()
        items.append({
            "row_index": row_index,
            "source_sku": source_sku,
            "quantity": int(round(quantity)),
            "store": store,
            "purchaser": operator,
        })
    return items


def _purchase_plan_items(sheet_payload: dict[str, Any]) -> list[tuple[str, int]]:
    """从日常补货快照中挑出”订货量 > 10”的 (原 SKU, 订货量)。"""
    return [
        (item["source_sku"], item["quantity"])
        for item in _purchase_plan_item_details(sheet_payload)
    ]


def _purchase_plan_sku_map(skus: set[str]) -> dict[str, str]:
    """读取 XiaDanSKU 的「SKU -> 下单SKU」映射，等价于 Excel 手工修正过的【下单SKU】列。"""
    if not skus:
        return {}
    literals = ",".join(f"N'{escape_sql_literal(sku, escape_percent=False)}'" for sku in sorted(skus))
    try:
        rows = base.sf_db(
            "/* daily_replenishment_operation:purchase_plan_sku_map */\n"
            "SELECT SKU,XiaDanSKU FROM dbo.XiaDanSKU "
            f"WHERE SKU IN ({literals})"
        ) or []
    except Exception:
        current_app.logger.warning("读取 XiaDanSKU 映射失败，采购计划将直接使用原 SKU", exc_info=True)
        return {}
    mapping: dict[str, str] = {}
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        sku = str(raw[0] or "").strip()
        target = str(raw[1] or "").strip()
        if sku and target:
            mapping[sku] = target
    return mapping


def _purchase_plan_notes(skus: set[str]) -> dict[str, str]:
    """读取今天【需下单】的备注（MeiTianXiaDan.BeiZhu），等价于 Excel 的 VLOOKUP(需下单!E:J,6)。"""
    if not skus:
        return {}
    literals = ",".join(f"N'{escape_sql_literal(sku, escape_percent=False)}'" for sku in sorted(skus))
    today = date.today().isoformat()
    try:
        rows = base.sf_db(
            "/* daily_replenishment_operation:purchase_plan_notes */\n"
            "SELECT SKU,BeiZhu FROM dbo.MeiTianXiaDan "
            f"WHERE RiQi='{today}' AND SKU IN ({literals})"
        ) or []
    except Exception:
        current_app.logger.warning("读取需下单备注失败，采购计划备注只保留成品SKU", exc_info=True)
        return {}
    notes: dict[str, str] = {}
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        sku = str(raw[0] or "").strip()
        note = str(raw[1] or "").strip()
        if sku and note:
            notes.setdefault(sku, note)
    return notes


def _purchase_plan_rows_from_items(items: list[dict[str, Any]]) -> list[list[Any]]:
    """根据确认后的采购明细拼出模板 Sheet1 的 14 列数据行。"""
    if not items:
        return []
    source_skus = {item["source_sku"] for item in items}
    sku_map = _purchase_plan_sku_map(source_skus)
    chosen_skus = {(sku_map.get(sku) or sku) for sku in source_skus}
    notes = _purchase_plan_notes(chosen_skus)
    rows: list[list[Any]] = []
    for item in items:
        source_sku = item["source_sku"]
        quantity = item["quantity"]
        sku = sku_map.get(source_sku) or source_sku
        remark = f"成品SKU：{source_sku}"
        note = notes.get(sku)
        if note:
            remark = f"{remark} {note}"
        rows.append([
            "",                       # 临时单号
            sku,                      # *SKU
            item["store"],           # 店铺
            "",                       # FNSKU
            "",                       # 专属类型
            PURCHASE_PLAN_WAREHOUSE,  # *采购仓库
            "",                       # 供应商
            item["purchaser"],       # 采购方
            quantity,                 # *计划采购量
            "",                       # 采购员
            "",                       # 预计到货时间
            remark,                   # 商品备注
            "",                       # 创建时间
            "",                       # 单据备注
        ])
    return rows


def _purchase_plan_rows(sheet_payload: dict[str, Any]) -> list[list[Any]]:
    """拼出模板 Sheet1 的 14 列数据行。"""
    return _purchase_plan_rows_from_items(_purchase_plan_item_details(sheet_payload))


def _purchase_plan_confirmed_rows(
    sheet_payload: dict[str, Any], confirmations: list[dict[str, Any]]
) -> list[list[Any]]:
    """根据明细确认弹窗里的行号和数量生成最终导出行。"""
    return _purchase_plan_rows_from_items(_purchase_plan_confirmed_items(sheet_payload, confirmations))


def _purchase_plan_confirmed_items(
    sheet_payload: dict[str, Any], confirmations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """保留快照中的原始 SKU 和店铺，先校验明细，再查询下单 SKU。"""
    candidates = {
        item["row_index"]: item
        for item in _purchase_plan_item_details(sheet_payload)
    }
    if not confirmations:
        raise base.DailyReplenishmentError("请至少选择一条采购明细")
    items: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw in confirmations:
        if not isinstance(raw, dict):
            raise base.DailyReplenishmentError("采购明细格式不正确")
        try:
            row_index = int(raw.get("index"))
        except (TypeError, ValueError) as exc:
            raise base.DailyReplenishmentError("采购明细缺少有效行号") from exc
        if row_index in seen or row_index not in candidates:
            raise base.DailyReplenishmentError("采购明细已变化，请刷新后重新确认")
        item = dict(candidates[row_index])
        identity = {"sku": item["source_sku"], "store": item["store"], "operator": item["purchaser"]}
        if any(key in raw and str(raw[key] or "").strip() != value for key, value in identity.items()):
            raise base.DailyReplenishmentError("采购明细已变化，请刷新后重新确认")
        item["quantity"] = _coerce_order_quantity(raw.get("quantity"), allow_zero=False)
        items.append(item)
        seen.add(row_index)
    return items


def _purchase_plan_inline_string_cell(reference: str, value: Any, style: str = "") -> str:
    text = xml_escape(str(value or ""))
    style_attr = f' s="{style}"' if style else ""
    return f'<c r="{reference}"{style_attr} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _purchase_plan_template_row(row_number: int, values: list[Any]) -> str:
    columns = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    cells: list[str] = []
    for index, value in enumerate(values, start=1):
        if value in (None, ""):
            continue
        reference = f"{columns[index - 1]}{row_number}"
        if index == 2:
            cells.append(_purchase_plan_inline_string_cell(reference, value, "6"))
        elif index == 6:
            cells.append(_purchase_plan_inline_string_cell(reference, value, "7"))
        elif index == 9:
            cells.append(f'<c r="{reference}"><v>{int(value)}</v></c>')
        else:
            cells.append(_purchase_plan_inline_string_cell(reference, value))
    # Keep the template's yyyy-mm-dd formatting on the creation-time column.
    cells.append(f'<c r="M{row_number}" s="2"/>')
    return (
        f'<row r="{row_number}" spans="1:14" ht="18.75" customHeight="1">'
        + "".join(cells)
        + "</row>"
    )


def _write_purchase_plan_template(rows: list[list[Any]], destination: Path) -> None:
    """Fill the provided XLSX template while preserving its hidden lists and formatting."""
    if not PURCHASE_PLAN_TEMPLATE_PATH.is_file():
        raise base.DailyReplenishmentError(
            f"采购计划模板不存在：{PURCHASE_PLAN_TEMPLATE_PATH.name}"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_destination = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    row_count = max(67, len(rows) + 1)
    if not rows:
        body_rows = "".join(
            _purchase_plan_template_row(row_number, [""] * len(PURCHASE_PLAN_HEADERS))
            for row_number in range(2, row_count + 1)
        )
    else:
        body_rows = "".join(
            _purchase_plan_template_row(row_number, values)
            for row_number, values in enumerate(rows, start=2)
        )
    try:
        with zipfile.ZipFile(PURCHASE_PLAN_TEMPLATE_PATH, "r") as source_zip, zipfile.ZipFile(
            temp_destination, "w", compression=zipfile.ZIP_DEFLATED
        ) as target_zip:
            for entry in source_zip.infolist():
                data = source_zip.read(entry.filename)
                if entry.filename == "xl/worksheets/sheet1.xml":
                    xml = data.decode("utf-8")
                    header_match = re.search(r'<row r="1".*?</row>', xml, flags=re.DOTALL)
                    if header_match is None:
                        raise base.DailyReplenishmentError("采购计划模板缺少表头行")
                    sheet_data = f"<sheetData>{header_match.group(0)}{body_rows}</sheetData>"
                    xml = re.sub(r'<dimension ref="A1:N\d+"/>', f'<dimension ref="A1:N{row_count}"/>', xml, count=1)
                    xml = re.sub(r"<sheetData>.*?</sheetData>", sheet_data, xml, count=1, flags=re.DOTALL)
                    data = xml.encode("utf-8")
                target_zip.writestr(entry, data)
        os.replace(temp_destination, destination)
    finally:
        temp_destination.unlink(missing_ok=True)


def _sellfox_purchase_payload(rows: list[list[Any]], user_name: str) -> dict[str, Any]:
    items = []
    for row in rows:
        quantity = _coerce_order_quantity(row[8], allow_zero=False)
        if quantity > 2147483647:
            raise base.DailyReplenishmentError("采购数量超过赛狐接口允许的范围")
        # Local store numbers identify several marketplaces, not a unique Sellfox shop.
        # Keep the source store in the remark rather than sending an invalid shopName.
        note = "；".join(filter(None, [str(row[11] or ""), f"店铺编号：{row[2]}" if row[2] else "", f"运营：{row[7]}" if row[7] else ""]))
        item = {"sku": str(row[1]), "planNum": quantity, "note": note}
        items.append(item)
    items.sort(key=lambda item: (item["sku"], item["note"], item.get("partyAName", ""), item["planNum"]))
    return {"warehouseName": PURCHASE_PLAN_WAREHOUSE, "userName": user_name,
            "operationType": 0, "isExpediting": 0, "items": items,
            "note": f"智能补货中心 · {user_name}"}


def _publish_sellfox_quantities(day, sources, rows, snapshot, is_shared, user_name):
    """Commit the daily values first so a failed file update can recover on the next read."""
    quantities = {}
    for source, row in zip(sources, rows, strict=True):
        sku = str(source).strip()
        quantities[sku] = quantities.get(sku, 0) + int(row[8])
    with _refresh_lock:
        with _parameter_db() as db:
            db.executemany("INSERT OR REPLACE INTO sellfox_quantities(day,sku,quantity) VALUES(?,?,?)",
                           [(day, sku, qty) for sku, qty in quantities.items()])
        if day != date.today().isoformat():
            return
        shared = get_shared_snapshot_path()
        paths = {snapshot}
        if current := get_shared_today_snapshot():
            paths.add(current)
        for folder in shared.parent.parent.iterdir():
            if not re.fullmatch(r"account_[0-9a-f]{24}|[0-9a-f]{20}", folder.name) or folder.is_symlink():
                continue
            path = _existing_snapshot(folder / shared.name)
            if path:
                paths.add(path)
        failures = 0
        for path in paths:
            try:
                _catch_up_synced_quantities(path)
            except Exception:
                current_app.logger.exception("回写赛狐数量失败，将在读取时重试")
                failures += 1
        if is_shared:
            own = get_snapshot_path(user_name=user_name)
            own.parent.mkdir(parents=True, exist_ok=True)
            _copy_snapshot(snapshot, own)
        if failures:
            raise RuntimeError(f"{failures} 份补货快照未完成更新")


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/purchase-plan/create")
@require_permission(PERMISSION_NAME)
def create_sellfox_purchase_plan():
    return create_confirmed_plan(_current_user_name(), _parameter_owner(), request.get_json(silent=True))


def create_confirmed_plan(user_name, owner, body, *, daily_plan=None):
    """Shared by the permission-checked website and the verified Feishu card recipient."""
    started = perf_counter()
    operator, snapshot_owner = user_name, owner
    manual = daily_plan and daily_plan.get("manual_reviewer")
    if manual:
        # The reviewer is the creator. Store assignment, row scope and sales window belong to the operator.
        from .replenishment_dispatch import account
        if (user_name != FEISHU_TEST_REVIEWER or manual != owner or account(user_name)[0] != owner
                or daily_plan["store"] not in get_store_permissions(user_name, allow_local_admin=False)["write_stores"]):
            return jsonify(success=False, message="手动补货卡确认人或店铺权限已变化"), 403
        operator = daily_plan["operator"]
        snapshot_owner = account(operator)[0]
        _, access = scoped_query_executor(operator, allow_local_admin=False)
    else:
        _, access = scoped_query_executor(user_name)
    if not user_name or not access.get("can_write"):
        return jsonify(success=False, message="当前用户没有创建采购计划的权限"), 403
    confirmations = body.get("items") if isinstance(body, dict) else None
    if not isinstance(confirmations, list) or not confirmations:
        return jsonify(success=False, message="请先选择采购明细"), 400
    request_id = body.get("request_id")
    if request_id is not None:
        try:
            request_id = str(uuid.UUID(request_id)) if isinstance(request_id, str) else None
            if request_id is None:
                raise ValueError("invalid request_id")
        except ValueError:
            return jsonify(success=False, message="采购确认标识无效，请重新打开采购确认窗口"), 400
    try:
        prepared = perf_counter()
        with _refresh_lock:
            locked = perf_counter()
            day = date.today().isoformat()
            snapshot, is_shared = _resolve_snapshot_for_user(operator, access=access, owner=snapshot_owner)
            if snapshot is None:
                return jsonify(success=False, message="请先生成今日快照"), 404
            if manual and daily_plan.get("reviewer_targets"):
                # Rebuild the exact manual calculation for version and SKU checks. Never write
                # the reviewer's targets or suggestions into the operator's personal snapshot.
                from .replenishment_review import main_snapshot
                payload = main_snapshot(operator, access, snapshot_owner, target_owner=owner)
            else:
                payload = _scope_snapshot_payload(load_snapshot_cached(snapshot, copy_payload=False), access,
                                                  sheet_names={base.SHEET_NAME})
            main = (payload.get("sheets") or {}).get(base.SHEET_NAME) or {}
            if daily_plan is not None:
                from .replenishment_review import validate_confirmation
                request_id = validate_confirmation(daily_plan, confirmations, payload, operator, access)
            items = _purchase_plan_confirmed_items(main, confirmations)
            stores = {item["store"] for item in items}
            if not stores.issubset(access.get("write_stores", set())):
                return jsonify(success=False, message="所选商品含无写入权限的店铺"), 403
            # Feishu cards have their own verified store assignment.
            if daily_plan is None:
                purchase_stores = _saved_purchase_stores(owner)
                if purchase_stores is not None and not stores.issubset(purchase_stores):
                    return jsonify(success=False, message="明细包含未勾选的采购店铺，请刷新页面后重新确认"), 409
            rows = _purchase_plan_rows_from_items(items)
            api_payload = _sellfox_purchase_payload(rows, user_name)
        validated = perf_counter()
        ledger = get_output_dir(create=True) / "_采购计划" / "sellfox_requests.sqlite"
        sources = [item["source_sku"] for item in items]
        with purchase_audit.trace(module="亚马逊补货", action="赛狐创建采购计划",
                                 user_id=owner, user_name=user_name,
                                 items=purchase_audit.template_items(rows, sources),
                                 queue_dir=get_output_dir(create=True) / "_留痕补偿", snapshot=snapshot.name) as audit:
            audited = perf_counter()
            # Replaying the same store/day from the automatic or manual card must not create two drafts.
            dedup = {"confirmation_owner": operator} if manual else {}
            result, reused = sellfox_purchase.create_once(api_payload, ledger, request_id=request_id, **dedup)
            remote_done = perf_counter()
            audit.result, audit.reused = result, reused
        snapshot_warning = ""
        if not reused:
            try:
                _publish_sellfox_quantities(day, sources, rows, snapshot, is_shared, operator)
            except Exception:
                current_app.logger.exception("赛狐已保存采购计划，补货快照更新异常")
                snapshot_warning = "赛狐已保存，快照未完整更新，请核对，勿重复创建"
        completed = perf_counter()
        timings = {"scope_ms": round((prepared - started) * 1000),
                   "lock_wait_ms": round((locked - prepared) * 1000),
                   "prepare_ms": round((validated - locked) * 1000),
                   "audit_start_ms": round((audited - validated) * 1000),
                   "sellfox_ms": round((remote_done - audited) * 1000),
                   "audit_finish_ms": round((completed - remote_done) * 1000),
                   "total_ms": round((completed - started) * 1000)}
        current_app.logger.info("Sellfox purchase plan completed: %s", json.dumps(timings))
        return jsonify(success=True, audit_id=audit.id, audit_pending=audit.pending, snapshot_warning=snapshot_warning,
                       message=snapshot_warning or ("该采购计划已创建，请到赛狐查看" if reused else "已在赛狐保存采购计划"),
                       data=result, reused=reused, item_count=len(rows), creator=user_name,
                       warehouse=PURCHASE_PLAN_WAREHOUSE, timings=timings)
    except base.DailyReplenishmentError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except purchase_audit.AuditUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except sellfox_purchase.PurchaseRejected as exc:
        return jsonify(success=False, message=str(exc)), 400
    except sellfox_purchase.PurchaseUncertain as exc:
        return jsonify(success=False, message=str(exc), uncertain=True), 409
    except Exception:
        current_app.logger.exception("Failed to create Sellfox purchase plan")
        return jsonify(success=False, message="创建采购计划失败，请联系管理员检查赛狐连接"), 500


@daily_replenishment_operation_bp.route("/api/ai/daily-replenishment-operation/purchase-plan", methods=("GET", "POST"))
@require_permission(PERMISSION_NAME)
def purchase_plan():
    """确认采购明细后导出采购导入模板（下单导入.xlsx）。"""
    try:
        user_name = _current_user_name()
        _, access = scoped_query_executor(user_name)
        snapshot, is_shared = _resolve_snapshot_for_user(user_name, access=access)
        if snapshot is None:
            return jsonify({"success": False, "message": "今日的智能补货中心-亚马逊快照尚未生成，请先点“生成 / 刷新”"}), 404
        payload = _scope_snapshot_payload(load_snapshot_cached(snapshot, copy_payload=False), access,
                                          sheet_names={base.SHEET_NAME})
        sheet_payload = (payload.get("sheets") or {}).get(base.SHEET_NAME) or {}
        confirmed_items: list[dict[str, Any]] | None = None
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            confirmed_items = body.get("items") if isinstance(body, dict) else None
            if not isinstance(confirmed_items, list):
                return jsonify({"success": False, "message": "采购明细格式不正确"}), 400
            rows = _purchase_plan_confirmed_rows(sheet_payload, confirmed_items)
            with _refresh_lock:
                if is_shared:
                    own_snapshot = get_snapshot_path(user_name=user_name)
                    own_snapshot.parent.mkdir(parents=True, exist_ok=True)
                    _copy_snapshot(snapshot, own_snapshot)
                    snapshot = own_snapshot
                _save_snapshot_quantity_changes(snapshot, access, confirmed_items)
        else:
            rows = _purchase_plan_rows(sheet_payload)

        if not rows:
            raise base.DailyReplenishmentError("没有可导出的采购明细")
        today = date.today()
        download_name = f"{today.month}.{today.day}下单导入.xlsx"
        output_dir = get_output_dir(create=True) / "_采购计划"
        output_dir.mkdir(parents=True, exist_ok=True)
        destination = output_dir / f"{today.isoformat()}_{uuid.uuid4().hex[:8]}下单导入.xlsx"
        sources = ([sheet_payload["rows"][int(item["index"])][sheet_payload["columns"].index("SKU")] for item in confirmed_items]
                   if confirmed_items is not None else [item["source_sku"] for item in _purchase_plan_item_details(sheet_payload)])
        with purchase_audit.trace(module="亚马逊补货", action="生成Excel导入模板",
                                 user_id=str(session.get("feishu_user_id") or ""), user_name=user_name,
                                 items=purchase_audit.template_items(rows, sources), filename=download_name,
                                 queue_dir=get_output_dir(create=True) / "_留痕补偿", snapshot=snapshot.name) as audit:
            _write_purchase_plan_template(rows, destination)
            response = send_file(destination, as_attachment=True, download_name=download_name, max_age=0)
        response.headers["X-Audit-ID"] = audit.id
        response.headers["X-Audit-Pending"] = "1" if audit.pending else "0"
        response.headers["X-Purchase-Plan-Rows"] = str(len(rows))
        response.headers["X-Purchase-Plan-Min-Qty"] = str(PURCHASE_PLAN_MIN_QTY)
        return response
    except purchase_audit.AuditUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except base.DailyReplenishmentError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        current_app.logger.exception("Failed to build daily replenishment purchase plan")
        return jsonify({"success": False, "message": f"生成采购计划失败：{exc}"}), 500


@daily_replenishment_operation_bp.route("/api/ai/daily-replenishment-operation/preferences", methods=("GET", "PUT"))
@require_permission(PERMISSION_NAME)
def table_preferences():
    """User preferences live beside persistent snapshots, never in image/code layers."""
    import json
    import sqlite3
    from contextlib import closing
    owner = str(session.get("feishu_user_id") or _current_user_name()).strip()
    if not owner:
        return jsonify(success=False, message="请先登录"), 401
    path = get_output_dir(create=True) / "table_preferences.sqlite3"
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS table_preferences (owner TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        if request.method == "PUT":
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict) or payload.get("version") != 1:
                return jsonify(success=False, message="表格设置格式无效"), 400
            encoded = json.dumps(payload, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > 262144:
                return jsonify(success=False, message="表格设置过大"), 400
            db.execute("INSERT INTO table_preferences(owner,payload) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET payload=excluded.payload", (owner, encoded))
            db.commit()
        else:
            row = db.execute("SELECT payload FROM table_preferences WHERE owner=?", (owner,)).fetchone()
            payload = json.loads(row[0]) if row else None
    response = jsonify(success=True, preferences=payload)
    response.headers["Cache-Control"] = "no-store"
    return response


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/slow-moving")
@require_permission(PERMISSION_NAME)
def slow_moving():
    return slow_moving_response(
        "amazon", lambda: get_store_permissions(_current_user_name()), query_executor=base.sf_db
    )


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/shipping-p90")
@require_permission(PERMISSION_NAME)
def shipping_p90():
    return reference_response()


@daily_replenishment_operation_bp.get("/api/ai/daily-replenishment-operation/shipping-reference")
@require_permission(PERMISSION_NAME)
def shipping_reference():
    """Read current stock and per-country sales; never create shipping plans."""
    from .shipping_reference import recommend
    sku = str(request.args.get("sku") or "").strip()
    if not sku or len(sku) > 150:
        return jsonify(success=False, message="请提供有效 SKU"), 400
    execute, access = scoped_query_executor(_current_user_name())
    if sku not in (access.get("visible_skus") or set()):
        return jsonify(success=False, message="该 SKU 不在当前账号的店铺权限范围内"), 403
    safe_sku = escape_sql_literal(sku, escape_percent=False)
    try:
        settings = _settings()
        start, end = settings['sales_start'], settings['sales_end']
        period = (end - start).days + 1
        rows = execute(f"""/* daily_replenishment:shipping_reference */
WITH Stock AS (
 SELECT CASE Country WHEN N'日本仓' THEN N'日本' WHEN N'澳洲' THEN N'澳大利亚' ELSE Country END Country,
        SUM(CAST(ISNULL(KeShou,0) AS FLOAT)) Sellable
 FROM {SITE_STOCK} stock_rows WHERE SKU=N'{safe_sku}' GROUP BY Country
), Sales AS (
 SELECT CASE Guo WHEN N'澳洲' THEN N'澳大利亚' ELSE Guo END Country,
        SUM(CAST(ISNULL(HeSuanXiaoLiang,0) AS FLOAT)) Sales
 FROM {PAID_SALES} paid_sales WHERE SKU=N'{safe_sku}' AND RiQi BETWEEN '{start.isoformat()}' AND '{end.isoformat()}' GROUP BY Guo
), Countries AS (SELECT Country FROM Stock UNION SELECT Country FROM Sales)
SELECT c.Country,ISNULL((SELECT SUM(s.Sellable) FROM Stock s WHERE s.Country=c.Country),0),
 ISNULL((SELECT SUM(s.Sales) FROM Sales s WHERE s.Country=c.Country),0)/{float(period)}
FROM Countries c WHERE c.Country IS NOT NULL ORDER BY c.Country""") or []
        local_rows = execute(f"""/* daily_replenishment:shipping_reference_local */
SELECT SUM(CAST(ISNULL(ShuLiang,0) AS FLOAT)) FROM v_KuCun1 WHERE SKU=N'{safe_sku}'""") or []
        raw_local = local_rows[0] if local_rows else None
        raw_local = raw_local[0] if isinstance(raw_local, (tuple, list)) else raw_local
        local_stock = max(0, float(raw_local)) if raw_local is not None else None
        reference = get_shipping_reference()
        countries = [recommend(str(r[0]).strip(), r[1] or 0, r[2] or 0, reference=reference) for r in rows]
        response = jsonify(success=True, sku=sku, countries=countries, local_stock=local_stock,
                           bridge_total=sum(r['bridge_qty'] for r in countries),
                           reference_date=reference['as_of'], reference_start=reference['start'], reference_end=reference['end'],
                           reference_window_days=reference['window_days'], sales_start=start.isoformat(), sales_end=end.isoformat())
        response.headers['Cache-Control'] = 'no-store'
        return response
    except Exception:
        current_app.logger.exception("Failed to load shipping reference")
        return jsonify(success=False, message="发货参考暂时无法读取，请稍后重试"), 500


@daily_replenishment_operation_bp.post("/api/ai/daily-replenishment-operation/fba-quantity")
@require_permission(PERMISSION_NAME)
def update_fba_quantity():
    user = _current_user_name()
    _, access = scoped_query_executor(user)
    if not access.get('can_write'):
        return jsonify(success=False, message="当前用户没有修改发货量的权限"), 403
    body = request.get_json(silent=True)
    keys = ('SKU', '店', '国', 'ASIN', 'MSKU')
    if not isinstance(body, dict) or type(body.get('quantity')) is not int or not 0 <= body['quantity'] <= 2147483647 or not isinstance(body.get('record'), dict):
        return jsonify(success=False, message="发货量必须为非负整数"), 400
    identity = {k: str(body['record'].get(k) or '').strip() for k in keys}
    if not identity['SKU'] or _normalized_store(identity['店']) not in access.get('write_stores', set()):
        return jsonify(success=False, message="该记录不在当前可写店铺范围内"), 403
    with _refresh_lock:
        snapshot, shared = _resolve_snapshot_for_user(user, access=access)
        if snapshot is None:
            return jsonify(success=False, message="请先生成今日快照"), 404
        payload = load_snapshot_cached(snapshot)
        sheet = payload.get('sheets', {}).get('FBA发货', {})
        columns = sheet.get('columns', [])
        if any(k not in columns for k in (*keys, '发货量')):
            return jsonify(success=False, message="快照缺少发货字段，请重新生成"), 400
        matching = [i for i, row in enumerate(sheet.get('rows', [])) if all(str(row[columns.index(k)] or '').strip() == identity[k] for k in keys)]
        if len(matching) != 1:
            return jsonify(success=False, message="记录已变化或存在重复，请刷新后重试"), 409
        index = matching[0]
        row = sheet['rows'][index]
        after = None
        if all(k in columns for k in ('FBA库存','FBA在途','日均销量','发货后FBA可售天数')):
            daily = base._as_number(row[columns.index('日均销量')]) or 0
            stock = sum(base._as_number(row[columns.index(k)]) or 0 for k in ('FBA库存','FBA在途'))
            after = round((stock + body['quantity']) / daily) if daily > 0 else 999
        if shared:
            own = get_snapshot_path(user_name=user)
            own.parent.mkdir(parents=True, exist_ok=True)
            _copy_snapshot(snapshot, own)
            snapshot = own
        row[columns.index('发货量')] = body['quantity']
        if after is not None:
            row[columns.index('发货后FBA可售天数')] = after
        snapshot = snapshot.with_suffix('.json')
        save_json_snapshot(snapshot, payload)
    return jsonify(success=True, quantity=body['quantity'], after_days=after)
