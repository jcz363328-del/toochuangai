"""Feishu replenishment summaries and inline editing for cards without a sidebar."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
import logging
import os
import re
import secrets
import sqlite3
from threading import Lock, Thread
from urllib.parse import urlencode, urlsplit

from flask import current_app
from shared_modules.replenishment_quantity import RECOMMENDED_QUANTITY_MULTIPLE as STEP

from . import daily_replenishment_operation as op

LOG = logging.getLogger(__name__)
PAGE_SIZE = 8
SUMMARY_SIZE = 5
MAX_QTY = 2147483647
EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="replenishment-card")


def database():
    db = sqlite3.connect(op.get_output_dir(create=True) / "replenishment_delivery.sqlite3", timeout=1)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS card_session (
        message_id TEXT PRIMARY KEY, recipient TEXT NOT NULL, name TEXT NOT NULL,
        day TEXT NOT NULL, state TEXT NOT NULL)""")
    return db


def initial_state(plan, *, origin=None):
    state = dict(plan=plan, quantities=[i["quantity"] for i in plan["items"]],
                 page=0, seq=0, status="editing", result="")
    origin = origin or os.environ.get("REPLENISHMENT_FEISHU_SIDEBAR_ORIGIN", "").strip()
    if not origin and not plan["trial"]:
        origin = site_origin()
    if origin:
        enable_sidebar(state, origin)
    return state


SIDEBAR_PATH = "/ai/replenishment-sidebar"
TRIAL_ORIGIN = "http://127.0.0.1:18745"
LOCAL_WEB_ORIGIN = "http://127.0.0.1:8000"


def site_origin():
    return (os.getenv("TC_HTTPS_ORIGIN") or os.getenv("FEISHU_PRODUCTION_DOMAIN") or "").strip().rstrip("/")


def enable_sidebar(state, origin):
    origin = origin.rstrip("/")
    url = urlsplit(origin)
    if origin in {TRIAL_ORIGIN, LOCAL_WEB_ORIGIN}:
        if not state["plan"]["trial"]:
            raise ValueError("本机侧栏只允许测试卡片")
    elif (not url.hostname or url.username or url.path or url.query or url.fragment
          or (url.scheme != "https" and not (url.scheme == "http" and origin == site_origin()))):
        raise ValueError("正式侧栏需要配置补货中心的 HTTPS 地址")
    state["sidebar"] = {"origin": origin, "key": secrets.token_urlsafe(32)}


def _sidebar_button(sidebar, label):
    # The random card key is in the fragment, outside the HTTP request and access log.
    target = sidebar["origin"] + SIDEBAR_PATH + "#" + sidebar["key"]
    link = "https://applink.feishu.cn/client/web_url/open?" + urlencode({
        "mode": "sidebar-semi", "max_width": 660, "reload": "true", "url": target})
    return {"tag": "button", "type": "primary_filled", "width": "fill",
            "text": _plain(label), "behaviors": [{"type": "open_url", "default_url": link}]}


def save_card(mid, recipient, name, state):
    with closing(database()) as db, db:
        db.execute("INSERT OR IGNORE INTO card_session VALUES(?,?,?,?,?)",
                   (mid, recipient, name, state["plan"]["day"], json.dumps(state, ensure_ascii=False)))


def _plain(text):
    return {"tag": "plain_text", "content": str(text)}


def _md(text):
    return {"tag": "markdown", "content": text}


def _column(element, weight):
    return {"tag": "column", "width": "weighted", "weight": weight,
            "vertical_align": "center", "elements": [element]}


def _row(*columns):
    return {"tag": "column_set", "flex_mode": "none",
            "columns": [_column(element, weight) for element, weight in columns]}


def _callback(state, action, index=None):
    value = {"action": "replenishment_" + action, "seq": state["seq"]}
    if index is not None:
        value["index"] = index
    return [{"type": "callback", "value": value}]


