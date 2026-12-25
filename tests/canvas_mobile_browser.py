"""Verify mobile sizes, a separate result node, and ZIP slices against a mock image service."""
import argparse
import base64
import io
import zipfile
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def fixture(count):
    data = io.BytesIO()
    image = Image.new("RGB", (600, 450 * count))
    for i in range(count):
        image.paste((32, 95 + 15 * i, 213), (0, i * 450, 600, (i + 1) * 450))
    image.save(data, "PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()


def run(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for workspace, count in [("a_plus", 7), ("", 1)]:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(7500)
            errors, calls = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def serve(route):
                target = urlsplit(route.request.url)
                if target.path == "/infinite-canvas/api/image-feature":
                    calls.append(route.request.post_data_json)
                    route.fulfill(json={"success": True, "image": fixture(count)})
                elif target.netloc == urlsplit(url).netloc and not target.path.startswith(("/infinite-canvas/api/", "/api/", "/lashforge/api/")):
                    route.continue_()
                else:
                    route.fulfill(json={"success": True, "config": {}})

            page.route("**/*", serve)
            page.goto(url + "/infinite-canvas/canvas?workspace=" + workspace)
            page.get_by_text("还没有画布", exact=True).first.wait_for()
            source = fixture(2)
            project = page.evaluate("""async data => {
                const {useCanvasStore} = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
                const {uploadImage} = await import('/infinite-canvas/src/services/image-storage.ts');
                const image = await uploadImage(data);
                const node = {id:'source', type:'image', title:'原始成品', position:{x:420,y:180}, width:200,height:300,
                    metadata:{content:image.url, storageKey:image.storageKey, generationType:'edit', status:'success'}};
                return useCanvasStore.getState().importProject({title:'手机版测试',nodes:[node],connections:[]});
            }""", source)
            page.get_by_text("手机版测试", exact=True).first.click()
            page.wait_for_url(f"**/canvas/{project}*")
            node = page.locator('[data-node-id="source"]')
            node.click(position={"x": 55, "y": 55})
            if not workspace:
                page.get_by_role("button", name="查看图片详情", exact=True).click()
                page.get_by_role("dialog").get_by_role("button", name="生成手机版").click()
            else:
                page.get_by_role("button", name="生成手机版", exact=True).click()
            dialog = page.get_by_role("dialog", name="生成手机版")
            dialog.locator(".ant-select").first.click()
            options = page.locator(".ant-select-dropdown:visible .ant-select-item-option-content")
            expect(options).to_have_text([f"{i} 屏 · 600 × {450*i} px" for i in range(1,8)])
            options.nth(count - 1).click()
            dialog.get_by_role("button", name="生成手机版", exact=True).click()
            expect(dialog.get_by_text("手机版已作为新图片加入画布，原图保留。")).to_be_visible()
            assert calls == [{"feature":"mobile_adaptation", "mobileScreenCount":count, "images":[source]}]
            expect(page.locator("[data-node-id]")).to_have_count(2)
            expect(node).to_have_count(1)
            if count > 1:
                with page.expect_download() as download:
                    dialog.get_by_role("button", name=f"下载 {count} 张分屏图").click()
                with zipfile.ZipFile(download.value.path()) as z:
                    assert len(z.namelist()) == count
                    for i, name in enumerate(z.namelist()):
                        image = Image.open(io.BytesIO(z.read(name)))
                        assert image.size == (600,450) and image.getpixel((5,5))[:3] == (32,95+15*i,213)
            else:
                expect(dialog.get_by_text("下载 1 张分屏图")).to_have_count(0)
            assert not errors, errors
            page.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:5187")
    run(parser.parse_args().url.rstrip("/"))
