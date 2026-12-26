"""Two browsers, two accounts, both workspaces, a real backup server and no external services."""
import argparse
import hashlib
import io
import re
import tempfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright, expect

from test_canvas_backup import serve, signature


def run(build):
    with tempfile.TemporaryDirectory() as directory, serve(Path(directory), build) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch()
        errors = []
        calls = []
        blocked = []
        def new_device():
            page = browser.new_page(viewport={"width": 1420, "height": 880})
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.set_default_timeout(9000)
            def intercept(route):
                url = urlsplit(route.request.url)
                if url.path.endswith("/api/canvas-store"):
                    calls.append((route.request.method, url.query))
                    if page in blocked:
                        return route.abort()
                    return route.continue_()
                if url.path.startswith("/infinite-canvas/") and "/api/" not in url.path:
                    return route.continue_()
                route.fulfill(json={})
            page.route("**/*", intercept)
            return page

        def visit(page, name="设计甲", space="a_plus", mode=""):
            args = {"workspace": space, "embed": "true"}
            if name:
                args.update(auth_user=name, auth_token=signature(name))
            if mode:
                args.update(mode=mode)
            page.goto(origin + "/infinite-canvas/canvas?" + urlencode(args))

        def saved(page):
            expect(page.get_by_role("button", name="已备份", exact=True)).to_be_visible(timeout=15000)

        def title(page, name):
            page.get_by_title("双击修改画布名称").dblclick()
            page.keyboard.press("Control+a")
            page.keyboard.insert_text(name)
            page.keyboard.press("Enter")
            expect(page.get_by_title("双击修改画布名称")).to_have_text(name)

        def upload(page):
            data = io.BytesIO()
            Image.new("RGB", (160, 120), "orange").save(data, format="PNG")
            page.get_by_role("navigation", name="首屏工具").get_by_role("button", name="海报融合").click()
            node = page.locator('[data-node-id="fixed-poster-fusion"]')
            node.locator('input[type="file"]').first.set_input_files(
                {"name": "poster.png", "mimeType": "image/png", "buffer": data.getvalue()})
            expect(node.get_by_text("主体海报 · 1 张").first).to_be_visible()

        def verify_image(page):
            node = page.locator('[data-node-id="fixed-poster-fusion"]')
            expect(node.get_by_text("主体海报 · 1 张").first).to_be_visible()
            page.wait_for_function("""() => [...document.querySelectorAll('[data-node-id] img')].some(
                img => img.complete && img.naturalWidth === 160)""")

        try:
            a, b = new_device(), new_device()
            visit(a, "", mode="new")
            title(a, "旧版海报")
            upload(a)
            a.wait_for_timeout(600)
            visit(a)
            a.get_by_role("button", name="导入本机旧画布").click()
            a.get_by_role("button", name="确认导入").click()
            expect(a.get_by_text("旧版海报", exact=True)).to_be_visible()
            saved(a)
            assert any(method == "POST" and "op=file" in op for method, op in calls)
            print("PASS: old anonymous project, reference and owner migration", flush=True)
            visit(a, "")
            expect(a.get_by_text("还没有画布", exact=True)).to_be_visible()
            visit(a, "设计乙")
            saved(a)
            expect(a.locator("article")).to_have_count(0)
            expect(a.get_by_text("导入本机旧画布", exact=False)).to_have_count(0)
            visit(a, space="canvas", mode="new")
            title(a, "普通画布")
            saved(a)
            visit(b, space="canvas")
            expect(b.get_by_text("普通画布", exact=True)).to_be_visible()
            expect(b.get_by_text("旧版海报", exact=True)).to_have_count(0)
            visit(b)
            b.get_by_text("旧版海报", exact=True).click()
            verify_image(b)
            saved(b)
            print("PASS: account and workspace isolation, second device restore with media", flush=True)
            calls.clear()
            blocked.append(b)
            b.reload()
            verify_image(b)
            title(b, "离线编辑")
            expect(b.get_by_text("备份待重试", exact=True)).to_be_visible(timeout=10000)
            b.reload()
            expect(b.get_by_title("双击修改画布名称")).to_have_text("离线编辑")
            verify_image(b)
            assert not any("op=file" in op or "op=project" in op for _, op in calls)
            blocked.remove(b)
            b.evaluate("window.dispatchEvent(new Event('online'))")
            saved(b)
            print("PASS: local-first offline reload, queued edit replay", flush=True)
            visit(a)
            expect(a.get_by_text("旧版海报", exact=True)).to_be_visible()
            a.get_by_text("加载服务器新版", exact=False).click()
            a.get_by_role("button", name="确认加载").click()
            saved(a)
            expect(a.get_by_text("离线编辑", exact=True)).to_be_visible()
            expect(a.get_by_text("旧版海报 · 本地副本", exact=True)).to_be_visible()
            a.get_by_text("离线编辑", exact=True).click()
            verify_image(a)
            title(a, "甲设备修改")
            saved(a)
            title(b, "乙设备修改")
            saved(b)
            c = new_device()
            visit(c)
            expect(c.get_by_text("乙设备修改", exact=True)).to_be_visible()
            expect(c.get_by_text("甲设备修改 · 其他设备副本", exact=True)).to_be_visible()
            saved(c)
            print("PASS: explicit server update and both concurrent edits preserved", flush=True)
            # A media-only cache miss should not force downloading an otherwise intact project.
            owner = hashlib.sha256("设计甲".encode()).hexdigest()
            c.evaluate("""owner => new Promise((resolve, reject) => {
                const db = indexedDB.open('infinite-canvas-' + owner);
                db.onsuccess = () => {
                    const tx = db.result.transaction('image_files', 'readwrite');
                    tx.objectStore('image_files').clear();
                    tx.oncomplete = () => { db.result.close(); resolve(); };
                    tx.onerror = reject;
                };
            })""", owner)
            calls.clear()
            c.reload()
            c.get_by_text("乙设备修改", exact=True).click()
            verify_image(c)
            assert any(method == "GET" and "op=file" in op for method, op in calls)
            assert not any(method == "GET" and "op=project" in op for method, op in calls)
            print("PASS: missing local media restored without replacing project", flush=True)
            visit(c, space="canvas")
            c.get_by_text("普通画布", exact=True).click()
            c.get_by_role("button", name="打开画布菜单").click()
            c.get_by_role("menuitem", name="删除当前画布").click()
            c.get_by_role("button", name=re.compile(r"^删\s*除$")).click()
            expect(c.get_by_text("还没有画布", exact=True)).to_be_visible()
            saved(c)
            visit(a, space="canvas")
            expect(a.get_by_text("还没有画布", exact=True)).to_be_visible()
            print("PASS: deletion reaches other device without resurrection", flush=True)
            assert not errors, errors
        except Exception:
            print("Browser errors", errors, "recent calls", calls[-8:])
            for page in browser.contexts[-1].pages:
                print(page.locator("body").inner_text()[:260])
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("build", type=Path)
    run(parser.parse_args().build)