def _changes(state):
    suggested = [item["quantity"] for item in state["plan"]["items"]]
    actual = state["quantities"]
    count = sum(q != initial for q, initial in zip(actual, suggested))
    delta = sum(actual) - sum(suggested)
    return f"原建议 {sum(suggested):,} 件 · 已改 {count} 款 · 净变化 {'+' if delta > 0 else ''}{delta:,} 件"


def _button(state, action, title, index=None):
    button = {"tag": "button", "text": _plain(title),
              "type": "primary_filled" if action == "sync" and not state.get("sidebar") else "default", "width": "fill",
              "behaviors": _callback(state, action, index)}
    if index is not None:
        button["size"] = "small"
    if action == "sync" and not state["plan"]["trial"]:
        plan = state["plan"]
        lines = [f"{item['sku']} × {qty:,}" for item, qty in zip(state["plan"]["items"], state["quantities"]) if qty]
        summary = f"共 {len(lines)} 项 {sum(state['quantities']):,} 件，保存到青岛仓，不提交。"
        details = "、".join(lines) if len(lines) <= SUMMARY_SIZE else "请先核对全店下单量。"
        if plan.get("manual_reviewer"):
            details += f"\n创建人 {op.FEISHU_TEST_REVIEWER}"
        button["confirm"] = {"title": _plain("确认创建真实赛狐采购计划？"),
                             "text": _plain(f"{plan['store']} 号店 · 运营 {plan['operator']}\n{_changes(state)}\n{summary}\n{details}\n保存后会更新所有相关运营的同 SKU 快照。")}
    return button


def page_indexes(state):
    start = state["page"] * PAGE_SIZE
    return range(start, min(start + PAGE_SIZE, len(state["quantities"])))


def _risk(days):
    return "🔴" if days < 30 else "🟠" if days < 45 else "🟡" if days < 60 else "🟢"


def _target_line(plan):
    t = plan["targets"]
    label = "发送人目标天数" if plan.get("reviewer_targets") else "目标天数"
    line = f"{label}　A 类 {t['A']} 天　B 类 {t['B']} 天　C 类 {t['C']} 天"
    if plan.get("sales_reference_days"):
        line += f"　日销按近 {plan['sales_reference_days']} 天"
    return _md(line)


def _summary_elements(state):
    """Preview only the most urgent rows. All actions still use the full plan in its original order."""
    plan, quantities = state["plan"], state["quantities"]
    items = plan["items"]
    count, total = sum(q > 0 for q in quantities), sum(quantities)
    low = sum(i["daily"] > 0 and i["before"] < 45 for i in items)
    elements = [_md(f"{plan['day']}　运营 {plan['operator']}"),
                _row((_md(f"下单商品\n**{count} 款**"), 1),
                     (_md(f"下单量\n**{total:,} 件**"), 1),
                     (_md(f"低于 45 天\n**{low} 款**"), 1))]
    if plan.get("targets"):
        elements.append(_target_line(plan))
    if any(item["quantity"] != q for item, q in zip(items, quantities)):
        elements.append(_md(_changes(state)))
    if state["result"]:
        elements.append(_md(state["result"]))
    if items:
        elements.append({"tag": "hr"})
        elements.append(_md(f"**优先关注**　按补货前可售天数排序 · 共 {len(items)} 款"))
        def line(sku, daily, qty, coverage):
            return _row((_md(sku), 4), (dict(_md(daily), text_align="right"), 2),
                        (dict(_md(qty), text_align="right"), 3), (dict(_md(coverage), text_align="right"), 4))
        elements.append(line("**SKU**", "**日销**", "**下单量**", "**可售天数**"))
        priority = sorted(zip(items, quantities), key=lambda pair: (pair[0]["daily"] <= 0, pair[0]["before"]))
        for item, qty in priority[:SUMMARY_SIZE]:
            sku = re.sub(r"[\x00-\x1f\[\]<>*\x60]", " ", item["sku"])
            before = item["before"]
            marker, coverage = "⚪", "暂无日销"
            if item["daily"] > 0:
                after = op.base._available_days(item["stock"] + item["pending"] + qty, item["daily"])
                marker, coverage = _risk(before), f"{before} → **{after} 天**"
            line_qty = f"**{qty:,}**" if qty else "跳过"
            line_sku = f"{marker} {sku}" + (f" · {item['category']}" if item.get("category") else "")
            elements.append(line(line_sku, f"{item['daily']:,}", line_qty, coverage))
    if items and state["status"] == "editing":
        elements.append(_sidebar_button(state["sidebar"], f"查看全部 {len(items)} 款并调整采购量"))
        if total:
            label = "模拟同步赛狐" if plan["trial"] else "同步赛狐采购计划"
            elements.append(_button(state, "sync", label))
    return elements


