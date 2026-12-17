"""The Feishu sidebar uses the existing message's daily snapshot and revision."""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import re

from flask import Flask, current_app, jsonify, request, send_file

from . import replenishment_cards as cards
from . import replenishment_dispatch as dispatch


def _error(message, status=400):
    return jsonify(error=message), status


def _read_card(db, key):
    return db.execute(
        """SELECT message_id, recipient, name, state FROM card_session
           WHERE day=? AND json_extract(state, '$.sidebar.key')=?""",
        (date.today().isoformat(), key),
    ).fetchone()


def _view(state):
    plan = state["plan"]
    return dict(store=plan["store"], operator=plan["operator"], day=plan["day"], trial=plan["trial"],
                manual=bool(plan.get("manual_reviewer")) and not plan["trial"],
                targets=plan.get("targets"),
                items=[{k: i.get(k) for k in ("sku", "stock", "pending", "daily", "quantity", "category")}
                       for i in plan["items"]], quantities=state["quantities"], seq=state["seq"],
                status=state["status"], result=state["result"].replace("**", ""))


def sidebar_view(*, local_trial=False):
    if request.method == "GET":
        template = Path(__file__).resolve().parents[2] / "templates" / "运营部" / "replenishment_sidebar.html"
        response = send_file(template, conditional=False, etag=False)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        return response
    if not request.is_json or request.headers.get("X-Replenishment") != "sidebar":
        return _error("请从飞书原卡片进入", 403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error("请求格式错误")
    key = data.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        return _error("请从飞书原卡片重新进入", 403)
    action = data.get("action")
    with closing(cards.database()) as db:
        row = _read_card(db, key)
        if not row:
            return _error("卡片已过期或不可用，请打开今日补货消息", 403)
        state = json.loads(row["state"])
        origin = state["sidebar"]["origin"]
        if request.headers.get("Origin") != origin:
            return _error("请在原卡片的侧栏中操作", 403)
        if local_trial:
            if origin != cards.TRIAL_ORIGIN or state["plan"]["trial"] is not True:
                return _error("只支持本机测试卡", 403)
        else:
            owner, recipient = dispatch.account(row["name"])
            reviewer = state["plan"].get("manual_reviewer")
            if reviewer and (row["name"] != cards.op.FEISHU_TEST_REVIEWER or owner != reviewer
                             or not cards.op._is_test_reviewer()):
                return _error("仅限手动发送人使用本人飞书账号操作", 403)
            local = (origin == cards.LOCAL_WEB_ORIGIN and state["plan"]["trial"] is True
                     and cards.op._local_test_target() == (state["plan"]["store"], row["name"]))
            if (origin == cards.TRIAL_ORIGIN or (not local and cards.op._parameter_owner() != owner)
                    or recipient != row["recipient"]
                    or state["plan"]["store"] not in cards.op.get_store_permissions(row["name"], allow_local_admin=False)["write_stores"]):
                return _error("请使用有店铺权限的原收件人账号", 403)
        if action == "load":
            return jsonify(_view(state))
        if action not in ("save", "sync"):
            return _error("未知操作")
        quantities = data.get("quantities")
        if (not isinstance(quantities, list) or len(quantities) != len(state["plan"]["items"])
                or any(type(q) is not int or not 0 <= q <= cards.MAX_QTY for q in quantities)):
            return _error("每项下单量须为 0 或有效的正整数")
        mid = row["message_id"]
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = _read_card(db, key)
            if not current or current["message_id"] != mid:
                return _error("卡片已过期", 403)
            state = json.loads(current["state"])
            if (type(data.get("seq")) is not int or data["seq"] != state["seq"]
                    or state["status"] != "editing"):
                return _error("原卡片已变化，请重新载入后核对数量", 409)
            if action == "save":
                if quantities != state["quantities"]:
                    state.update(quantities=quantities, seq=state["seq"] + 1, result="")
                    cards._update(db, mid, state)
            elif quantities != state["quantities"] or not sum(quantities) or data.get("confirmed") is not True:
                return _error("请先核对最新下单量")
        if action == "sync":
            reply = cards.handle_action(mid, row["recipient"], {"action": "replenishment_sync",
                                        "seq": state["seq"]}, trial_only=local_trial)
            if reply.get("toast") and "card" in reply:
                return _error("原卡片已变化，请重新载入后核对数量", 409)
            if reply.get("toast", {}).get("type") == "error":
                return _error(reply["toast"]["content"])
            state = json.loads(_read_card(db, key)["state"])
            if not state["plan"]["trial"]:
                # The existing purchase worker updates the same message after the ERP responds.
                return jsonify(_view(state))
        try:
            dispatch.patch_message(mid, cards.render_card(state))
        except Exception:
            current_app.logger.warning("补货侧栏已保存，飞书卡片更新失败")
            return jsonify(**_view(state), refreshFailed=True)
        # A native card action may have arrived while the message was being updated.
        latest = _read_card(db, key)
        if latest and json.loads(latest["state"])["seq"] != state["seq"]:
            dispatch.patch_message(mid, cards.render_card(json.loads(latest["state"])))
            return _error("原卡片已变化，请重新载入后核对数量", 409)
        return jsonify(_view(state))


def trial_app():
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 128 * 1024

    @app.route(cards.SIDEBAR_PATH, methods=["GET", "POST"])
    def local_view():
        if request.host_url.rstrip("/") != cards.TRIAL_ORIGIN or request.remote_addr != "127.0.0.1":
            return _error("仅支持本机访问", 403)
        return sidebar_view(local_trial=True)

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


if __name__ == "__main__":
    from threading import Thread
    from waitress import create_server
    server = create_server(trial_app(), listen=cards.TRIAL_ORIGIN.removeprefix("http://"))
    today = date.today()
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    while thread.is_alive() and date.today() == today:
        thread.join(30)
    server.close()
