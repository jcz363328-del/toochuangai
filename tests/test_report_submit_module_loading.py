import inspect
import unittest
from unittest.mock import Mock, patch
from flask import session, request, jsonify
import app as app_module
from integrations.feishu.cloud_documents import CloudDocumentsScoringAgent
from shared_modules.reports import submission


class ReportModuleLoadingTests(unittest.TestCase):
    def test_canonical_agent_loads_and_is_cached(self):
        with patch.object(app_module, "_cloud_documents_agent", None), patch.object(app_module, "FEISHU_CONFIG", {"app_id":"test", "app_secret":"test"}):
            agent = app_module._get_cloud_documents_agent()
            self.assertIsInstance(agent, CloudDocumentsScoringAgent)
            self.assertIs(agent, app_module._get_cloud_documents_agent())
            self.assertEqual("test", agent._app_id)
            agent._http.close()

    def test_submit_passes_module_loading_without_writes_or_notifications(self):
        dependencies = {name:Mock() for name in inspect.signature(submission.api_xiaotu_report_submit).parameters}
        dependencies.update(app=app_module.app, request=request, session=session, jsonify=jsonify)
        dependencies["_get_feishu_user_access_token"] = lambda: "test-only-token"
        dependencies["_xiaotu_parse_notify_targets"] = lambda data: []
        dependencies["_xiaotu_resolve_notify_open_ids"] = lambda *args: []
        dependencies["_xiaotu_resolve_notify_names"] = lambda *args: []
        dependencies["_xiaotu_query_user_names_by_open_ids"] = lambda *args: {}
        dependencies["_xiaotu_pick_doc_for_request"] = lambda **kwargs: {"url":"https://example.invalid/docx/TEST"}
        dependencies["_xiaotu_extract_doc_token"] = lambda value: "TEST"
        dependencies["_get_cloud_documents_agent"] = app_module._get_cloud_documents_agent
        with app_module.app.test_request_context('/api/xiaotu/report_submit', method='POST', json={"doc_url":"https://example.invalid/docx/TEST"}), patch.object(app_module,"_cloud_documents_agent",None), patch.object(CloudDocumentsScoringAgent,"fetch_document_text",return_value=("","test: document unavailable")) as fetch:
            session["feishu_user_id"]="dev_MODULE_TEST"
            session["feishu_user_name"]="测试用户"
            response, status = submission.api_xiaotu_report_submit(**dependencies)
        self.assertEqual(400,status)
        self.assertEqual("test: document unavailable",response.get_json()["message"])
        fetch.assert_called_once()
        dependencies["dui_db"].assert_not_called()
        dependencies["_xiaotu_send_report_notification"].assert_not_called()

if __name__=='__main__':unittest.main()
