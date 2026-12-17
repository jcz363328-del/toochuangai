"""Isolated browser checks, with all sidebar and ERP data supplied by fixtures."""
from pathlib import Path
import unittest

from playwright.sync_api import expect, sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "templates" / "运营部" / "replenishment_sidebar.html"


class SidebarTests(unittest.TestCase):
    def test_manual_card_identifies_real_draft_and_requires_confirmation(self):
        model = dict(store="4", operator="运营甲", trial=False, manual=True, day="2026-12-17", seq=0,
                     status="editing", result="", quantities=[150], items=[
                     dict(sku="4-51B", stock=304, pending=0, daily=8.1, quantity=150)])
        calls, dialogs = [], []
        def route_sidebar(route):
            if route.request.method == "GET":
                route.fulfill(path=PAGE, content_type="text/html; charset=UTF-8")
                return
            data = route.request.post_data_json
            calls.append(data)
            if data["action"] == "sync":
                model.update(status="pending", result="正在等待赛狐回执")
            route.fulfill(json=model)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 360, "height": 620})
            page.route("**/*", route_sidebar)
            page.goto("https://sidebar.test/ai/replenishment-sidebar#fixture")
            button = page.get_by_role("button", name="同步赛狐（真实）")
            expect(page.locator("#trial")).to_have_text("手动 · 真实同步")
            def dismiss(dialog):
                dialogs.append(dialog.message)
                dialog.dismiss()
            page.once("dialog", dismiss)
            button.click()
            self.assertIn("真实采购计划", dialogs[0])
            self.assertIn("4 号店", dialogs[0])
            self.assertEqual(["load"], [call["action"] for call in calls])
            page.once("dialog", lambda dialog: dialog.accept())
            button.click()
            expect(page.locator("#status")).to_have_text("正在等待赛狐回执")
            expect(button).to_be_disabled()
            self.assertEqual(["load", "sync"], [call["action"] for call in calls])
            self.assertIs(calls[-1]["confirmed"], True)
            browser.close()

    def test_editing_does_not_need_blur_or_enter(self):
        model = dict(store="4", operator="测试运营", trial=True, day="2026-12-16", seq=0,
                     status="editing", result="", quantities=[300, 150, 3150], items=[
                         dict(sku="4-51B", stock=304, pending=0, daily=8.1, quantity=150),
                         dict(sku="4-51A", stock=418, pending=0, daily=9.9, quantity=150),
                         dict(sku="4-40B", stock=25877, pending=2001, daily=387.3, quantity=3150)])
        calls = []

        def handle(route):
            if route.request.method == "GET":
                route.fulfill(path=PAGE, content_type="text/html; charset=UTF-8")
                return
            data = route.request.post_data_json
            calls.append(data["action"])
            if data["action"] == "save":
                model.update(quantities=data["quantities"], seq=model["seq"] + 1)
            route.fulfill(json=model)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 360, "height": 620})
            page.route("**/*", handle)
            page.goto("http://sidebar.test/ai/replenishment-sidebar#fixture")
            first = page.get_by_label("4-51B 下单量")
            first.fill("200")
            expect(first).to_be_focused()
            expect(page.locator(".after").first).to_have_text("62 天", timeout=400)
            expect(page.locator("#total")).to_have_text("3,500")
            first.fill("")
            expect(page.locator("#sync")).to_be_disabled()
            expect(page.locator("#total")).to_have_text("—")
            first.fill("300")
            page.get_by_label("4-51A 下单量").fill("0")
            expect(page.locator("#total")).to_have_text("3,450")
            expect(page.locator("#count")).to_have_text("2 项下单")
            expect(page.locator("#status")).to_have_text("已与原卡一致")
            self.assertEqual([300, 0, 3150], model["quantities"])
            self.assertEqual(["load", "save"], calls)
            self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
            browser.close()
