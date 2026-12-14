"""Check the embedded A+ sidebar in a fresh browser without calling a model."""

import argparse
import io
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def run(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1330, "height": 920})

        def serve(route):
            target = urlsplit(route.request.url)
            if target.netloc == urlsplit(url).netloc and "/api/" not in target.path:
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

        for title in ("首屏卖点融合", "首屏风格复刻 · 替换模特", "精准字体替换", "海报融合"):
            button = nav.get_by_role("button", name=title, exact=True)
            button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            expect(nodes).to_have_count(1)
            button.click()
            expect(nodes).to_have_count(0)

        poster = nav.get_by_role("button", name="海报融合")
        poster.click()
        data = io.BytesIO()
        Image.new("RGB", (160, 120), "orange").save(data, format="PNG")
        nodes.locator('input[type="file"]').first.set_input_files(
            {"name": "poster.png", "mimeType": "image/png", "buffer": data.getvalue()}
        )
        uploaded = nodes.get_by_text("主体海报 · 1 张").first
        expect(uploaded).to_be_visible()
        nav.get_by_role("button", name="首屏卖点融合").click()
        expect(nodes).to_have_count(1)
        expect(nodes.get_by_text("卖点素材 · 0/9 张")).to_be_visible()
        # Allow the project store to flush its debounced save before reopening.
        page.wait_for_timeout(1200)
        page.reload()
        expect(nav).to_be_visible()
        assert page.url == project
        expect(nodes).to_have_count(0)
        expect(nav.locator('[aria-pressed="true"]')).to_have_count(0)
        poster.click()
        expect(uploaded).to_be_visible()
        page.goto(f"{url}/infinite-canvas/canvas?mode=new")
        page.wait_for_url("**/canvas/*")
        expect(nav).to_have_count(0)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    run(parser.parse_args().url.rstrip("/"))
