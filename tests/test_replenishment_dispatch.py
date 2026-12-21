"""All Feishu, SQL and Sellfox calls in these tests use isolated fixtures."""
import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import Mock, patch

from flask import Flask

from Department.运营部 import daily_replenishment_operation as op
from Department.运营部 import replenishment_cards as cards
from Department.运营部 import replenishment_dispatch as dispatch
from Department.运营部 import replenishment_review as review
from Department.运营部 import replenishment_sidebar as sidebar
from tests.test_smart_replenishment import HEADERS, empty_context, make_row


class ReplenishmentCardTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, REPLENISHMENT_FEISHU_SIDEBAR_ORIGIN="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Flask(__name__)
        self.app.config["DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR"] = temp.name
        ctx = self.app.app_context()
        ctx.push()
        self.addCleanup(ctx.pop)
        self.day = date.today().isoformat()
        self.access = {"read_stores": {"3", "4"}, "write_stores": {"4"}, "can_write": True}
        self.sheet = {"columns": ["运营", "店铺", "SKU", "总库存", "待到货", "日均销量", "订货量", "订货后可售天数"],
                      "rows": [["其他", 3, "A", 2, 5, 1, 900, 907],
                               ["运营甲", 4, "A", 304, 0, 8.1, 150, 56],
                               ["运营甲", 4, "B", 180, 20, 10, 300, 50],
                               ["运营乙", 4, "C", 12, 0, 1, 100, 112],
                               ["运营甲", 4, "D", 23, 0, 1, 10, 33]]}
        self.payload = {"generation": {"as_of_date": self.day}, "sheets": {op.base.SHEET_NAME: self.sheet}}
        self.plan = review.plan_for_store(self.payload, "4", "运营甲", self.day, True)

    def save(self, trial=True):
        plan = review.plan_for_store(self.payload, "4", "运营甲", self.day, trial)
        state = cards.initial_state(plan)
        cards.save_card("om_card", "ou_msg", "测试人" if trial else "运营甲", state)
        return state

    def action(self, seq, action="edit", qty="200", index=1, actor="ou_msg", **kwargs):
        value = {"action": "replenishment_" + action, "seq": seq}
        if action in ("edit", "plus", "minus"):
            value["index"] = index
        return cards.handle_action("om_card", actor, value, qty if action == "edit" else None, **kwargs)

    def test_live_mapping_only_for_writable_unique_operator(self):
        with patch.object(op.base, "sf_db", return_value=[
                (4, "运营甲", 1), (4, "运营乙", None), (4, "运营甲", 1), (5, "乙", 1), (5, "丙", 1)]) as query:
            roster = review.assignments()
            self.assertIn("dbo.v_PinPaiDianPu", query.call_args.args[0])
            self.assertEqual("运营甲", review.assigned_operator(roster, "4"))
            for store in ("5", "6"):
                with self.assertRaises(review.Error):
                    review.assigned_operator(roster, store)
        self.assertEqual([("B", 2), ("A", 1)], [(i["sku"], i["index"]) for i in self.plan["items"]])

    def test_recipient_override_requires_one_store_and_preserves_operator(self):
        with self.assertRaises(review.Error):
            dispatch.dispatch(test_to="测试人", send=True)
        with patch.object(dispatch, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(dispatch, "account", return_value=("ou_login", "ou_msg")), \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)), \
             patch.object(dispatch, "main_snapshot", return_value=self.payload), \
             patch.object(dispatch, "deliver") as send:
            result = dispatch.dispatch("4", test_to="测试人")[0]
            self.assertEqual(("运营甲", "测试人", 2), (result["operator"], result["recipient"], result["count"]))
            self.assertNotIn("open_url", json.dumps(result["preview"]))
            send.assert_not_called()
            dispatch.dispatch("4", test_to="测试人", send=True)
            self.assertEqual(("测试人", "ou_msg"), send.call_args.args[1:3])
            self.assertTrue(send.call_args.args[0]["trial"])
            self.assertEqual("运营甲", dispatch.dispatch("4")[0]["recipient"])

    def test_automatic_delivery_waits_until_launch_and_requires_both_opt_in_and_today_data(self):
        from datetime import timedelta
        with patch.dict(os.environ, REPLENISHMENT_FEISHU_ON_REFRESH="1"), \
                patch.object(dispatch._deliveries, "submit") as submit, \
                patch.object(dispatch, "AUTOMATIC_START", date.today()):
            dispatch.schedule_notifications()
            with op._parameter_db() as db:
                op._write_parameters(db, "login", op.OPERATION_PARAMETER_DEFAULTS, True)
            dispatch.schedule_notifications(only_owner="login")
            self.payload["generation"]["shared_revision"] = "v1"
            op.save_json_snapshot(op.get_shared_snapshot_path(), self.payload)
            dispatch.schedule_notifications(only_owner="other")
            with patch.object(dispatch, "AUTOMATIC_START", date.today() + timedelta(days=1)):
                dispatch.resume_notifications(self.app)
                dispatch.schedule_notifications(revision="v1")
                dispatch.schedule_notifications(only_owner="login")
                self.assertIn("手动测试", dispatch.notification_hint())
                with self.assertRaises(review.Error):
                    dispatch.dispatch(send=True)
            submit.assert_not_called()
            dispatch.schedule_notifications(only_owner="login")
            submit.assert_called_once_with(dispatch._run_notifications, self.app, "v1", "login")
            dispatch.schedule_notifications(revision="v1")
            submit.assert_called_with(dispatch._run_notifications, self.app, "v1", None)

    def test_manual_review_uses_operator_scope_and_verified_reviewer_targets(self):
        self.payload["generation"]["operation_parameters"] = dict(op.OPERATION_PARAMETER_DEFAULTS, target_c=72)
        with patch.object(dispatch, "account", side_effect=lambda n: ("login"+n, "msg"+n)), \
             patch.object(dispatch, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(op, "get_store_permissions", return_value=self.access), \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)), \
             patch.object(dispatch, "main_snapshot", return_value=self.payload) as get_snapshot, \
             patch.object(dispatch, "start_listener"), patch.object(dispatch, "deliver") as deliver, \
             patch.dict(os.environ, REPLENISHMENT_FEISHU_ON_REFRESH="0", REPLENISHMENT_FEISHU_SIDEBAR_ORIGIN="https://example.org"):
            with self.assertRaises(PermissionError):
                dispatch.send_test("4", "login甲")
            with self.assertRaises(PermissionError):
                dispatch.send_test("3", "login周俊成")
            deliver.assert_not_called()
            result = dispatch.send_test("4", "login周俊成")
            self.assertEqual((450, 72), (result["quantity"], result["targets"]["C"]))
            get_snapshot.assert_called_once_with("运营甲", self.access, "login运营甲", target_owner="login周俊成")
            self.assertFalse(deliver.call_args.args[0]["trial"])
            self.assertEqual("login周俊成", deliver.call_args.args[0]["manual_reviewer"])
            self.assertEqual(("周俊成", "msg周俊成"), deliver.call_args.args[1:3])
            self.assertEqual("https://example.org", deliver.call_args.kwargs["test_origin"])
            self.assertEqual(set(), op.subscribed_owners())
            with self.assertRaises(review.Error):
                cards.submit_plan("运营甲", "msg运营甲", cards.initial_state(deliver.call_args.args[0]))

    def test_manual_card_recalculates_with_saved_reviewer_targets_and_checks_them_again(self):
        row = make_row(store="4", sku="S4", category="A", daily=10, available=60)["values"]
        row[0] = "运营甲"
        self.payload["sheets"][op.base.SHEET_NAME] = {"columns": list(HEADERS), "rows": [row]}
        self.payload["generation"]["shared_revision"] = "v1"
        self.payload["calculation_context"] = empty_context(ocean=[], clearance=[])
        op.save_json_snapshot(op.get_shared_snapshot_path(), self.payload)
        identities = {"周俊成": ("ou_reviewer", "ou_msg"), "运营甲": ("ou_operator", "ou_operator_msg")}
        operator = dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=100)
        reviewer = dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=140, target_b=95, target_c=75,
                        sales_reference_days=1)
        op._operation_parameters(owner="ou_operator", values=operator)
        op._operation_parameters(owner="ou_reviewer", values=reviewer)
        with patch.dict(os.environ, REPLENISHMENT_FEISHU_SIDEBAR_ORIGIN="https://example.org"), \
             patch.object(dispatch, "account", side_effect=identities.__getitem__), \
             patch.object(dispatch, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(review, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(op, "get_store_permissions", return_value=self.access), \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)), \
             patch.object(op.permission_manager, "check_user_permission", return_value=(True, "")), \
             patch.object(dispatch, "start_listener"), patch.object(dispatch, "deliver") as send, \
             patch.object(op, "_purchase_plan_sku_map", return_value={"S4": "BUY-S4"}), \
             patch.object(op, "_purchase_plan_notes", return_value={}), \
             patch.object(op.purchase_audit, "_start"), patch.object(op.purchase_audit, "_write_result"), \
             patch.object(op.sellfox_purchase, "create_once", return_value=({"planNo": "P1"}, False)) as create:
            result = dispatch.send_test("4", "ou_reviewer")
            plan, name, recipient = send.call_args.args[:3]
            dispatch._check_current(plan, name, recipient)
            self.assertEqual({"A": 140, "B": 95, "C": 75}, result["targets"])
            self.assertEqual(800, result["quantity"])
            self.assertNotIn("sales_reference_days", plan)
            state = cards.initial_state(plan)
            self.assertIn("A 类 140 天", str(cards.render_card(state)))
            self.assertEqual(result["targets"], sidebar._view(state)["targets"])
            regular = dispatch.dispatch("4")[0]
            self.assertEqual((100, 400), (regular["targets"]["A"], regular["quantity"]))
            create.assert_not_called()

            # A changed target invalidates the stale card even if the operator has not changed.
            op._operation_parameters(owner="ou_reviewer", values=dict(reviewer, target_a=120))
            with self.assertRaisesRegex(review.Error, "目标天数"):
                dispatch._check_current(plan, name, recipient)
            self.assertFalse(cards.submit_plan(name, recipient, state)["success"])
            create.assert_not_called()
            updated = dispatch.send_test("4", "ou_reviewer")
            self.assertEqual((120, 600), (updated["targets"]["A"], updated["quantity"]))
            self.assertTrue(cards.submit_plan(name, recipient, cards.initial_state(send.call_args.args[0]))["success"])
            create.assert_called_once()
            self.assertEqual(600, create.call_args.args[0]["items"][0]["planNum"])
            self.assertEqual("运营甲", create.call_args.kwargs["confirmation_owner"])
            self.assertEqual(operator, op._operation_parameters(owner="ou_operator")[0])

    def test_manual_real_sync_uses_reviewer_as_creator_and_operator_snapshot_and_audit(self):
        plan = review.plan_for_store(self.payload, "4", "运营甲", self.day)
        plan["manual_reviewer"] = "ou_reviewer"
        state = cards.initial_state(plan, origin="https://example.org")
        cards.save_card("om_card", "ou_msg", "周俊成", state)
        op.save_json_snapshot(op.get_shared_snapshot_path(), self.payload)
        identities = {"周俊成": ("ou_reviewer", "ou_msg"), "运营甲": ("ou_operator", "ou_operator_msg")}
        raw = cards.render_card(state)
        self.assertEqual("4 号店 · 今日补货", raw["header"]["title"]["content"])
        self.assertIn("创建人 周俊成", raw["body"]["elements"][-2]["confirm"]["text"]["content"])
        self.assertIn("真实赛狐采购计划", json.dumps(raw["body"]["elements"][-2]["confirm"], ensure_ascii=False))
        with patch.object(cards.EXECUTOR, "submit", side_effect=lambda fn, *args: fn(*args)), \
             patch.object(dispatch, "account", side_effect=identities.__getitem__), \
             patch.object(dispatch, "patch_message") as update, \
             patch.object(op.permission_manager, "check_user_permission", return_value=(True, "")), \
             patch.object(review, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(op, "get_store_permissions", return_value={"write_stores":{"4"}}) as access, \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)) as scope, \
             patch.object(op, "_resolve_snapshot_for_user", wraps=op._resolve_snapshot_for_user) as resolve, \
             patch.object(op, "_purchase_plan_sku_map", return_value={"A": "BUY-A"}), \
             patch.object(op, "_purchase_plan_notes", return_value={}), \
             patch.object(op.purchase_audit, "_start") as audit, patch.object(op.purchase_audit, "_write_result"), \
             patch.object(op.sellfox_purchase, "create_once", return_value=({"planNo":"P-MANUAL"}, False)) as create:
            with self.assertRaises(review.Error):
                cards.submit_plan("周俊成", "ou_other", state)
            access.return_value = {"write_stores":set()}
            self.assertFalse(cards.submit_plan("周俊成", "ou_msg", state)["success"])
            access.return_value = {"write_stores":{"4"}}
            self.action(0, qty="200")
            self.action(1, qty="0", index=0)
            self.action(2, "sync", actor="ou_other")
            self.action(2, "sync", trial_only=True)
            create.assert_not_called()
            self.action(2, "sync")
            self.action(2, "sync")
            create.assert_called_once()
            body = create.call_args.args[0]
            self.assertEqual("周俊成", body["userName"])
            self.assertEqual(0, body["operationType"])
            self.assertEqual("运营甲", create.call_args.kwargs["confirmation_owner"])
            self.assertEqual("BUY-A", body["items"][0]["sku"])
            self.assertEqual(200, body["items"][0]["planNum"])
            self.assertIn("运营甲", body["items"][0]["note"])
            self.assertEqual(("ou_reviewer", "周俊成"), audit.call_args.args[3:5])
            scope.assert_called_with("运营甲", allow_local_admin=False)
            self.assertEqual("ou_operator", resolve.call_args.kwargs["owner"])
            self.assertIn("P-MANUAL", json.dumps(update.call_args.args[1]))
            self.assertEqual(200, op.load_snapshot(op.get_shared_today_snapshot())["sheets"][op.base.SHEET_NAME]["rows"][0][-2])

    @patch.object(dispatch, "AUTOMATIC_START", date.min)
    def test_subscribed_accounts_use_own_targets_even_if_another_person_refreshes_or_tests(self):
        self.access["write_stores"].add("3")
        def row(name, store, sku, grade):
            values = make_row(store=store, sku=sku, category=grade, daily=10, available=60)["values"]
            values[0], values[13] = name, 999
            return values
        self.payload["sheets"][op.base.SHEET_NAME] = {
            "columns": list(HEADERS),
            "rows": [row("甲", "4", "S4", "A"), row("乙", "3", "S3", "B"), row("乙", "3", "S5", "C")]}
        self.payload["generation"]["shared_revision"] = "v1"
        self.payload["calculation_context"] = empty_context(ocean=["S5"], clearance=[])
        op.save_json_snapshot(op.get_shared_snapshot_path(), self.payload)
        params = {"甲": dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=100),
                  "乙": dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=135, target_b=110, target_c=120)}
        with op._parameter_db() as db:
            for name, values in params.items():
                op._write_parameters(db, "login"+name, values, name == "甲")
        with patch.object(dispatch, "assignments", return_value={"4":{"甲"}, "3":{"乙"}}), \
             patch.object(dispatch, "account", side_effect=lambda n: ("login"+n, "msg"+n)), \
             patch.object(op.permission_manager, "check_user_permission", return_value=(True, "")), \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)), \
             patch.object(dispatch, "deliver", return_value="ok") as send:
            dispatch.dispatch(send=True, revision="v1")
            send.assert_called_once()
            self.assertEqual(("甲", "msg甲"), send.call_args.args[1:3])
            self.assertEqual(400, send.call_args.args[0]["items"][0]["quantity"])
            send.reset_mock()
            with op._parameter_db() as db:
                op._write_parameters(db, "login乙", params["乙"], True)
            dispatch.dispatch(send=True, only_owner="login乙")
            send.assert_called_once()
            self.assertEqual({"S3":500, "S5":600}, {i["sku"]:i["quantity"] for i in send.call_args.args[0]["items"]})
            self.assertEqual(400, dispatch.dispatch("4", test_to="乙")[0]["quantity"])
            with op._parameter_db() as db:
                op._write_parameters(db, "login甲", params["甲"], False)
            send.reset_mock()
            self.assertEqual([], dispatch.dispatch(send=True, only_owner="login甲"))
            dispatch.dispatch(send=True, revision="v0")
            send.assert_not_called()

    def test_new_targets_update_existing_card_preserving_edits_and_blocking_stale_sync(self):
        self.save(False)
        self.action(0, qty="218")
        self.payload["generation"]["operation_parameters"] = dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=100)
        self.sheet["rows"][2][6] = 550
        revised = review.plan_for_store(self.payload, "4", "运营甲", self.day)
        with patch.object(dispatch, "_check_current"), patch.object(dispatch, "patch_message") as update:
            dispatch._refresh_existing("om_card", revised, "运营甲", "ou_msg")
            dispatch._refresh_existing("om_card", revised, "运营甲", "ou_msg")
            update.assert_called_once()
            card = json.dumps(update.call_args.args[1], ensure_ascii=False)
            self.assertIn("768 件", card)
            self.assertIn("A 类 100 天", card)
            with patch.object(cards.EXECUTOR, "submit") as send:
                self.assertEqual("info", self.action(1, "sync")["toast"]["type"])
                send.assert_not_called()

    def test_delivery_dedup_and_no_automatic_retry_after_timeout(self):
        http = Mock()
        http.get.return_value.json.return_value = {"data": {"user": {"name": "测试人", "status": {"is_activated": True}}}}
        http.post.return_value.json.return_value = {"code": 0, "data": {"message_id": "om_card"}}
        with patch.object(dispatch, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(dispatch, "auth_headers", return_value={}):
            self.assertEqual("om_card", dispatch.deliver(self.plan, "测试人", "ou_msg", http))
            self.assertIn("跳过", dispatch.deliver(self.plan, "测试人", "ou_msg", http))
            self.assertEqual(1, http.post.call_count)
            http.post.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                dispatch.deliver(self.plan, "测试人", "ou_test", http)
            with self.assertRaises(review.Error):
                dispatch.deliver(self.plan, "测试人", "ou_test", http)
            self.assertEqual(2, http.post.call_count)

    def test_web_trial_sends_on_demand_with_local_sidebar_and_separate_receipt(self):
        http = Mock()
        http.get.return_value.json.return_value = {"data":{"user":{"name":"测试人","status":{"is_activated":True}}}}
        http.post.return_value.json.side_effect = [
            {"code": 0, "data": {"message_id": "om_test1"}},
            {"code": 0, "data": {"message_id": "om_test2"}},
            TimeoutError(),
        ]
        def send():
            return dispatch.deliver(self.plan, "测试人", "ou_msg", http, test_origin=cards.LOCAL_WEB_ORIGIN)
        with patch.object(dispatch, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(dispatch, "auth_headers", return_value={}):
            self.assertEqual("om_test1", send())
            self.assertEqual("om_test2", send())
            first, second = [call.kwargs["json"] for call in http.post.call_args_list]
            self.assertNotEqual(first["uuid"], second["uuid"])
            self.assertEqual("ou_msg", first["receive_id"])
            self.assertIn("模拟同步赛狐", first["content"])
            self.assertIn("sidebar-semi", first["content"])
            with self.assertRaises(TimeoutError):
                send()
            with self.assertRaisesRegex(review.Error, "上次发送回执"):
                send()
            self.assertEqual(3, http.post.call_count)
        from contextlib import closing
        with closing(cards.database()) as db:
            state = json.loads(db.execute("SELECT state FROM card_session WHERE message_id='om_test1'").fetchone()[0])
        with self.app.test_request_context(cards.SIDEBAR_PATH, method="POST",
                headers={"Origin": cards.LOCAL_WEB_ORIGIN, "X-Replenishment":"sidebar"},
                json={"key":state["sidebar"]["key"], "action":"load"}), \
             patch.object(dispatch, "account", return_value=("ou_real", "ou_msg")), \
             patch.object(op, "get_store_permissions", return_value=self.access), \
             patch.object(op, "_local_test_target", return_value=("4", "测试人")) as target:
            self.assertTrue(sidebar.sidebar_view().get_json()["trial"])
            target.return_value = ("3", "测试人")
            self.assertEqual(403, sidebar.sidebar_view()[1])

    def test_sidebar_summary_prioritizes_five_and_keeps_whole_store_quantities(self):
        items = [dict(sku=f"4-SKU{i}", quantity=100, stock=days * 10, pending=0, daily=10,
                      before=days, category="B") for i, days in enumerate([65, 60, 29, 44, 45, 30])]
        state = cards.initial_state(dict(self.plan, trial=False, items=items), origin="https://example.org")
        state.update(quantities=[150, 100, 0, 100, 100, 100], seq=4)
        elements = cards.render_card(state)["body"]["elements"]
        text = json.dumps(elements, ensure_ascii=False)
        for label in ("5 款", "550 件", "3 款", "跳过", "已改 2 款", "净变化 -50 件", "44 → **54 天**"):
            self.assertIn(label, text)
        self.assertNotIn("4-SKU0", json.dumps(elements[:-3]))
        self.assertNotIn("下一页", text)
        self.assertEqual(2, text.count('"tag": "button"'))
        self.assertEqual(["🔴 4-SKU2 · B", "🟠 4-SKU5 · B", "🟠 4-SKU3 · B", "🟡 4-SKU4 · B", "🟢 4-SKU1 · B"],
                         [row["columns"][0]["elements"][0]["content"] for row in elements[-8:-3]])
        self.assertIn("查看全部 6 款", elements[-3]["text"]["content"])
        self.assertEqual({"action": "replenishment_sync", "seq": 4}, elements[-2]["behaviors"][0]["value"])
        self.assertIn("共 5 项 550 件", elements[-2]["confirm"]["text"]["content"])
        self.assertEqual([150, 100, 0, 100, 100, 100], state["quantities"])
        state["quantities"] = [0] * 6
        self.assertEqual(1, json.dumps(cards.render_card(state)).count('"tag": "button"'))
        state["status"] = "sent"
        self.assertNotIn('"tag": "button"', json.dumps(cards.render_card(state)))

    def test_each_row_updates_in_place_without_form_or_calculate_button(self):
        card = cards.render_card(self.save())
        raw = json.dumps(card, ensure_ascii=False)
        self.assertNotIn("测算", raw)
        self.assertNotIn('"form"', raw)
        field = next(control for row in card["body"]["elements"] for col in row.get("columns", [])
                     for control in col["elements"] if control.get("element_id") == "qty_1")
        self.assertEqual("input", field["tag"])
        with patch.object(cards.EXECUTOR, "submit") as submit:
            result = cards.handle_action("om_card", "ou_msg", field["behaviors"][0]["value"], "200")
            text = json.dumps(result["card"]["data"], ensure_ascii=False)
            self.assertIn("62 天", text)
            self.assertIn("2 项 · 500 件", text)
            self.assertIn("模拟同步赛狐", text)
            self.assertIn("1 项 · 200 件", json.dumps(self.action(1, qty="0", index=0), ensure_ascii=False))
            self.assertIn("模拟完成", json.dumps(self.action(2, "sync"), ensure_ascii=False))
            submit.assert_not_called()

    def test_step_updates_days_once_and_never_goes_below_zero(self):
        self.save()
        for seq, action, expected in [(0, "plus", 62), (0, "plus", 62), (1, "minus", 56)]:
            result = self.action(seq, action)
            self.assertIn(f"38 → **{expected} 天", json.dumps(result, ensure_ascii=False))
        self.action(2, qty="23")
        self.assertIn("1 项 · 300 件", json.dumps(self.action(3, "minus"), ensure_ascii=False))
        result = self.action(4, qty="0", index=0)
        self.assertNotIn("同步赛狐", json.dumps(result, ensure_ascii=False))
        self.assertEqual("error", self.action(5, "sync")["toast"]["type"])

    def test_rejects_invalid_quantities_wrong_recipient_and_stale_sync(self):
        self.save(False)
        with patch.object(cards.EXECUTOR, "submit") as submit:
            self.assertEqual("error", self.action(0, actor="ou_other")["toast"]["type"])
            self.assertEqual("error", self.action(0, trial_only=True)["toast"]["type"])
            for invalid in ("", "-1", "1.5", "0.1", "2147483648", "1e3"):
                self.assertEqual("error", self.action(0, qty=invalid)["toast"]["type"])
            self.assertIn("card", self.action(0))
            self.assertEqual("info", self.action(0, "sync")["toast"]["type"])
            submit.assert_not_called()
            self.action(1, "sync")
            self.action(1, "sync")
            submit.assert_called_once()

    def sidebar_client(self):
        app = sidebar.trial_app()
        app.config.update(self.app.config)
        state = cards.initial_state(self.plan)
        cards.enable_sidebar(state, cards.TRIAL_ORIGIN)
        cards.save_card("om_card", "ou_msg", "测试人", state)
        key = state["sidebar"]["key"]
        client = app.test_client()

        def call(action, **values):
            return client.post(cards.SIDEBAR_PATH, base_url=cards.TRIAL_ORIGIN,
                               headers={"Origin": cards.TRIAL_ORIGIN, "X-Replenishment": "sidebar"},
                               json={"key": key, "action": action, **values})
        return state, call

    def test_sidebar_trial_updates_original_card_and_rejects_overwrite(self):
        state, call = self.sidebar_client()
        raw = json.dumps(cards.render_card(state), ensure_ascii=False)
        self.assertIn("sidebar-semi", raw)
        self.assertNotIn("回车", raw)
        self.assertEqual(403, call("load", key="a"*43).status_code)
        loaded = call("load").get_json()
        self.assertEqual([300, 150], loaded["quantities"])
        self.assertEqual([("B", 10, 180, 20), ("A", 8.1, 304, 0)],
                         [(i["sku"], i["daily"], i["stock"], i["pending"]) for i in loaded["items"]])
        with patch.object(dispatch, "patch_message") as update, patch.object(cards.EXECUTOR, "submit") as send:
            for qty in (False, 0.3, -1, None, 2147483648):
                self.assertEqual(400, call("save", seq=0, quantities=[qty, 150]).status_code)
            result = call("save", seq=0, quantities=[0, 200]).get_json()
            self.assertEqual(1, result["seq"])
            self.assertEqual(loaded["items"], result["items"])
            self.assertIn("62 天", json.dumps(update.call_args.args[1], ensure_ascii=False))
            self.assertEqual(409, call("save", seq=0, quantities=[400, 200]).status_code)
            self.assertEqual(400, call("sync", seq=1, quantities=[0, 201], confirmed=True).status_code)
            result = call("sync", seq=1, quantities=[0, 200], confirmed=True).get_json()
            self.assertIn("模拟完成", result["result"])
            send.assert_not_called()
            self.assertEqual(2, update.call_count)

    def test_local_sidebar_refuses_production_cards(self):
        plan = review.plan_for_store(self.payload, "4", "运营甲", self.day)
        state = cards.initial_state(plan)
        with self.assertRaises(ValueError):
            cards.enable_sidebar(state, cards.TRIAL_ORIGIN)
        cards.enable_sidebar(state, "https://example.org")
        cards.save_card("om_production", "ou_msg", "运营甲", state)
        _, call = self.sidebar_client()
        self.assertEqual(403, call("load", key=state["sidebar"]["key"]).status_code)

    def test_existing_manual_trial_resumes_without_sending_another_card(self):
        self.save(True)
        with patch.dict(os.environ, REPLENISHMENT_FEISHU_ON_REFRESH="0"), \
                patch.object(dispatch, "start_listener") as listener, \
                patch.object(dispatch, "schedule_notifications") as send:
            dispatch.resume_notifications(self.app)
            listener.assert_called_once_with(self.app)
            send.assert_not_called()

    def test_store_and_snapshot_changes_block_sync(self):
        state = self.save(False)
        item = dict(index=1, sku="A", operator="运营甲", quantity=200, store="4")
        with patch.object(review, "assignments", return_value={"4": {"运营甲"}}):
            for invalid in (dict(item, index=0), dict(item, store="3"), dict(item, sku="B")):
                with self.assertRaises(review.Error):
                    review.validate_confirmation(state["plan"], [invalid], self.payload, "运营甲", self.access)
            self.sheet["rows"][1][3] += 1
            with self.assertRaises(review.Error):
                review.validate_confirmation(state["plan"], [item], self.payload, "运营甲", self.access)

    def test_confirmed_values_reach_existing_sellfox_draft_and_audit_only_once(self):
        self.save(False)
        op.save_json_snapshot(op.get_shared_snapshot_path(), self.payload)
        with patch.object(cards.EXECUTOR, "submit", side_effect=lambda fn, *args: fn(*args)), \
             patch.object(dispatch, "account", return_value=("ou_login", "ou_msg")), \
             patch.object(dispatch, "patch_message") as update, \
             patch.object(op.permission_manager, "check_user_permission", return_value=(True, "")), \
             patch.object(review, "assignments", return_value={"4": {"运营甲"}}), \
             patch.object(op, "scoped_query_executor", return_value=(None, self.access)), \
             patch.object(op, "_purchase_plan_sku_map", return_value={"A": "BUY-A"}), \
             patch.object(op, "_purchase_plan_notes", return_value={}), \
             patch.object(op.purchase_audit, "_start"), patch.object(op.purchase_audit, "_write_result"), \
             patch.object(op.sellfox_purchase, "create_once", return_value=({"planNo": "P123"}, False)) as send:
            self.action(0)
            self.action(1, qty="0", index=0)
            self.action(2, "sync")
            self.action(2, "sync")
            send.assert_called_once()
            body = send.call_args.args[0]
            self.assertEqual(("运营甲", 0), (body["userName"], body["operationType"]))
            self.assertEqual([("BUY-A", 200)], [(r["sku"], r["planNum"]) for r in body["items"]])
            self.assertIn("P123", json.dumps(update.call_args.args[1]))
            self.assertEqual(62, op.load_snapshot(op.get_today_snapshot(user_name="运营甲"))["sheets"][op.base.SHEET_NAME]["rows"][1][-1])
            shared = op.load_snapshot(op.get_shared_today_snapshot())["sheets"][op.base.SHEET_NAME]["rows"]
            self.assertEqual([200, 207], shared[0][-2:])  # same SKU, another operator and store
            self.assertEqual([200, 62], shared[1][-2:])
            self.assertEqual([300, 50], shared[2][-2:])  # skipped zero

    def test_long_plans_keep_prior_edits_across_pages(self):
        self.sheet["rows"] = [["运营甲", 4, f"S{i}", 100, 0, 10, 100, 20] for i in range(9)]
        self.save()
        self.action(0, qty="200")
        self.action(1, "next")
        self.assertEqual("error", self.action(2, "minus", index=0)["toast"]["type"])
        self.action(2, qty="0", index=8)
        result = self.action(3, "prev")
        self.assertIn("8 项 · 900 件", json.dumps(result, ensure_ascii=False))
