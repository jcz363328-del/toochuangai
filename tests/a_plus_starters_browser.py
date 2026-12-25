"""Check the embedded A+ sidebar in a fresh browser without calling a model."""

import argparse
import base64
import io
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def run(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1330, "height": 920})
        attempts = []

        def serve(route):
            target = urlsplit(route.request.url)
            if target.path == "/infinite-canvas/api/detect-public-figures":
                route.fulfill(json={"success": True, "detected": False})
            elif target.path == "/infinite-canvas/api/image-feature":
                payload = route.request.post_data_json
                attempts.append(payload)
                if len(attempts) == 1:
                    route.fulfill(json={"success": False, "message": "模拟首次失败"})
                else:
                    route.fulfill(json={"success": True, "images": payload["images"][:1]})
            elif target.netloc == urlsplit(url).netloc and ("/api/" not in target.path or target.path.startswith("/infinite-canvas/src/")):
                route.continue_()
            else:
                route.fulfill(json={})

        page.route("**/*", serve)
        page.goto(f"{url}/infinite-canvas/canvas?workspace=a_plus&embed=true&mode=new")
        nav = page.get_by_role("navigation", name="首屏工具")
        nodes = page.locator("[data-node-id]")
        expect(nav.get_by_role("button")).to_have_text(["卖点", "海报", "模特", "字体"])
        assert nav.bounding_box()["x"] < 50
        expect(nodes).to_have_count(0)
        project = page.url

        def check_modules():
            modules = page.get_by_role("button", name="功能模块", exact=True)
            modules.click()
            expect(page.get_by_role("button", name="A+版式参考实验室", exact=True)).to_be_visible()
            for tool in ("首屏自由融合", "主图生A+", "自由创作PSD", "自由创作 PSD"):
                expect(page.get_by_role("button", name=tool, exact=True)).to_have_count(0)
            modules.click()

        check_modules()

        for count, title in enumerate(("首屏卖点融合", "海报融合", "首屏风格复刻 · 替换模特", "精准字体替换"), 1):
            button = nav.get_by_role("button", name=title, exact=True)
            button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            expect(nodes).to_have_count(count)
            button.click()
            expect(nodes).to_have_count(count)
            expect(nav.locator('[aria-pressed="true"]')).to_have_count(count)
        page.mouse.click(125, 320)
        expect(nodes).to_have_count(4)
        expect(nodes.get_by_role("button", name="生成", exact=True)).to_have_count(4)
        for button in nodes.get_by_role("button", name="生成", exact=True).all():
            expect(button).to_be_in_viewport(ratio=0.999)
        boxes = [node.bounding_box() for node in nodes.all()]
        for i, box in enumerate(boxes):
            for other in boxes[:i]:
                assert abs(box["x"] - other["x"]) > box["width"] or abs(box["y"] - other["y"]) > box["height"]
        first = page.locator('[data-node-id="a-plus-workflow-start"]')
        initial_width = first.bounding_box()["width"]
        first.get_by_title("拖动移动节点，双击放大").dblclick()
        assert first.bounding_box()["width"] > initial_width
        expect(nodes).to_have_count(4)
        nav.get_by_role("button", name="首屏卖点融合").click()
        expect(nodes).to_have_count(4)
        assert abs(first.bounding_box()["width"] - initial_width) < 1

        font = nav.get_by_role("button", name="精准字体替换")
        nodes.get_by_role("button", name="删除精准字体替换").click()
        expect(nodes).to_have_count(3)
        expect(font).to_have_attribute("aria-pressed", "false")
        font.click()
        expect(nodes).to_have_count(4)
        page.wait_for_timeout(300)
        page.keyboard.press("Delete")
        expect(nodes).to_have_count(3)
        page.wait_for_timeout(300)
        page.keyboard.press("Control+z")
        expect(nodes).to_have_count(4)

        poster = nav.get_by_role("button", name="海报融合")
        poster_node = page.locator('[data-node-id="fixed-poster-fusion"]')
        selling_node = page.locator('[data-node-id="a-plus-workflow-start"]')
        poster.click()
        data = io.BytesIO()
        Image.new("RGB", (160, 120), "orange").save(data, format="PNG")
        poster_node.locator('input[type="file"]').first.set_input_files(
            {"name": "poster.png", "mimeType": "image/png", "buffer": data.getvalue()}
        )
        uploaded = nodes.get_by_text("主体海报 · 1 张").first
        expect(uploaded).to_be_visible()
        nav.get_by_role("button", name="首屏卖点融合").click()
        expect(nodes).to_have_count(4)
        expect(uploaded).to_be_visible()
        expect(selling_node.get_by_text("卖点素材 · 0/9", exact=True)).to_be_visible()
        order = nodes.get_by_role("combobox", name="卖点展示顺序（从上到下）")
        expect(order).to_have_value("产品参数 → 主要卖点")
        order.click()
        page.get_by_text("主要卖点 → 产品参数", exact=True).last.click()
        expect(order).to_have_value("主要卖点 → 产品参数")
        custom = "长度 → 弯度 → 佩戴效果"
        order.fill(custom)
        order.press("Tab")
        # Allow the project store to flush its debounced save before reopening.
        page.wait_for_timeout(1200)
        page.reload()
        expect(nav).to_be_visible()
        assert page.url == project
        expect(nodes).to_have_count(4)
        expect(nav.locator('[aria-pressed="true"]')).to_have_count(4)
        expect(uploaded).to_be_visible()
        expect(order).to_have_value(custom)
        poster.click()
        expect(uploaded).to_be_visible()
        page.set_viewport_size({"width": 1366, "height": 768})
        nav.get_by_role("button", name="首屏卖点融合").click()
        expect(order).to_have_value(custom)
        inputs = selling_node.locator('input[type="file"]')
        samples = []
        for i in range(10):
            data = io.BytesIO()
            Image.new("RGB", (80, 120), (100, 100, i * 20)).save(data, format="PNG")
            samples.append({"name": f"{i}.png", "mimeType": "image/png", "buffer": data.getvalue()})
        inputs.nth(1).set_input_files(samples[1:])
        expect(selling_node.get_by_text("卖点素材 · 9/9", exact=True)).to_be_visible()
        inputs.first.set_input_files(samples[0])
        generate = selling_node.get_by_role("button", name="生成", exact=True)
        expect(generate).to_be_enabled()
        expect(selling_node.get_by_role("img", name="首屏底稿", exact=True)).to_be_visible()
        expect(selling_node.get_by_role("img", name="卖点素材")).to_have_count(9)
        selling_node.get_by_role("button", name="展开参考图", exact=True).click()
        expect(nodes).to_have_count(14)
        selling_node.get_by_role("button", name="收起参考图", exact=True).click()
        expect(nodes).to_have_count(4)
        expect(generate).to_be_in_viewport(ratio=0.999)
        with page.expect_response("**/api/image-feature*"):
            generate.click()
        failed = nodes.filter(has_text="模拟首次失败")
        expect(failed).to_be_visible()
        with page.expect_response("**/api/image-feature*"):
            failed.get_by_role("button", name="重试", exact=True).click()
        expect(failed).to_have_count(0)
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert attempts[0]["sellingPointOrder"] == custom and attempts[0]["prompt"] == ""
        assert [base64.b64decode(image.split(",", 1)[1]) for image in attempts[0]["images"]] == [
            sample["buffer"] for sample in samples
        ]
        expect(nodes).to_have_count(5)
        poster_node.get_by_role("button", name="删除海报融合").click()
        expect(nodes).to_have_count(4)
        expect(order).to_have_value(custom)
        expect(selling_node.get_by_text("卖点素材 · 9/9", exact=True)).to_be_visible()
        page.wait_for_timeout(1200)
        page.reload()
        expect(nodes).to_have_count(4)
        expect(poster).to_have_attribute("aria-pressed", "false")
        expect(order).to_have_value(custom)
        poster.click()
        expect(nodes).to_have_count(5)
        expect(poster_node.get_by_text("主体海报 · 0 张", exact=True)).to_be_visible()
        page.goto(f"{url}/infinite-canvas/canvas?mode=new")
        page.wait_for_url("**/canvas/*")
        expect(nav).to_have_count(0)
        check_modules()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    run(parser.parse_args().url.rstrip("/"))