def render_card(state):
    plan = state["plan"]
    prefix = "【测试】" if plan["trial"] else ""
    if plan.get("manual_reviewer") and not plan["trial"] and not state.get("sidebar"):
        prefix = "【手动 · 真实同步】"
    title = prefix + f"{plan['store']} 号店 · 今日补货"
    elements = _summary_elements(state) if state.get("sidebar") else _inline_elements(state)
    elements.append(_md("已计入待到货。仅测试，不会创建赛狐采购计划。" if plan["trial"] else
                        "已计入待到货。同步将在赛狐青岛仓保存未提交的采购计划。"))
    return {"schema": "2.0", "config": {"update_multi": True, "enable_forward": False},
            "header": {"template": "orange" if plan["trial"] else "blue", "title": _plain(title)},
            "body": {"elements": elements}}


def _inline_elements(state):
    """Keep paged editing when there is no sidebar URL."""
    plan, quantities = state["plan"], state["quantities"]
    trial = plan["trial"]
    items = plan["items"]
    total = sum(quantities)
    pages = (len(items) + PAGE_SIZE - 1) // PAGE_SIZE
    count = sum(qty > 0 for qty in quantities)
    summary = f"**{count} 项 · {total:,} 件**"
    elements = [_md(f"{plan['day']}　运营 {plan['operator']}　{summary}")]
    if plan.get("manual_reviewer") and not trial:
        elements.append(_md(f"**确认后将以{op.FEISHU_TEST_REVIEWER}的身份在赛狐创建真实采购计划。**"))
    if plan.get("targets"):
        elements.append(_target_line(plan))
    if state["result"]:
        elements.append(_md(state["result"]))
    editing = state["status"] == "editing" and bool(items)
    if editing:
        elements.append(_md(f"点 − / + 每次调整 {STEP} 件，天数自动更新。手输后**按回车**或点蓝色箭头，填 0 跳过。"))
    elements.append(_row((_md("**SKU / 建议量**"), 2),
                         (dict(_md("**下单量**"), text_align="center"), 5), (_md("**可售天数**"), 2)))
    for i in page_indexes(state):
        item, qty = items[i], quantities[i]
        sku = re.sub(r"[\x00-\x1f\[\]<>*\x60]", " ", item["sku"])
        days = op.base._available_days(item["stock"] + item["pending"] + qty, item["daily"])
        coverage = f"{item['before']} → **{days} 天**" if item["daily"] > 0 else "暂无日销"
        quantity = [(dict(_md(f"{qty:,} 件"), text_align="center"), 5)]
        if editing:
            field = {"tag": "input", "element_id": f"qty_{i}", "default_value": str(qty),
                     "placeholder": _plain("件数"), "width": "fill", "behaviors": _callback(state, "edit", i)}
            quantity = [(_button(state, "minus", "−", i), 1), (field, 3), (_button(state, "plus", "+", i), 1)]
        grade = f" · {item['category']}" if item.get("category") else ""
        elements.append(_row((_md(f"**{sku}**{grade}\n建议 {item['quantity']:,}"), 2), *quantity, (_md(coverage), 2)))
    if editing:
        if pages > 1:
            navigation = []
            if state["page"]:
                navigation.append((_button(state, "prev", "上一页"), 1))
            navigation.append((_md(f"第 {state['page']+1}/{pages} 页"), 1))
            if state["page"] + 1 < pages:
                navigation.append((_button(state, "next", "下一页"), 1))
            elements.append(_row(*navigation))
        if total:
            sync_label = "模拟同步赛狐" if trial else "同步赛狐（真实）" if plan.get("manual_reviewer") else "同步赛狐"
            elements.append(_button(state, "sync", sync_label))
    return elements


