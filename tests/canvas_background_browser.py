"""Exercise local saves and progressive recovery while real backup routes are held open."""
import argparse
import io
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import requests
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from test_canvas_backup import headers, serve, signature


def run(build, workspace):
    print("Testing", workspace, flush=True)
    with tempfile.TemporaryDirectory() as directory, serve(Path(directory), build) as origin, sync_playwright() as pw:
        user = "后台缓存测试"
        endpoint = origin + f"/infinite-canvas/api/canvas-store?workspace={workspace}&op="
        auth = headers(user)
        data = io.BytesIO()
        Image.new("RGB", (160, 120), "teal").save(data, format="PNG")
        nodes = []
        for i in range(80):
            key = f"image:test{i % 8}"
            if i < 8:
                requests.post(endpoint + "file&key=" + key, headers={**auth, "Content-Type": "image/png"},
                              data=data.getvalue(), timeout=4).raise_for_status()
            nodes.append(dict(id=f"n{i}", type="image", title=f"成图{i}", width=160, height=120,
                              position=dict(x=260 + (i % 8) * 210, y=180 + (i // 8) * 170),
                              metadata=dict(content="blob:old-device", storageKey=key, status="success",
                                            prompt="合成测试" * 800)))
        for name in ("open", "other"):
            project = dict(id=name, title=name, createdAt="2026-01-01", updatedAt="2026-01-01",
                           nodes=nodes if name == "open" else [], connections=[], chatSessions=[],
                           activeChatId=None, backgroundMode="lines", showImageInfo=False,
                           viewport=dict(x=0, y=0, k=1))
            requests.post(endpoint + "project", headers=auth, timeout=5,
                          json={"id": name, "project": project, "base": ""}).raise_for_status()

        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(8000)
        calls, held, errors = [], [], []
        page.on("pageerror", lambda err: errors.append(str(err)))
        hold = {"file", "other"}

        def route_request(route):
            url = urlsplit(route.request.url)
            if url.path.endswith("/api/canvas-store"):
                params = parse_qs(url.query)
                op, key = params["op"][0], params.get("key", [""])[0]
                calls.append((route.request.method, op, key))
                if route.request.method == "GET" and (op in hold or key in hold):
                    held.append(route)
                    return
                return route.continue_()
            if url.path.startswith("/infinite-canvas/") and "/api/" not in url.path:
                return route.continue_()
            route.fulfill(json={})

        def release():
            hold.clear()
            while held:
                held.pop().continue_()

        page.route("**/*", route_request)
        url = origin + "/infinite-canvas/canvas/open?" + urlencode(
            dict(workspace=workspace, embed="true", auth_user=user, auth_token=signature(user)))
        try:
            page.goto(url)
            title = page.get_by_title("双击修改画布名称")
            expect(title).to_have_text("open")
            node = page.locator('[data-node-id="n0"]')
            expect(node.get_by_text("正在加载图片…")).to_be_visible()
            title.dblclick()
            page.keyboard.press("Control+a")
            page.keyboard.insert_text("慢网编辑")
            page.keyboard.press("Enter")
            box = node.bounding_box()
            x, y = box["x"] + 40, box["y"] + 55
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 65, y + 30, steps=32)
            page.mouse.up()
            expect(page.get_by_role("button", name="已备份", exact=True)).to_be_visible()
            assert ("GET", "project", "other") in calls
            assert 1 <= sum(op == "file" for _, op, _ in calls) <= 3
            assert sum((method, op) == ("POST", "project") for method, op, _ in calls) == 1, calls
            remote = requests.get(endpoint + "project&key=open", headers=auth, timeout=3).json()["project"]
            assert remote["title"] == "慢网编辑"
            assert remote["nodes"][0]["position"]["x"] > 300
            assert len(remote["nodes"]) == 80
            print("PASS: edited, dragged and backed up 80 nodes with another project and images stalled", flush=True)
            release()
            page.wait_for_function("""() => {
                const images = [...document.querySelectorAll('[data-node-id] img')];
                return images.length >= 8 && images.every(img => img.complete && img.naturalWidth === 160);
            }""")
            assert abs(node.bounding_box()["x"] - box["x"] - 65) < 3
            page.wait_for_timeout(1600)
            assert len([1 for _, op, _ in calls if op == "file"]) == 8, calls
            assert sum((method, op) == ("POST", "project") for method, op, _ in calls) == 1, calls
            print("PASS: deduplicated 8 assets, no extra backup or lost motion when images arrive", flush=True)
            page.keyboard.press("Control+z")
            page.wait_for_function("""x => Math.abs(document.querySelector('[data-node-id="n0"]').getBoundingClientRect().x - x) < 3""", arg=box["x"])
            expect(node.locator("img").first).to_be_visible()
            page.keyboard.press("Control+Shift+z")
            page.wait_for_function("""x => Math.abs(document.querySelector('[data-node-id="n0"]').getBoundingClientRect().x - x) < 3""", arg=box["x"] + 65)
            expect(page.get_by_role("button", name="已备份", exact=True)).to_be_visible()
            print("PASS: undo and redo still target the drag, retaining the downloaded image", flush=True)
            calls.clear()
            hold.add("index")
            page.reload()
            expect(title).to_have_text("慢网编辑")
            page.wait_for_function("""() => document.querySelector('[data-node-id="n0"] img')?.naturalWidth === 160""")
            page.wait_for_timeout(350)
            assert held and all(op == "index" for _, op, _ in calls), calls
            release()
            expect(page.get_by_role("button", name="已备份", exact=True)).to_be_visible()
            assert not errors, errors
            print("PASS: local library and image ready with the index request pending", flush=True)
        except Exception:
            print("Browser errors:", errors, "calls:", calls[-15:], page.locator("body").inner_text()[:200])
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("build", type=Path)
    for workspace in ("a_plus", "canvas"):
        run(parser.parse_args().build, workspace)
