import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from openpyxl import load_workbook
import app as app_module
import daily_replenishment_operation as operation
from tests.test_daily_replenishment import build_sample_dataset

class PurchaseTemplateDownloadTests(unittest.TestCase):
    def test_selected_final_quantity_uses_original_template_without_calling_sellfox(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(app_module.app.config, TESTING=True, DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR=directory):
            dataset=build_sample_dataset()
            for row in dataset["rows"]: row["values"][1]="12"
            dataset["rows"][0]["values"][13]=150
            with app_module.app.app_context():
                snapshot=operation.get_shared_snapshot_path()
                operation.save_json_snapshot(snapshot, operation._sheet_payload({"main":dataset,"sheets":{}}))
            client=app_module.app.test_client()
            with client.session_transaction() as session:
                session["feishu_user_id"]="dev_TEMPLATE_TEST"
                session["feishu_user_name"]="测试采购"
            access={"read_stores":{"12"},"write_stores":{"12"},"visible_skus":{"SKU-A"},"can_write":True}
            with patch.object(operation.purchase_audit,"_start"), patch.object(operation.purchase_audit,"_write_result"), patch.object(app_module.permission_manager,"check_user_permission",return_value=(True,"test")), patch.object(operation,"scoped_query_executor",return_value=(lambda sql:[],access)), patch.object(operation,"_purchase_plan_sku_map",return_value={}), patch.object(operation,"_purchase_plan_notes",return_value={}), patch.object(operation.sellfox_purchase,"create_once",side_effect=AssertionError("must not call Sellfox")):
                response=client.post("/api/ai/daily-replenishment-operation/purchase-plan",json={"items":[{"index":0,"quantity":321,"sku":"SKU-A","store":"12"}]})
            self.assertEqual(200,response.status_code,response.get_json() if response.is_json else '')
            workbook=load_workbook(BytesIO(response.data))
            sheet=workbook['Sheet1']
            self.assertEqual('SKU-A',sheet['B2'].value)
            self.assertEqual(321,sheet['I2'].value)
            self.assertEqual(operation.PURCHASE_PLAN_WAREHOUSE,sheet['F2'].value)
            self.assertEqual('1',response.headers['X-Purchase-Plan-Rows'])
            self.assertIn('成品SKU：SKU-A',sheet['L2'].value)
            self.assertEqual(14,len(operation.PURCHASE_PLAN_HEADERS))
            response.close()

if __name__=='__main__': unittest.main()