def toast(text, kind="error"):
    return {"toast": {"type": kind, "content": text}}


def _update(db, mid, state):
    db.execute("UPDATE card_session SET state=? WHERE message_id=?",
               (json.dumps(state, ensure_ascii=False), mid))


def _reply(state):
    return {"card": {"type": "raw", "data": render_card(state)}}


def handle_action(mid, actor, value, input_value=None, *, trial_only=False):
    action = value.get("action", "") if isinstance(value, dict) else ""
    if action not in {"replenishment_" + a for a in ("prev", "next", "edit", "minus", "plus", "sync")}:
        return toast("此操作不属于补货卡片")
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM card_session WHERE message_id=? AND recipient=?", (mid, actor)).fetchone()
        if not row:
            return toast("请使用原收件账号打开补货卡片")
        if row["day"] != date.today().isoformat():
            return toast("明细已过期，请查看今天的补货消息")
        state = json.loads(row["state"])
        plan = state["plan"]
        if trial_only and not plan["trial"]:
            return toast("当前服务仅供试算")
        if state["status"] != "editing" or value.get("seq") != state["seq"]:
            return {**_reply(state), **toast("已恢复最新结果，请核对后再操作", "info")}
        quantities = state["quantities"]
        if action in ("replenishment_edit", "replenishment_minus", "replenishment_plus"):
            i = value.get("index")
            if type(i) is not int or i not in page_indexes(state):
                return toast("请在当前页修改下单量")
            if action == "replenishment_edit":
                raw = input_value.strip() if isinstance(input_value, str) else ""
                if not re.fullmatch(r"[0-9]{1,10}", raw) or int(raw) > MAX_QTY:
                    return {**_reply(state), **toast(f"{plan['items'][i]['sku']} 请填写 0 或有效的正整数")}
                quantities[i] = int(raw)
            elif action == "replenishment_minus":
                quantities[i] = max(0, quantities[i] - STEP)
            elif quantities[i] + STEP > MAX_QTY:
                return toast("下单量超过上限")
            else:
                quantities[i] += STEP
        state["result"] = ""
        state["seq"] += 1
        if action == "replenishment_sync":
            if not sum(quantities):
                return toast("至少需要一项下单量大于 0")
            if plan["trial"]:
                state["result"] = f"**模拟完成**　共 {sum(quantities):,} 件，未向赛狐发送数据。"
            else:
                state.update(status="pending", result="正在等待赛狐回执，请勿重复操作。")
        elif action in ("replenishment_prev", "replenishment_next"):
            page = state["page"] + (1 if action == "replenishment_next" else -1)
            if page < 0 or page * PAGE_SIZE >= len(quantities):
                return toast("已到页边界")
            state["page"] = page
        _update(db, mid, state)
    LOG.info("补货卡片操作 %s，测试=%s，店铺=%s，合计=%d", action, plan["trial"], plan["store"], sum(quantities))
    if state["status"] == "pending":
        EXECUTOR.submit(sync_plan, current_app._get_current_object(), mid, row["name"], actor, state)
        return toast("正在同步，请等待本卡片更新", "info")
    return _reply(state)


