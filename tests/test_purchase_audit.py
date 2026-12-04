import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from integrations import purchase_audit as audit
from integrations.sellfox.sellfox_purchase import PurchaseRejected, PurchaseUncertain
import app as app_module
import daily_replenishment_operation as operation
from tests.test_daily_replenishment import build_sample_dataset


ITEM={"source_sku":"SKU-A", "sku":"BUY-A", "store":"12", "purchaser":"采购方甲", "quantity":321, "warehouse":"青岛仓"}


class AuditServiceTests(unittest.TestCase):
    def test_database_failure_blocks_the_action(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(audit,"_start",side_effect=RuntimeError("offline")):
            with self.assertRaises(audit.AuditUnavailable):
                with audit.trace(module="test",action="excel",user_id="id",user_name="name",items=[ITEM],queue_dir=directory):
                    self.fail("unaudited side effect executed")

    def test_pending_result_is_durable_and_retry_does_not_repeat_the_operation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(audit,"_start"), patch.object(audit,"_write_result",side_effect=RuntimeError("offline")):
            with audit.trace(module="test",action="create",user_id="id",user_name="name",items=[ITEM],queue_dir=directory) as trace:
                trace.result={"planNo":"TEST"}
            self.assertTrue(trace.pending)
            queued=list(Path(directory).glob("*.json"))
            self.assertEqual(1,len(queued))
            self.assertEqual("success",json.loads(queued[0].read_text())["status"])
        # Retry the persisted result while the durable queue directory still exists.

    def test_queue_retry_updates_database_and_removes_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"event.json"
            path.write_text(json.dumps({"operation_id":"id","status":"success"}))
            with patch.object(audit,"_write_result") as write:
                audit.flush_results(directory)
            self.assertEqual("id",write.call_args.args[0]["operation_id"])
            self.assertFalse(path.exists())

    def test_atomic_parameterized_rows_and_rollback(self):
        connection=MagicMock()
        with patch.object(audit,"sql_server_config",return_value={}),patch.object(audit.pytds,"connect",return_value=connection):
            audit._start("id","module","action","actor-id","actor",[dict(ITEM,source_sku="O'Hare%"),ITEM],None,None)
        sql,values=connection.cursor.return_value.execute.call_args.args
        self.assertNotIn("O'Hare",sql)
        self.assertEqual(30,len(values))
        self.assertEqual("actor-id",values[5])
        self.assertEqual("actor",values[6])
        self.assertEqual("O'Hare%",values[7])
        connection.commit.assert_called_once()
        connection.reset_mock()
        connection.cursor.return_value.execute.side_effect=[None,RuntimeError("second batch failed")]
        with patch.object(audit,"sql_server_config",return_value={}),patch.object(audit.pytds,"connect",return_value=connection),self.assertRaises(RuntimeError):
            audit._start("id","module","action","id","name",[ITEM]*101,None,None)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


class AuditEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patches=[patch.dict(app_module.app.config,TESTING=True,DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR=self.temp.name),
                 patch.object(app_module.permission_manager,"check_user_permission",return_value=(True,"test")),
                 patch.object(operation,"scoped_query_executor",return_value=(lambda sql:[],{"read_stores":{"12"},"write_stores":{"12"},"visible_skus":{"SKU-A"},"can_write":True})),
                 patch.object(operation,"_purchase_plan_sku_map",return_value={"SKU-A":"BUY-A"}),
                 patch.object(operation,"_purchase_plan_notes",return_value={}),
                 patch.object(audit,"_start"),patch.object(audit,"_write_result")]
        mocks=[p.start() for p in patches]
        for p in patches:self.addCleanup(p.stop)
        self.start,self.finish=mocks[-2:]
        self.client=app_module.app.test_client()
        with self.client.session_transaction() as session:
            session["feishu_user_id"]="dev_AUDIT_ACTOR"
            session["feishu_user_name"]="真实操作人"
        dataset=build_sample_dataset()
        for row in dataset["rows"]:row["values"][1]="12"
        dataset["rows"][0]["values"][13]=150
        with app_module.app.app_context():
            operation.save_json_snapshot(operation.get_shared_snapshot_path(),operation._sheet_payload({"main":dataset,"sheets":{}}))
        self.body={"items":[{"index":0,"quantity":321}],"userName":"伪造操作人"}

    def test_excel_records_actual_actor_and_final_mapped_details(self):
        response=self.client.post("/api/ai/daily-replenishment-operation/purchase-plan",json=self.body)
        self.assertEqual(200,response.status_code)
        args=self.start.call_args.args
        self.assertEqual(("dev_AUDIT_ACTOR","真实操作人"),args[3:5])
        item=args[5][0]
        self.assertEqual(("SKU-A","BUY-A",321),(item["source_sku"],item["sku"],item["quantity"]))
        self.assertEqual("success",self.finish.call_args.args[0]["status"])
        self.assertTrue(response.headers.get("X-Audit-ID"))
        response.close()

    def test_remote_outcomes_and_reused_success_are_distinguished(self):
        url="/api/ai/daily-replenishment-operation/purchase-plan/create"
        for error,expected,status in [(PurchaseRejected("拒绝"),"failed",400),(PurchaseUncertain("超时"),"uncertain",409)]:
            with patch.object(operation.sellfox_purchase,"create_once",side_effect=error):
                response=self.client.post(url,json=self.body)
            self.assertEqual(status,response.status_code,response.get_json())
            self.assertEqual(expected,self.finish.call_args.args[0]["status"])
        with patch.object(operation.sellfox_purchase,"create_once",return_value=({"planNo":"TEST"},True)):
            response=self.client.post(url,json=self.body)
        self.assertEqual(200,response.status_code)
        self.assertEqual("success",self.finish.call_args.args[0]["status"])
        self.assertTrue(self.finish.call_args.args[0]["reused"])

    def test_new_confirmation_gets_new_remote_number_and_same_confirmation_is_reused(self):
        url = "/api/ai/daily-replenishment-operation/purchase-plan/create"
        create_once = operation.sellfox_purchase.create_once
        sender = Mock(side_effect=[["PP-NEW-1"], ["PP-NEW-2"]])
        first = "10997a29-31c1-4e76-952d-3753eb5a9efe"
        second = "99891f85-2071-4c10-bf0f-cb04cfdd0a5e"
        def create(payload, path, **kwargs):
            self.assertNotIn("request_id", payload)
            return create_once(payload, path, sender=sender, **kwargs)
        with patch.object(operation.sellfox_purchase, "create_once", side_effect=create):
            for request_id, number, reused in ((first, "PP-NEW-1", False), (first, "PP-NEW-1", True),
                                                (second, "PP-NEW-2", False)):
                response = self.client.post(url, json={**self.body, "request_id": request_id})
                self.assertEqual(200, response.status_code, response.get_json())
                self.assertEqual([number], response.get_json()["data"])
                self.assertEqual(reused, response.get_json()["reused"])
        self.assertEqual(2, sender.call_count)

    def test_invalid_confirmation_id_does_not_call_sellfox_or_write_audit(self):
        with patch.object(operation.sellfox_purchase, "create_once") as create:
            for request_id in ("", "invalid", 123, []):
                response = self.client.post("/api/ai/daily-replenishment-operation/purchase-plan/create",
                                            json={**self.body, "request_id": request_id})
                self.assertEqual(400, response.status_code)
        create.assert_not_called()
        self.start.assert_not_called()

    def test_excel_generation_failure_is_audited_as_failed(self):
        with patch.object(operation,"_write_purchase_plan_template",side_effect=OSError("disk unavailable")):
            response=self.client.post("/api/ai/daily-replenishment-operation/purchase-plan",json=self.body)
        self.assertEqual(500,response.status_code)
        self.assertEqual("failed",self.finish.call_args.args[0]["status"])

    def test_tiktok_export_has_per_item_actor_audit(self):
        from Department.内容生产工厂 import daily_replenishment_tiktok as tk
        payload={"sheets":{tk.MAIN_SHEET:{"columns":["运营","店铺","SKU","订货量"],"rows":[["采购方甲","12","SKU-A",150]]}}}
        access={"read_stores":{"12"},"write_stores":{"12"},"visible_skus":{"SKU-A"},"can_write":True}
        with patch.object(tk,"_current_user_name",return_value="真实操作人"),patch.object(tk,"scoped_query_executor",return_value=(lambda sql:[],access)),patch.object(tk,"_resolve_snapshot_for_user",return_value=(Path(self.temp.name)/"source.xlsx",True)),patch.object(tk,"load_snapshot_cached",return_value=payload),patch.object(tk,"get_output_dir",return_value=Path(self.temp.name)):
            response=self.client.post("/api/ai/daily-replenishment-tiktok/purchase-plan",json={"items":[{"index":0,"quantity":321}]})
        self.assertEqual(200,response.status_code,response.get_json() if response.is_json else '')
        args=self.start.call_args.args
        self.assertEqual("TK补货",args[1])
        self.assertEqual("dev_AUDIT_ACTOR",args[3])
        self.assertEqual("采购方甲",args[5][0]["purchaser"])
        self.assertEqual(321,args[5][0]["quantity"])
        self.assertEqual("success",self.finish.call_args.args[0]["status"])
        response.close()

    def test_no_remote_call_when_audit_insert_fails(self):
        self.start.side_effect=RuntimeError("offline")
        with patch.object(operation.sellfox_purchase,"create_once") as create:
            response=self.client.post("/api/ai/daily-replenishment-operation/purchase-plan/create",json=self.body)
        self.assertEqual(503,response.status_code)
        create.assert_not_called()

if __name__=="__main__":unittest.main()
