"""Fullscreen in standalone and embedded canvases, with isolated browser storage and no model calls."""
import argparse
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def run(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 864})
        page.set_default_timeout(7000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            target = urlsplit(route.request.url)
            if target.path == "/test-nested":
                route.fulfill(content_type="text/html", body=(
                    '<iframe style="width:960px;height:720px;border:0" src="/test-embed?library"></iframe>'
                ))
            elif target.path == "/test-embed":
                allow = "fullscreen" if target.query == "native" else "fullscreen 'none'"
                query = "embed=true" if target.query == "library" else "mode=new&embed=true&workspace=a_plus"
                route.fulfill(content_type="text/html", body=(
                    f'<iframe allow="{allow}" style="width:920px;height:675px;border:0" '
                    f'src="/infinite-canvas/canvas?{query}"></iframe>'
                ))
            elif target.path.startswith("/infinite-canvas/") and not target.path.startswith("/infinite-canvas/api/"):
                route.continue_()
            else:
                route.fulfill(json={"success": True, "config": {}})

        page.route("**/*", serve)
        for nested in (False, True):
            page.goto(url + ("/test-nested" if nested else "/infinite-canvas/canvas?embed=true"))
            app = page.frame_locator("iframe").frame_locator("iframe") if nested else page
            enter = app.get_by_role("button", name="全屏", exact=True)
            leave = app.get_by_role("button", name="退出全屏", exact=True)
            expect(enter).to_be_in_viewport()
            expect(enter.locator("span", has_text="全屏")).to_be_visible()
            frames = [page.locator("iframe"), page.frame_locator("iframe").locator("iframe")] if nested else []
            original_sizes = [frame.bounding_box() for frame in frames]
            enter.click()
            expect(leave).to_be_in_viewport()
            for frame in frames:
                assert frame.bounding_box() == {"x": 0, "y": 0, "width": 1366, "height": 864}
            app.locator("main header").get_by_role("button", name="新建画布").click()
            app.get_by_role("button", name="打开画布菜单").click()
            expect(leave).to_be_in_viewport()
            app.get_by_role("menuitem", name="我的画布").click()
            expect(app.get_by_text("画布库", exact=True)).to_be_visible()
            expect(leave).to_be_in_viewport()
            app.locator("article").first.click()
            expect(app.get_by_role("button", name="打开画布菜单")).to_be_visible()
            expect(leave).to_be_in_viewport()
            assert page.evaluate("!!document.fullscreenElement") == (not nested)
            page.keyboard.press("Escape")
            expect(enter).to_be_in_viewport()
            assert [frame.bounding_box() for frame in frames] == original_sizes
            assert page.evaluate("document.fullscreenElement === null")
            if nested:
                enter.click()
                expect(leave).to_be_visible()
                with page.expect_event("framenavigated", predicate=lambda frame: "/infinite-canvas/canvas/" in frame.url):
                    app.locator("body").evaluate("() => location.reload()")
                expect(enter).to_be_in_viewport()
                assert [frame.bounding_box() for frame in frames] == original_sizes

        page.goto(url + "/infinite-canvas/canvas?mode=new")
        enter = page.get_by_role("button", name="全屏", exact=True)
        leave = page.get_by_role("button", name="退出全屏", exact=True)
        expect(enter).to_be_in_viewport()
        canvas = page.locator("main").last
        page.wait_for_function("el => el.clientWidth < 940", arg=canvas.element_handle())
        page.get_by_role("button", name="查看全部", exact=True).click()
        page.mouse.move(510, 305)
        page.mouse.wheel(0, -200)
        zoom = page.get_by_label("放大/缩小画布", exact=True)
        page.wait_for_function("el => Number(el.value) > 100", arg=zoom.element_handle())
        before = zoom.input_value()
        enter.click()
        expect(leave).to_be_in_viewport()
        assert page.evaluate("document.fullscreenElement === document.documentElement")
        page.wait_for_function("el => el.clientWidth === window.innerWidth", arg=canvas.element_handle())
        expect(zoom).to_have_value(before)
        leave.click()
        expect(enter).to_be_visible()
        assert page.evaluate("document.fullscreenElement === null")
        page.wait_for_function("el => el.clientWidth < 940", arg=canvas.element_handle())
        page.keyboard.press("f")
        expect(leave).to_be_visible()
        page.keyboard.press("Escape")
        expect(enter).to_be_visible()
        expect(zoom).to_have_value(before)
        page.get_by_title("双击修改画布名称").dblclick()
        page.keyboard.type("f")
        expect(enter).to_be_visible()
        page.keyboard.press("Enter")
        enter.click()
        expect(leave).to_be_visible()
        page.evaluate("document.exitFullscreen()")
        expect(enter).to_be_visible()
        for mode in ["native", "fallback"]:
            page.goto(url + "/test-embed?" + mode)
            app = page.frame_locator("iframe")
            frame = page.locator("iframe").first
            original = frame.bounding_box()
            nav = app.get_by_role("navigation", name="首屏工具")
            for tool in ["首屏卖点融合", "海报融合", "精准字体替换"]:
                nav.get_by_role("button", name=tool, exact=True).click()
            app.get_by_role("button", name="全屏", exact=True).click()
            exit_full = app.get_by_role("button", name="退出全屏", exact=True)
            expect(exit_full).to_be_in_viewport()
            assert page.evaluate("!!document.fullscreenElement") == (mode == "native")
            page.wait_for_function("el => el.clientWidth >= 1365", arg=frame.element_handle())
            app.get_by_role("button", name="查看全部", exact=True).click()
            cards = app.locator("[data-node-id]")
            expect(cards).to_have_count(3)
            for card in cards.all():
                expect(card).to_be_in_viewport(ratio=0.99)
                expect(card.get_by_role("button", name="生成", exact=True)).to_be_in_viewport(ratio=0.99)
            exit_full.click()
            expect(app.get_by_role("button", name="全屏", exact=True)).to_be_visible()
            assert frame.bounding_box() == original
            expect(cards).to_have_count(3)
        assert not errors, errors
        browser.close()
        print("PASS: library, project navigation, fullscreen, keyboard, native exit, nested fallback and fit all")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:5268")
    run(parser.parse_args().url.rstrip("/"))