def submit_plan(name, actor, state):
    from .replenishment_dispatch import account
    plan = state["plan"]
    if plan["trial"] or plan["day"] != date.today().isoformat():
        raise op.base.DailyReplenishmentError("测试、过期或非本人明细不能同步")
    owner, recipient = account(name)
    if plan.get("manual_reviewer"):
        if name != op.FEISHU_TEST_REVIEWER or owner != plan["manual_reviewer"]:
            raise op.base.DailyReplenishmentError("无权确认该手动补货卡")
    elif name != plan["operator"]:
        raise op.base.DailyReplenishmentError("仅限实际运营确认本人的补货卡")
    if actor != recipient or not op.permission_manager.check_user_permission(owner, op.PERMISSION_NAME)[0]:
        raise op.base.DailyReplenishmentError("当前账号无补货权限")
    confirmations = [
        dict(index=item["index"], sku=item["sku"], store=plan["store"], operator=plan["operator"], quantity=qty)
        for item, qty in zip(plan["items"], state["quantities"]) if qty
    ]
    result = op.create_confirmed_plan(name, owner, {"items": confirmations}, daily_plan=plan)
    return current_app.make_response(result).get_json()


def sync_plan(app, mid, name, actor, state):
    from .replenishment_dispatch import patch_message
    with app.app_context():
        try:
            result = submit_plan(name, actor, state)
            if result["success"]:
                data = result.get("data")
                numbers = "、".join(map(str, data)) if isinstance(data, list) else ""
                if isinstance(data, dict):
                    numbers = str(data.get("planNo") or "")
                state.update(status="sent", result="**赛狐采购计划已保存，未提交** " + numbers)
                if result.get("snapshot_warning"):
                    state["result"] += "\n" + result["snapshot_warning"]
            else:
                state.update(status="uncertain" if result.get("uncertain") else "failed",
                             result=result.get("message") or "同步失败，请在补货中心核对。")
        except op.base.DailyReplenishmentError as exc:
            state.update(status="failed", result=str(exc))
        except Exception:
            LOG.exception("赛狐同步结果未确认")
            state.update(status="uncertain", result="结果未确认，请先在赛狐核对，勿重复创建。")
        with closing(database()) as db, db:
            _update(db, mid, state)
        try:
            patch_message(mid, render_card(state))
        except Exception:
            LOG.exception("无法回写赛狐结果，请再点原卡片查看最新结果")


_listener_lock = Lock()
_listener = None


def start_listener(app):
    global _listener
    if app.testing or os.getenv("REPLENISHMENT_FEISHU_LISTENER", "1") != "1":
        return
    with _listener_lock:
        if _listener is not None and _listener.is_alive():
            return
        _listener = Thread(target=listen, kwargs={"app": app}, daemon=True, name="feishu-replenishment-cards")
        _listener.start()


def listen(trial_only=False, *, app=None):
    import lark_oapi as lark
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
    from flask import Flask
    from secret_settings import get_feishu_message_config
    config = get_feishu_message_config()
    app = app or Flask(__name__)

    def callback(data):
        try:
            event = data.event
            if data.header.app_id != config["app_id"]:
                return P2CardActionTriggerResponse(toast("应用不匹配"))
            with app.app_context():
                reply = handle_action(event.context.open_message_id, event.operator.open_id,
                                      event.action.value or {}, event.action.input_value, trial_only=trial_only)
        except Exception:
            LOG.exception("补货卡片处理失败")
            reply = toast("处理失败，请稍后重试")
        return P2CardActionTriggerResponse(reply)

    handler = lark.EventDispatcherHandler.builder("", "").register_p2_card_action_trigger(callback).build()
    # The SDK logs connection URLs at INFO. Never log those or the raw callback.
    client = lark.ws.Client(config["app_id"], config["app_secret"], event_handler=handler,
                            log_level=lark.LogLevel.WARNING)
    LOG.info("启动飞书补货卡片服务，试算模式=%s", trial_only)
    client.start()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--trial-only", action="store_true")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    listen(parser.parse_args().trial_only)
