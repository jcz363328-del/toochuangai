"""Local Vite regression for drawing on a canvas node, using references and submitting without model calls."""
import argparse
import base64
import io
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def png(color, size=(240, 420)):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, format="PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()


def run(url):
    images = [png("plum"), png("lightblue"), png("orange"), png("beige", (420, 240))]
    requests = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            target = urlsplit(route.request.url)
            if target.path == "/infinite-canvas/api/image-feature":
                requests.append(route.request.post_data_json)
                if requests[-1]["feature"] == "seedream_layers":
                    layout = {"id": "layer-0", "x": 0, "y": 0, "width": 240, "height": 420, "visible": True, "locked": True}
                    route.fulfill(json={"success": True, "images": [images[3]], "layers": [{"z_index": 0, "name": "底图"}],
                                        "layerDocument": {"version": 1, "width": 240, "height": 420, "layers": [layout]}})
                    return
                route.fulfill(json={"success": True, "images": [images[0]]})
            elif target.netloc == urlsplit(url).netloc and not target.path.startswith(("/infinite-canvas/api/", "/api/", "/lashforge/api/")):
                route.continue_()
            else:
                route.fulfill(json={"success": True, "detected": False, "config": {}})

        page.route("**/*", serve)
        page.goto(url + "/infinite-canvas/canvas?workspace=a_plus")
        page.get_by_text("还没有画布", exact=True).first.wait_for()
        import_project = """async images => {
            const { useCanvasStore } = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
            const { uploadImage } = await import('/infinite-canvas/src/services/image-storage.ts');
            const nodes = await Promise.all(images.map(async (data, i) => {
                const image = await uploadImage(data);
                return {id: 'photo-'+i, type:'image', title:'image.png', position:{x: 300+i*195, y:90}, width:i===3?170:110, height:i===3?110:170,
                    metadata:{content:image.url, storageKey:image.storageKey, status:'success',
                        ...(i===0 ? {imageFunction:'poster_fusion',generationType:'edit',prompt:'原来的生图要求'} : i===3 ? {generationType:'edit'} : {})}};
            }));
            return useCanvasStore.getState().importProject({title:"标记编辑测试", nodes, connections:[
                {id:'a',fromNodeId:'photo-1',toNodeId:'photo-0',isOutput:false},
                {id:'b',fromNodeId:'photo-0',toNodeId:'photo-2'},
                {id:'result',fromNodeId:'photo-0',toNodeId:'photo-3'},
            ]});
        }"""
        project = page.evaluate(import_project, images)
        page.get_by_text("标记编辑测试", exact=True).first.click()
        page.wait_for_url(f"**/canvas/{project}*")
        node = page.locator('[data-node-id="photo-0"]')
        node.click(position={"x": 35, "y": 60})
        toolbar = page.get_by_role("toolbar", name="图片工具栏")
        expect(toolbar.get_by_text("局部编辑", exact=True)).to_have_count(0)
        expect(node.get_by_role("combobox")).to_have_count(0)
        edit = toolbar.get_by_role("button", name="任意坐标编辑", exact=True)
        separate = toolbar.get_by_role("button", name="图层分离", exact=True)
        expect(edit).to_be_in_viewport(ratio=0.99)
        expect(separate).to_be_in_viewport(ratio=0.99)
        original_box = node.bounding_box()
        edit.click()
        panel = node.locator("[data-canvas-scroll]")
        expect(panel).to_be_visible()
        expect(panel.get_by_role("combobox")).to_have_count(2)
        for index, label in enumerate(["原图", "参考图1", "参考图2"]):
            expect(page.locator(f'[data-node-id="photo-{index}"]').get_by_text(label, exact=True).first).to_be_visible()
            expect(panel.get_by_role("button", name="插入"+label)).to_be_visible()
        expect(panel.get_by_role("button", name="插入参考图3")).to_have_count(0)
        image_area = node.locator('svg[aria-label="在原图上绘制编辑标记"]')
        expect(image_area).to_be_in_viewport(ratio=0.999)
        expect(panel.get_by_alt_text("待标记原图")).to_have_count(0)
        expect(panel.locator('svg[aria-label="在原图上绘制编辑标记"]')).to_have_count(0)
        expect(node.get_by_alt_text("待标记原图")).to_have_count(1)
        photo = image_area.bounding_box()
        assert abs(photo["width"] / photo["height"] - 240 / 420) < 0.001
        assert photo["width"] < node.bounding_box()["width"] - 15
        assert photo["x"] + photo["width"] < panel.bounding_box()["x"]
        initial_size = node.bounding_box()["width"]
        dock = panel.bounding_box()
        image_area.hover()
        page.mouse.wheel(0, 200)
        page.wait_for_function("([el, width]) => el.getBoundingClientRect().width < width - 5", arg=[node.element_handle(), initial_size])
        assert abs(panel.bounding_box()["x"] - dock["x"]) < 1
        assert panel.evaluate("el => el.scrollTop") == 0
        start = node.bounding_box()
        page.mouse.down(button="middle")
        page.mouse.move(520, 390, steps=4)
        page.mouse.up(button="middle")
        page.wait_for_function("([el,x]) => Math.abs(el.getBoundingClientRect().x - x) > 10", arg=[node.element_handle(), start["x"]])
        assert abs(panel.bounding_box()["x"] - dock["x"]) < 1
        photo = image_area.bounding_box()
        start = node.bounding_box()

        def draw(tool, shape, count=1):
            panel.get_by_role("button", name=tool).click()
            page.mouse.move(photo["x"] + 0.2 * photo["width"], photo["y"] + 0.3 * photo["height"])
            page.mouse.down()
            page.mouse.move(photo["x"] + 0.75 * photo["width"], photo["y"] + 0.8 * photo["height"], steps=6)
            page.mouse.up()
            expect(image_area.locator(shape)).to_have_count(count)
            assert node.bounding_box() == start

        for tool, shape in [("箭 头", "polyline"), ("圈 选", "ellipse"), ("画 笔", "polyline")]:
            draw(tool, shape)
            panel.get_by_role("button", name="撤 销").click()
            expect(image_area.locator(shape)).to_have_count(0)
        panel.get_by_role("button", name="点 选").click()
        image_area.click(position={"x": photo["width"] / 2, "y": photo["height"] / 2})
        expect(image_area.locator("circle")).to_have_count(1)
        region = panel.get_by_role("textbox", name="标记 1 的编辑要求")
        region.fill("改为")
        panel.get_by_role("button", name="插入参考图2").click()
        expect(region).to_have_value("改为参考图2")
        main = panel.locator("textarea")
        main.fill("@")
        menu = page.locator("[data-canvas-resource-mention-menu]")
        expect(menu.get_by_text("参考图2", exact=True)).to_be_visible()
        menu.get_by_text("参考图2", exact=True).click()
        expect(main).to_have_value("参考图2 ")
        main.fill("颜色用")
        panel.get_by_role("button", name="插入参考图1").click()
        expect(main).to_have_value("颜色用参考图1")
        panel.get_by_text("输入坐标", exact=True).click()
        coords = panel.get_by_role("textbox", name="编辑坐标")
        coords.fill("120,1000")
        expect(panel.get_by_role("button", name="添加标记")).to_be_disabled()
        coords.fill("480，650，120，200")
        coords.press("Enter")
        note2 = panel.get_by_role("textbox", name="标记 2 的编辑要求")
        note2.fill("替换框内文案")
        draw("框 线", "rect", 2)
        expect(image_area.locator("rect")).to_have_count(2)
        page.get_by_role("button", name="全屏", exact=True).click()
        expect(page.get_by_role("button", name="退出全屏", exact=True)).to_be_visible()
        expect(note2).to_have_value("替换框内文案")
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="全屏", exact=True)).to_be_visible()
        expect(image_area.locator("rect")).to_have_count(2)
        expect(note2).to_have_value("替换框内文案")
        separate.click()
        expect(image_area).to_have_count(0)
        expect(panel.get_by_role("spinbutton", name="最多图片数（含底图）")).to_have_value("30")
        expect(panel.get_by_alt_text("待标记原图")).to_have_count(0)
        expect(panel.get_by_role("button", name="生成", exact=True)).to_be_enabled()
        expect(panel.locator("textarea")).to_have_value("")
        edit.click()
        expect(image_area.locator("rect")).to_have_count(2)
        expect(note2).to_have_value("替换框内文案")
        expect(main).to_have_value("颜色用参考图1")
        page.set_viewport_size({"width": 710, "height": 768})
        expect(image_area).to_be_in_viewport(ratio=0.999)
        page.wait_for_function("([svg,dock]) => svg.getBoundingClientRect().bottom < dock.getBoundingClientRect().top", arg=[image_area.element_handle(), panel.element_handle()])
        panel.evaluate("el => el.scrollTop = 0")
        panel.get_by_text("参考图 · 2/8 张", exact=True).click()
        old_inner = image_area.bounding_box()
        page.mouse.wheel(0, 700)
        page.wait_for_function("(el) => el.scrollTop > 0", arg=panel.element_handle())
        assert old_inner == image_area.bounding_box()
        generate = panel.get_by_role("button", name="生成", exact=True)
        expect(generate).to_be_in_viewport(ratio=0.999)
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_function("([el,width]) => Math.abs(el.getBoundingClientRect().width - width) < 1", arg=[node.element_handle(), initial_size])
        with page.expect_response("**/api/image-feature*"):
            generate.click()
        result = page.get_by_alt_text("任意坐标编辑结果", exact=True)
        expect(result).to_be_in_viewport(ratio=0.999)
        expect(page.locator('[data-node-id]')).to_have_count(5)
        assert result.bounding_box()["x"] + result.bounding_box()["width"] < panel.bounding_box()["x"]
        other = page.locator('[data-node-id="photo-3"]').bounding_box()
        assert result.bounding_box()["x"] > other["x"] + other["width"]
        assert requests[0]["images"] == images[:3]
        assert requests[0]["prompt"] == "颜色用参考图1"
        assert requests[0]["feature"] == "seedream_mark_edit"
        assert requests[0]["seedream"]["regionNotes"] == {"0": "改为参考图2", "1": "替换框内文案"}
        assert requests[0]["seedream"]["marks"][1] == {"type": "rect", "points": [[120, 200], [480, 650]]}
        marks = requests[0]["seedream"]["marks"]
        assert len(marks) == 3 and marks[0]["type"] == "point" and marks[2]["type"] == "rect"
        assert all(abs(v - 500) < 6 for v in marks[0]["points"][0]), marks
        for actual, expected in zip(marks[2]["points"], [[200, 300], [750, 800]]):
            assert all(abs(v - e) < 6 for v, e in zip(actual, expected)), marks
        original = page.evaluate("""async () => {
            const { useCanvasStore } = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
            return useCanvasStore.getState().projects[0].nodes.find(n=>n.id==="photo-0").metadata;
        }""")
        assert original["imageFunction"] == "poster_fusion" and original["prompt"] == "原来的生图要求"
        expect(panel.get_by_text("参考图 · 2/8 张")).to_be_visible()
        panel.get_by_role("button", name="适应原图").click()
        assert abs(node.bounding_box()["width"] - initial_size) < 1
        panel.get_by_role("button", name="退出编辑").click()
        expect(image_area).to_have_count(0)
        expect(node.locator("img")).to_have_count(1)
        assert node.bounding_box() == original_box
        assert not errors, errors

        # Ordinary canvas: edit a previous output, then split it without sending any of the links.
        page.goto(url + "/infinite-canvas/canvas")
        page.get_by_text("还没有画布", exact=True).first.wait_for()
        project = page.evaluate(import_project, images)
        page.get_by_text("标记编辑测试", exact=True).first.click()
        page.wait_for_url(f"**/canvas/{project}*")
        node = page.locator('[data-node-id="photo-3"]')
        panel = node.locator("[data-canvas-scroll]")
        generate = panel.get_by_role("button", name="生成", exact=True)
        node.click(position={"x": 35, "y": 60})
        edit.click()
        page.set_viewport_size({"width": 960, "height": 768})
        image_area = node.locator('svg[aria-label="在原图上绘制编辑标记"]')
        expect(image_area).to_be_in_viewport(ratio=0.999)
        photo = image_area.bounding_box()
        assert abs(photo["width"] / photo["height"] - 420 / 240) < 0.001
        panel.get_by_role("button", name="点 选").click()
        image_area.dblclick(position={"x": 3, "y": 3})
        expect(image_area.locator("circle")).to_have_count(2)
        expect(page.get_by_role("dialog")).to_have_count(0)
        panel.get_by_role("button", name="清 空").click()
        expect(image_area.locator("circle")).to_have_count(0)
        expect(panel.get_by_alt_text("待标记原图")).to_have_count(0)
        expect(toolbar.get_by_role("button", name="配置快捷工具")).to_be_in_viewport(ratio=0.99)
        expect(panel.get_by_text("参考图 · 0/8 张")).to_be_visible()
        with page.expect_file_chooser() as choose:
            toolbar.get_by_role("button", name="添加参考图").click()
        choose.value.set_files({"name": "ref.png", "mimeType": "image/png", "buffer": base64.b64decode(images[1].split(",")[1])})
        expect(panel.get_by_text("参考图 · 1/8 张")).to_be_visible()
        panel.locator("textarea").fill("换成参考图1里的款式")
        with page.expect_response("**/api/image-feature*"):
            generate.click()
        assert requests[-1]["feature"] == "seedream_mark_edit"
        assert requests[-1]["images"] == [images[3], images[1]]
        node.click(position={"x": 35, "y": 60})
        separate.click()
        with page.expect_response("**/api/image-feature*"):
            generate.click()
        assert requests[-1]["feature"] == "seedream_layers"
        assert requests[-1]["images"] == [images[3]]
        assert not requests[-1]["prompt"]
        expect(page.get_by_role("dialog", name="图层画布")).to_have_count(0)
        expect(node.get_by_role("region", name="图层画布")).to_be_visible()
        expect(node.locator('iframe[title="图层编辑器"]')).to_be_visible()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:5187")
    run(parser.parse_args().url.rstrip("/"))
