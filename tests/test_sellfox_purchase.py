import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from integrations.sellfox import sellfox_purchase as service

class SellfoxPurchaseTests(unittest.TestCase):
    def mock_client(self, responses):
        import sys
        client = Mock()
        client._signed_params.side_effect = [
            {"access_token": "old-token", "sign": "old-sign"},
            {"access_token": "fresh-token", "sign": "fresh-sign"},
        ]
        client.session.request.side_effect = responses
        self.enterContext(patch.object(service, "get_client", return_value=client))
        self.enterContext(patch.dict(sys.modules, {"sellfox_import": Mock(API_BASE_URL="https://openapi.sellfox.com")}))
        return client

    @staticmethod
    def response(code, message="", data=None):
        response = Mock(status_code=200)
        response.json.return_value = {"code": code, "msg": message, "data": data}
        return response

    def test_explicit_expired_token_refreshes_signature_and_retries_once(self):
        client = self.mock_client([self.response(40001, "access_token 失效"),
                                   self.response(0, data={"planNo": "TEST"})])
        payload = {"items": [{"sku": "TEST", "planNum": 250}]}
        self.assertEqual({"planNo": "TEST"}, service.send_purchase(payload))
        client.invalidate_token.assert_called_once_with("old-token")
        self.assertEqual(2, client._signed_params.call_count)
        calls = client.session.request.call_args_list
        self.assertEqual(["old-sign", "fresh-sign"], [c.kwargs["params"]["sign"] for c in calls])
        self.assertTrue(all(c.kwargs["json"] is payload for c in calls))
        client.close.assert_called_once()

    def test_second_auth_rejection_stops_after_two_attempts(self):
        client = self.mock_client([self.response("40001"), self.response(40001)])
        with self.assertRaisesRegex(service.PurchaseRejected, "重新获取后仍失效"):
            service.send_purchase({"items": []})
        self.assertEqual(2, client.session.request.call_count)
        self.assertEqual(2, client.invalidate_token.call_count)
        client.close.assert_called_once()

    def test_other_business_rejection_never_refreshes_or_retries(self):
        client = self.mock_client([self.response(40014, "采购方不存在")])
        with self.assertRaisesRegex(service.PurchaseRejected, "采购方不存在"):
            service.send_purchase({"items": []})
        client.session.request.assert_called_once()
        client.invalidate_token.assert_not_called()

    def test_failed_token_renewal_does_not_send_second_create(self):
        client = self.mock_client([self.response(40001)])
        client._signed_params.side_effect = [{"access_token": "old-token"}, RuntimeError("auth unavailable")]
        with self.assertRaisesRegex(service.PurchaseRejected, "获取赛狐授权失败"):
            service.send_purchase({"items": []})
        client.session.request.assert_called_once()
        client.close.assert_called_once()

    def test_timeout_after_token_refresh_remains_uncertain_and_blocks_next_click(self):
        import requests
        client = self.mock_client([self.response(40001), requests.Timeout()])
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "ledger.sqlite"
            for _ in range(2):
                with self.assertRaises(service.PurchaseUncertain):
                    service.create_once({"userName": "test"}, ledger, request_id="confirmation",
                                        sender=service.send_purchase)
        self.assertEqual(2, client.session.request.call_count)
        client.close.assert_called_once()

    def test_success_after_auth_refresh_is_still_deduplicated(self):
        client = self.mock_client([self.response(40001), self.response(0, data={"planNo": "TEST"})])
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "ledger.sqlite"
            for reused in (False, True):
                self.assertEqual(({"planNo": "TEST"}, reused),
                    service.create_once({"userName": "test"}, ledger, request_id="confirmation",
                                        sender=service.send_purchase))
        self.assertEqual(2, client.session.request.call_count)

    def test_new_confirmation_creates_new_plan_but_retry_reuses_original(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            sender = Mock(side_effect=[["PP-1"], ["PP-2"]])
            payload = {"userName": "甲", "items": [{"sku": "A", "planNum": 100}]}
            # A prior daily-protected success must not prevent a new confirmation.
            service.create_once(payload, path, sender=Mock(return_value=["PP-OLD"]))
            self.assertEqual((["PP-1"], False), service.create_once(payload, path, request_id="first", sender=sender))
            self.assertEqual((["PP-1"], True), service.create_once(payload, path, request_id="first", sender=sender))
            self.assertEqual((["PP-2"], False), service.create_once(payload, path, request_id="second", sender=sender))
            self.assertEqual(2, sender.call_count)

    def test_manual_and_operator_cards_share_one_confirmation_even_with_different_creators(self):
        for manual_first in (True, False):
            with self.subTest(manual_first=manual_first), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "ledger.sqlite"
                sender = Mock(return_value=["PP-ONE"])
                def create(manual):
                    return service.create_once(
                        {"userName": "周俊成" if manual else "运营甲", "items": [{"sku":"A", "planNum":200}]},
                        path, request_id="store-day-operator", sender=sender,
                        confirmation_owner="运营甲" if manual else None)
                self.assertEqual((["PP-ONE"], False), create(manual_first))
                self.assertEqual((["PP-ONE"], True), create(manual_first))
                with self.assertRaises(service.PurchaseRejected):
                    create(not manual_first)
                sender.assert_called_once()

    def test_confirmation_does_not_expire_at_midnight(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            sender = Mock(return_value=["PP-1"])
            service.create_once({"userName": "甲"}, path, request_id="first", sender=sender)
            with patch.object(service, "date") as clock:
                result = service.create_once({"userName": "甲"}, path, request_id="first", sender=sender)
            self.assertEqual((["PP-1"], True), result)
            clock.today.assert_not_called()
            sender.assert_called_once()

    def test_pending_confirmation_blocks_second_send(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            payload = {"userName": "甲"}
            duplicate_sender = Mock()
            def send(_):
                with self.assertRaises(service.PurchaseUncertain):
                    service.create_once(payload, path, request_id="first", sender=duplicate_sender)
                return ["PP-1"]
            self.assertEqual((["PP-1"], False), service.create_once(payload, path, request_id="first", sender=send))
            duplicate_sender.assert_not_called()

    def test_uncertain_confirmation_blocks_changed_details_and_retries(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            sender = Mock(side_effect=service.PurchaseUncertain("等待核对"))
            payload = {"userName": "甲", "items": [{"sku": "A", "planNum": 100}]}
            for _ in range(2):
                with self.assertRaises(service.PurchaseUncertain):
                    service.create_once(payload, path, request_id="first", sender=sender)
            with self.assertRaises(service.PurchaseRejected):
                service.create_once({**payload, "items": [{"sku": "A", "planNum": 200}]}, path,
                                    request_id="first", sender=sender)
            sender.assert_called_once()

    def test_repeat_returns_original(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"ledger.sqlite"
            sender=Mock(return_value={"planNo":"TEST"})
            service.create_once({"userName":"甲"},path,sender=sender)
            result,reused=service.create_once({"userName":"甲"},path,sender=sender)
            self.assertTrue(reused)
            self.assertEqual({"planNo":"TEST"},result)
            sender.assert_called_once()

    def test_uncertainty_blocks_repeat(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"ledger.sqlite"
            sender=Mock(side_effect=TimeoutError())
            for _ in range(2):
                with self.assertRaises(service.PurchaseUncertain):
                    service.create_once({},path,sender=sender)
            sender.assert_called_once()

    def test_rejection_allows_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            sender=Mock(side_effect=[service.PurchaseRejected("invalid"),{"planNo":"TEST"}])
            path=Path(temp)/"ledger.sqlite"
            with self.assertRaises(service.PurchaseRejected):
                service.create_once({},path,sender=sender)
            result,reused=service.create_once({},path,sender=sender)
            self.assertFalse(reused)
            self.assertEqual({"planNo":"TEST"},result)

    def test_explicit_api_error_is_visible_and_not_uncertain(self):
        import sys
        client=Mock()
        client.session.request.return_value.status_code=400
        client.session.request.return_value.json.return_value={"code":40014,"msg":"采购方不存在"}
        with patch.object(service,"get_client",return_value=client), patch.dict(sys.modules,{"sellfox_import":Mock(API_BASE_URL="https://openapi.sellfox.com")}):
            with self.assertRaisesRegex(service.PurchaseRejected,"采购方不存在"):
                service.send_purchase({"items":[]})
        client.session.request.assert_called_once()

    def test_timeout_is_uncertain_without_retry(self):
        import sys,requests
        client=Mock()
        client.session.request.side_effect=requests.Timeout()
        with patch.object(service,"get_client",return_value=client), patch.dict(sys.modules,{"sellfox_import":Mock(API_BASE_URL="https://openapi.sellfox.com")}):
            with self.assertRaises(service.PurchaseUncertain):
                service.send_purchase({"items":[]})
        client.session.request.assert_called_once()

    def test_uncertain_preserves_diagnostic_on_repeat(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"ledger.sqlite"
            sender=Mock(side_effect=service.PurchaseUncertain("HTTP 502 回执异常"))
            for _ in range(2):
                with self.assertRaisesRegex(service.PurchaseUncertain,"HTTP 502"):
                    service.create_once({},path,sender=sender)
            sender.assert_called_once()
