"""Private daily replenishment cards. CLI defaults to a dry run."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
import os
import sqlite3
import uuid

from flask import Flask, current_app
import requests

from secret_settings import get_feishu_message_config
from . import daily_replenishment_operation as op
from . import replenishment_cards as cards
from .replenishment_cards import initial_state, render_card, save_card, start_listener
from .replenishment_review import (
    Error, assigned_operator, assignments, card_parameters, main_snapshot, plan_for_store, target_days,
)

FEISHU = "https://open.feishu.cn/open-apis"
_deliveries = ThreadPoolExecutor(max_workers=1, thread_name_prefix="daily-replenishment-notices")
# Launch day is reserved for user-initiated trials. All daily snapshots use the site's business date.
AUTOMATIC_START = date(2026, 12, 18)


def notifications_enabled():
    return (date.today() >= AUTOMATIC_START
            and os.getenv("REPLENISHMENT_FEISHU_ON_REFRESH", os.getenv("TC_BACKGROUND_JOBS", "1")) == "1")


def notification_hint():
    if date.today() < AUTOMATIC_START:
        return "今天只支持手动测试，开启后也不会自动发送。"
    if not notifications_enabled():
        return "当前环境已暂停自动推送，仍可手动测试。"
    return "当天首次生成数据后发送，已有数据时开启并保存即发送。"


def schedule_notifications(*, revision=None, only_owner=None):
    """Never run outbound I/O on the parameter-save or snapshot-refresh thread."""
    if not notifications_enabled():
        return
    app = current_app._get_current_object()
    try:
        subscribers = op.subscribed_owners()
        if not subscribers or (only_owner and only_owner not in subscribers):
            return
        shared = op.get_shared_today_snapshot()
        if not shared:
            return
        if not revision:
            revision = op.load_snapshot_cached(shared, copy_payload=False)["generation"].get("shared_revision")
        if revision:
            _deliveries.submit(_run_notifications, app, revision, only_owner)
    except Exception:
        app.logger.exception("补货提醒排队失败，已保存的数据不受影响")


def _run_notifications(app, revision, only_owner):
    with app.app_context():
        if not notifications_enabled():
            return
        start_listener(app)
        send_after_refresh(revision, only_owner=only_owner)


def resume_notifications(app):
    with app.app_context():
        # A manual trial can remain interactive across a restart even when automatic sends are off.
        path = op.get_output_dir() / "replenishment_delivery.sqlite3"
        if path.is_file():
            try:
                with closing(cards.database()) as db:
                    if db.execute("SELECT 1 FROM card_session WHERE day=? AND json_extract(state,'$.status')='editing' LIMIT 1",
                                  (date.today().isoformat(),)).fetchone():
                        start_listener(app)
            except sqlite3.Error:
                app.logger.exception("恢复补货卡片交互失败")
        if notifications_enabled():
            schedule_notifications()


def account(name):
    # The site and the messaging bot use different Feishu apps and open_ids.
    safe = op.escape_sql_literal(name, escape_percent=False)
    rows = op.base.sf_db(f"""
        SELECT DISTINCT 'login', FeiShu_ID FROM dbo.feishu_id_tc
        WHERE YongHu=N'{safe}' AND LEFT(FeiShu_ID,3)='ou_'
        UNION
        SELECT DISTINCT 'message', FeiShu_ID FROM dbo.feishu_id
        WHERE YongHu=N'{safe}' AND LEFT(FeiShu_ID,3)='ou_'
    """)
    ids = defaultdict(set)
    for kind, value in rows:
        if value and value.startswith("ou_"):
            ids[kind].add(value.strip())
    if len(ids["login"]) != 1 or len(ids["message"]) != 1:
        raise Error("收件人的飞书登录账号或消息账号缺失或不唯一")
    return next(iter(ids["login"])), next(iter(ids["message"]))


def auth_headers(http):
    token = http.post(FEISHU + "/auth/v3/tenant_access_token/internal",
                      json=get_feishu_message_config(), timeout=15).json().get("tenant_access_token")
    if not token:
        raise Error("飞书消息应用认证失败")
    return {"Authorization": "Bearer " + token}


def patch_message(mid, card):
    with requests.Session() as http:
        http.trust_env = False
        result = http.patch(FEISHU + "/im/v1/messages/" + mid, headers=auth_headers(http),
                            json={"content": json.dumps(card, ensure_ascii=False)}, timeout=15).json()
        if result.get("code") != 0:
            raise Error(f"飞书卡片更新失败 {result.get('code')} {result.get('msg', '')[:220]}")


def _check_current(plan, name, recipient):
    if plan["day"] != date.today().isoformat() or assigned_operator(assignments(), plan["store"]) != plan["operator"]:
        raise Error("日期或运营已变化，停止发送")
    if not plan["trial"]:
        owner, expected = account(name)
        target_owner = None
        if plan.get("manual_reviewer"):
            if (name != op.FEISHU_TEST_REVIEWER or owner != plan["manual_reviewer"] or expected != recipient
                    or plan["store"] not in op.get_store_permissions(name, allow_local_admin=False)["write_stores"]):
                raise Error("手动发送人身份或权限已变化")
            if plan.get("reviewer_targets"):
                target_owner = owner
            owner = account(plan["operator"])[0]
        elif date.today() < AUTOMATIC_START:
            raise Error("今日已暂停自动发送")
        elif name != plan["operator"] or expected != recipient or owner not in op.subscribed_owners():
            raise Error("运营订阅或飞书账号已变化，停止发送")
        parameters = card_parameters(owner, target_owner=target_owner)
        shared = op.get_shared_today_snapshot()
        generation = op.load_snapshot_cached(shared, copy_payload=False)["generation"] if shared else {}
        if not shared or plan["targets"] != target_days(parameters) or generation.get("shared_revision") != plan["revision"]:
            raise Error("目标天数或快照已变化，停止发送")
        if plan.get("sales_reference_days") or parameters.get("sales_reference_days"):
            reference = op._sales_reference(generation, parameters)
            if plan.get("sales_reference_days", reference["max_days"]) != reference["days"]:
                raise Error("日均销量参考天数已变化，停止发送")


def _refresh_existing(mid, plan, name, recipient):
    """Revise the same daily message. Keep explicit edits only for still eligible SKUs."""
    _check_current(plan, name, recipient)
    with closing(cards.database()) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM card_session WHERE message_id=? AND recipient=? AND name=?",
                             (mid, recipient, name)).fetchone()
            if not row:
                raise Error("未找到原卡片状态，请核对发送记录")
            state = json.loads(row["state"])
            previous = state["plan"]
            if state["status"] != "editing" or (previous["version"] == plan["version"] and not state.get("refresh_pending")):
                return "已发送，跳过重复发送 " + mid
            edits = {item["sku"]: qty for item, qty in zip(previous["items"], state["quantities"])
                     if item["quantity"] != qty}
            quantities = [edits.get(item["sku"], item["quantity"]) for item in plan["items"]]
            message = "已更新补货建议，保留了您修改的下单量。" if any(
                item["sku"] in edits for item in plan["items"]) else ""
            state.update(plan=plan, quantities=quantities, page=0, seq=state["seq"] + 1,
                         result=message if quantities else "当前没有待补货商品。", refresh_pending=True)
            cards._update(db, mid, state)
        patch_message(mid, render_card(state))
        with db:
            db.execute("UPDATE card_session SET state=json_remove(state,'$.refresh_pending') "
                       "WHERE message_id=? AND json_extract(state,'$.seq')=?", (mid, state["seq"]))
    return "已更新原卡片 " + mid


def deliver(plan, name, recipient, http, *, test_origin=None):
    scope = f"replenish/{plan['day']}/{plan['store']}/{plan['trial']}/{recipient}"
    if test_origin:
        if not plan["trial"] and not plan.get("manual_reviewer"):
            raise Error("普通运营提醒不能使用手动发送入口")
        scope += "/manual"
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, scope))
    path = op.get_output_dir(create=True) / "replenishment_delivery.sqlite3"
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS delivery (id TEXT PRIMARY KEY, day TEXT, store TEXT, trial INTEGER, status TEXT, message_id TEXT)")
        prior = db.execute("SELECT status, message_id FROM delivery WHERE id=?", (key,)).fetchone()
        if prior:
            if prior[0] == "pending":
                raise Error("上次发送回执未确认，已阻止重发，请人工核对")
            if not plan["trial"] and not test_origin:
                return _refresh_existing(prior[1], plan, name, recipient)
            if not test_origin:
                return "已发送，跳过重复发送 " + prior[1]
        if not plan["items"]:
            return None
        headers = auth_headers(http)
        user = http.get(FEISHU + "/contact/v3/users/" + recipient, headers=headers,
                        params={"user_id_type": "open_id"}, timeout=15).json().get("data", {}).get("user", {})
        status = user.get("status", {})
        if (user.get("name", "").strip() != name or not status.get("is_activated")
                or any(status.get(k) for k in ("is_exited", "is_frozen", "is_resigned", "is_unjoin"))):
            raise Error("未能核实在职飞书收件人")
        state = initial_state(plan, origin=test_origin)
        card = render_card(state)
        _check_current(plan, name, recipient)
        with db:
            if test_origin and prior:
                claim = db.execute("UPDATE delivery SET status='pending',message_id=NULL "
                                   "WHERE id=? AND status='sent' AND message_id=?", (key, prior[1]))
            else:
                claim = db.execute("INSERT OR IGNORE INTO delivery VALUES(?,?,?,?,'pending',NULL)",
                                   (key, plan["day"], plan["store"], plan["trial"]))
        if not claim.rowcount:
            if test_origin:
                raise Error("测试正在发送，请勿重复点击")
            return "正在处理，跳过重复发送"
        # On a network timeout retain pending for manual reconciliation.
        result = http.post(FEISHU + "/im/v1/messages", headers=headers, params={"receive_id_type": "open_id"},
                           json={"receive_id": recipient, "msg_type": "interactive",
                                 "uuid": str(uuid.uuid4()) if test_origin else key,
                                 "content": json.dumps(card, ensure_ascii=False)}, timeout=20).json()
        if result.get("code") not in (0, None):
            with db:
                db.execute("DELETE FROM delivery WHERE id=?", (key,))
            raise Error(f"飞书拒绝发送，错误码 {result['code']}")
        message_id = (result.get("data") or {}).get("message_id")
        if not message_id:
            raise Error("未收到消息编号，需人工核对")
        save_card(message_id, recipient, name, state)
        with db:
            db.execute("UPDATE delivery SET status='sent',message_id=? WHERE id=?", (message_id, key))
        return message_id


def send_test(store, owner):
    """Send a real, confirmable card to the verified reviewer. Never subscribe or purchase on send."""
    name = op.FEISHU_TEST_REVIEWER
    login, recipient = account(name)
    if login != owner:
        raise PermissionError("请使用本人飞书账号发送")
    if store not in op.get_store_permissions(name, allow_local_admin=False)["write_stores"]:
        raise PermissionError("没有该店铺的写权限")
    operator = assigned_operator(assignments(), store)
    operator_owner = login if operator == name else account(operator)[0]
    _, access = op.scoped_query_executor(operator, allow_local_admin=False)
    if store not in access["write_stores"]:
        raise Error("店铺运营权限已变化，请重新核对")
    snapshot = main_snapshot(operator, access, operator_owner, target_owner=owner)
    plan = plan_for_store(snapshot, store, operator, date.today().isoformat())
    if not plan:
        raise Error(f"{store} 号店按你已保存的目标天数暂无待补货商品，未发送")
    # Only the server sets these flags. Older manual cards used the operator's targets.
    plan["manual_reviewer"] = owner
    plan["reviewer_targets"] = True
    origin = os.getenv("REPLENISHMENT_FEISHU_SIDEBAR_ORIGIN", "").strip() or cards.site_origin()
    if not origin or origin.rstrip("/") in {cards.TRIAL_ORIGIN, cards.LOCAL_WEB_ORIGIN}:
        raise Error("请先配置补货中心的飞书侧栏地址")
    with requests.Session() as http:
        http.trust_env = False
        deliver(plan, name, recipient, http, test_origin=origin)
    start_listener(current_app._get_current_object())
    return {"store": store, "operator": operator, "count": len(plan["items"]),
            "quantity": sum(item["quantity"] for item in plan["items"]), "targets": plan["targets"]}


def dispatch(store=None, *, test_to=None, send=False, revision=None, only_owner=None):
    if test_to is not None and (not store or not test_to.strip()):
        raise Error("测试必须同时指定一家店和一名收件人")
    day = date.today().isoformat()
    subscribers = None
    if send and not test_to:
        if date.today() < AUTOMATIC_START:
            raise Error("今天只支持手动发送测试卡")
        subscribers = op.subscribed_owners()
        if only_owner:
            subscribers &= {only_owner}
        if not subscribers:
            return []
    roster = assignments()
    results, users, accounts = [], {}, {}
    with requests.Session() as http:
        http.trust_env = False
        for number in ([store] if store else sorted(roster, key=int)):
            result = {"store": number}
            results.append(result)
            try:
                operator = assigned_operator(roster, number)
                name = test_to or operator
                result.update(operator=operator, recipient=name)
                if operator not in accounts:
                    accounts[operator] = account(operator)
                owner, recipient = accounts[operator]
                if subscribers is not None and owner not in subscribers:
                    result.update(status="未订阅或不在本次推送范围")
                    continue
                if operator not in users:
                    if subscribers is not None and not op.permission_manager.check_user_permission(owner, op.PERMISSION_NAME)[0]:
                        raise Error("运营没有智能补货权限")
                    _, access = op.scoped_query_executor(operator)
                    users[operator] = access, main_snapshot(operator, access, owner)
                access, payload = users[operator]
                if number not in access["write_stores"]:
                    raise Error("运营没有该店写权限")
                if test_to and test_to != operator:
                    _, recipient = account(test_to)
                    _, test_access = op.scoped_query_executor(test_to)
                    if number not in test_access["write_stores"]:
                        raise Error("测试收件人没有该店写权限")
                if revision and payload.get("generation", {}).get("shared_revision") != revision:
                    raise Error("快照已刷新，本轮停止发送")
                plan = plan_for_store(payload, number, operator, day, bool(test_to), include_empty=send and not test_to)
                if not plan or not plan["items"]:
                    result.update(status="无待补货商品")
                    if plan and send:
                        updated = deliver(plan, name, recipient, http)
                        if updated:
                            result["receipt"] = updated
                    continue
                result.update(count=len(plan["items"]), quantity=sum(i["quantity"] for i in plan["items"]),
                              targets=plan["targets"])
                if send:
                    result["receipt"] = deliver(plan, name, recipient, http)
                elif store:
                    result["preview"] = render_card(initial_state(plan))
            except Error as exc:
                result["error"] = str(exc)
            except Exception as exc:
                result["error"] = type(exc).__name__
    return results


def send_after_refresh(revision, *, only_owner=None):
    try:
        results = dispatch(send=True, revision=revision, only_owner=only_owner)
        current_app.logger.info("补货通知完成，已处理消息 %d，未发送异常 %s", sum("receipt" in r for r in results),
                                [(r["store"], r["error"]) for r in results if "error" in r])
    except Exception:
        current_app.logger.exception("补货推送失败，已生成的快照不受影响")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--store", type=int)
    scope.add_argument("--all", action="store_true")
    parser.add_argument("--test-to")
    parser.add_argument("--send", action="store_true", help="实际发送飞书消息，默认只预览")
    args = parser.parse_args()
    if (args.test_to is not None and (not args.store or not args.test_to.strip())) or (args.store is not None and args.store <= 0):
        parser.error("测试需要指定一家有效店铺和一位收件人")
    with Flask(__name__).app_context():
        results = dispatch(str(args.store) if args.store else None, test_to=args.test_to, send=args.send)
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return int(any("error" in result for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
