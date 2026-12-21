"""Isolated browser checks, with all sidebar and ERP data supplied by fixtures."""
from pathlib import Path
import unittest

from playwright.sync_api import expect, sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "templates" / "运营部" / "replenishment_sidebar.html"


class SidebarTests(unittest.TestCase):
    def test_sales_inventory_and_pending_follow_their_sku_in_both_layouts(self):
        items = [dict(sku=f"16-{i}", stock=85660+i, pending=9210+i, daily=1342.1+i, quantity=12500)
                 for i in range(15)]
        model = dict(store="16", operator="运营甲", trial=True, day="2026-12-21", seq=0,
                     status="editing", result="", quantities=[12500]*len(items), items=items)

        def handle(route):
            if route.request.method == "GET":
                route.fulfill(path=PAGE, content_type="text/html; charset=UTF-8")
            else:
                route.fulfill(json=model)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 643, "height": 720}, color_scheme="dark")
            page.route("**/*", handle)
            page.goto("https://sidebar.test/ai/replenishment-sidebar#fixture")
            first = page.locator(".item").first
            expect(page.locator(".head span")).to_have_text(["SKU / 建议量", "日销", "库存", "下单量", "可售天数"])
            expect(first.locator(".daily b")).to_have_text("1,342.1")
            expect(first.locator(".stock b")).to_have_text("85,660")
            expect(first.locator(".pending")).to_have_text("待到货 9,210")
            expect(first.locator(".before")).to_have_text("71 →")
            for i, name in enumerate([".daily", ".stock"]):
                cell = first.locator(name).bounding_box()
                label = page.locator(".head .metric-label").nth(i).bounding_box()
                self.assertAlmostEqual(cell["x"], label["x"])
                self.assertAlmostEqual(cell["width"], label["width"])
            page.locator(".item").last.scroll_into_view_if_needed()
            self.assertAlmostEqual(0, page.locator(".head").bounding_box()["y"], delta=1)
            page.set_viewport_size({"width": 360, "height": 720})
            page.locator("#search").fill("16-14")
            match = page.locator(".item:visible")
            expect(match.locator(".metrics .label")).to_have_text(["日销", "库存"])
            expect(match.locator(".daily b")).to_have_text("1,356.1")
            expect(match.locator(".stock b")).to_have_text("85,674")
            expect(match.locator(".pending")).to_have_text("待到货 9,224")
            self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
            browser.close()

    def test_filter_batch_edit_and_whole_store_confirmation(self):
        model = dict(store="16", operator="运营甲", trial=False, day="2026-12-21", seq=0,
                     status="editing", result="", quantities=[150, 0, 200, 300], targets=dict(A=80, B=65, C=55),
                     items=[dict(sku=f"16-{i}A", stock=days*10-10, pending=10, daily=10,
                                 quantity=q, category=c) for i, (days, q, c) in enumerate(
                                     [(30, 150, "C"), (44, 100, "C"), (45, 200, "C"), (18, 300, "B")])])
        calls, dialogs = [], []

        def handle(route):
            if route.request.method == "GET":
                route.fulfill(path=PAGE, content_type="text/html; charset=UTF-8")
                return
            data = route.request.post_data_json
            calls.append(data["action"])
            if data["action"] == "save":
                model.update(quantities=data["quantities"], seq=model["seq"]+1)
            route.fulfill(json=model)

        def respond(dialog):
            dialogs.append(dialog.message)
            if "真实采购计划" in dialog.message:
                dialog.dismiss()
            else:
                dialog.accept()

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 360, "height": 650}, color_scheme="dark")
            page.route("**/*", handle)
            page.on("dialog", respond)
            page.goto("https://sidebar.test/ai/replenishment-sidebar#fixture")
            visible = page.locator(".item:visible")
            expect(visible).to_have_count(4)
            expect(visible.first.locator(".stock")).to_contain_text("待到货 10")
            self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
            self.assertLessEqual(page.locator("footer").bounding_box()["y"]+page.locator("footer").bounding_box()["height"], 651)
            page.locator("[data-filter=urgent]").click()
            expect(visible).to_have_count(3)
            page.locator("[data-filter=C]").click()
            page.locator("#search").fill("16-0a")
            expect(visible).to_have_count(1)
            page.locator("#increase").click()
            expect(page.locator("#total")).to_have_text("665")
            expect(page.locator("#sync")).to_be_enabled()
            self.assertEqual([165, 0, 200, 300], model["quantities"])
            page.locator("#search").fill("")
            page.locator("#reduce").click()
            expect(page.locator("#sync")).to_be_enabled()
            self.assertEqual([149, 0, 180, 300], model["quantities"])
            self.assertIn("2 款非零", dialogs[-1])
            page.locator("[data-filter=edited]").click()
            expect(visible).to_have_count(3)
            expect(page.locator(".item.edited")).to_have_count(3)
            page.locator("#sync").click()
            self.assertIn("原建议 750 件 · 已改 3 款 · 净变化 -121 件", dialogs[-1])
            self.assertIn("全店实际下单 3 项，共 629 件", dialogs[-1])
            self.assertNotIn("sync", calls)
            page.locator("#search").fill("missing")
            expect(page.locator("#increase")).to_be_disabled()
            page.locator("#reset").click()
            expect(page.locator("#sync")).to_be_enabled()
            self.assertEqual([150, 100, 200, 300], model["quantities"])
            expect(page.locator("#total")).to_have_text("750")
            browser.close()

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
