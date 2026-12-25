"""Interactive layer editor regression using local Vite and synthetic images (no model calls).

Start Vite with VITE_BASE=/infinite-canvas/, then run with --url http://127.0.0.1:3013.
"""
import argparse
import base64
import io
import json
import re
from pathlib import Path
import tempfile
import time
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright, expect


def png(size, color):
    output = io.BytesIO()
    image = Image.new('RGBA', size, color)
    if color in ('blue', 'red'):
        image.paste((0, 0, 0, 0), (0, 0, 14, 14))
    image.save(output, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()


def run(url):
    editor = Path(__file__).resolve().parents[1] / 'Department/视觉设计部/xiaoha/features/seedream_layer_editor'
    result = {
        'images': [png((400, 300), 'white'), png((80, 60), 'red'), png((80, 60), 'blue')],
        'layers': [{'z_index': 0, 'name': '底图'}, {'z_index': 1, 'name': '红色商品'}, {'z_index': 2, 'name': '蓝色装饰'}],
        'layerDocument': {'version': 1, 'width': 400, 'height': 300, 'layers': [
            {'id': 'layer-0', 'x': 0, 'y': 0, 'width': 400, 'height': 300, 'visible': True, 'locked': True},
            {'id': 'layer-1', 'x': 20, 'y': 30, 'width': 80, 'height': 60, 'visible': True, 'locked': False},
            {'id': 'layer-2', 'x': 40, 'y': 40, 'width': 80, 'height': 60, 'visible': True, 'locked': False},
        ]},
    }
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
        page = context.new_page()
        def wait_for_async(predicate):
            for _ in range(100):
                if page.evaluate(predicate):
                    return
                time.sleep(0.05)
            raise AssertionError('Browser state did not persist in time')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def api(route):
            path = urlsplit(route.request.url).path
            prefix = '/infinite-canvas/api/layer-editor/'
            if path == '/infinite-canvas/api/image-feature':
                assert route.request.post_data_json["feature"] == 'seedream_layers'
                route.fulfill(json={'success': True, **result})
            elif path.startswith(prefix):
                asset = path[len(prefix):]
                mime = 'text/html' if asset.endswith('.html') else 'text/css' if asset.endswith('.css') else 'text/javascript'
                route.fulfill(body=(editor / asset).read_bytes(), content_type=mime)
            else:
                route.fulfill(json={'success': True, 'config': {}})

        page.route('**/infinite-canvas/api/**', api)
        page.goto(url + '/infinite-canvas/canvas?workspace=a_plus')
        page.wait_for_function("document.querySelector('main') !== null")
        wait_for_async("""async () => {
            const { useCanvasStore } = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
            return useCanvasStore.getState().hydrated;
        }""")
        project_id = page.evaluate("""async (result) => {
            const { useCanvasStore } = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
            const { uploadImage } = await import('/infinite-canvas/src/services/image-storage.ts');
            const image = await uploadImage(result.images[0]);
            const node = { id: 'layer-source', type: 'image', title: '待分层', position: {x: 200,y: 120}, width: 300,height: 225,
                metadata: { content: image.url, storageKey: image.storageKey, status: 'success' } };
            return useCanvasStore.getState().importProject({title: '图层编辑回归', nodes: [node], connections: []});
        }""", result)
        # Wait for the application's debounced persistence before navigating.
        wait_for_async("""async () => {
            const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
            return (await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'))?.includes('layer-source');
        }""")
        page.goto(url + f'/infinite-canvas/canvas/{project_id}?workspace=a_plus')

        page.set_default_timeout(8000)
        source = page.locator('[data-node-id="layer-source"]')
        source.click(position={'x': 80, 'y': 80})
        page.get_by_role('button', name='图层分离', exact=True).click()
        expect(source.get_by_role('button', name='生成', exact=True)).to_be_visible()
        initial = source.bounding_box()
        original_src = source.locator('img').first.get_attribute('src')
        source.get_by_role('button', name='生成', exact=True).click()
        tools = page.get_by_role('region', name='图层画布')
        editing = page.locator('[data-node-id]').filter(has=tools)
        expect(editing).to_have_attribute('data-node-id', 'layer-source')
        expect(page.locator('[data-node-id]')).to_have_count(1)
        assert editing.bounding_box() == initial
        actions = tools.get_by_role('group', name='元素操作')
        def button(name):
            return tools.get_by_role('button', name=re.compile(r'^' + r'\s*'.join(name) + '$'))
        def field(name):
            return tools.get_by_role('spinbutton', name=('图层 ' if name.startswith(('X', 'Y')) else '图层') + name)
        def expect_number(name, value, tolerance=1):
            page.wait_for_function('([el,value,tolerance]) => Math.abs(Number(el.value)-value)<tolerance',
                                   arg=[field(name).element_handle(), value, tolerance])
        browse = tools.get_by_role('button', name='图层列表 · 3')
        def open_editor(reopen=True):
            if reopen:
                page.locator(f'[data-node-id="{output_id}"]').click()
                expect(editing).to_have_attribute('data-node-id', output_id)
            expect(page.get_by_role('dialog', name='图层画布')).to_have_count(0)
            expect(editing.locator('iframe[title="图层编辑器"]')).to_have_count(1)
            frame = page.frame_locator('iframe[title="图层编辑器"]')
            expect(frame.locator('#layer-count')).to_have_text('3')
            expect(tools.get_by_role('button', name='保存到画布', exact=True)).to_be_enabled()
            return frame

        frame = open_editor(False)
        expect(actions).to_have_count(0)
        expect(tools.get_by_role('list', name='图层列表')).to_have_count(0)
        stage = frame.locator('#stage').bounding_box()
        assert abs(stage['x'] + stage['width']/2 - initial['x'] - initial['width']/2) < 1
        assert abs(stage['width'] - 40 - initial['width']) < 20
        assert tools.bounding_box()['x'] > stage['x'] + stage['width']
        page.mouse.move(stage['x'] + stage['width']/2, stage['y'] + stage['height']/2)
        page.mouse.wheel(0, 200)
        page.wait_for_function('([el, w]) => el.getBoundingClientRect().width < w - 5', arg=[editing.element_handle(), initial['width']])
        before_pan = editing.bounding_box()
        page.mouse.down(button='middle')
        page.mouse.move(stage['x'] + stage['width']/2 + 40, stage['y'] + stage['height']/2 + 15, steps=5)
        page.mouse.up(button='middle')
        page.wait_for_function('([el, x]) => el.getBoundingClientRect().x > x + 20', arg=[editing.element_handle(), before_pan['x']])
        expect(actions).to_have_count(0)
        tools.get_by_role('button', name='适应原图').click()
        page.wait_for_function('([el, w]) => Math.abs(el.getBoundingClientRect().width - w) < 1', arg=[editing.element_handle(), initial['width']])
        scale = min((stage['width']-40)/400, (stage['height']-40)/300)
        def point(x, y):
            return stage['x']+stage['width']/2+(x-200)*scale, stage['y']+stage['height']/2+(y-150)*scale
        def drag(x1, y1, x2, y2):
            page.mouse.move(*point(x1, y1))
            page.mouse.down()
            page.mouse.move(*point(x2, y2), steps=10)
            page.mouse.up()
        # A transparent patch of the blue layer exposes the red one below.
        page.mouse.click(*point(46, 48))
        expect(actions).to_contain_text('红色商品')
        expect(actions).to_be_visible()
        # Whole-frame view controls must keep the selected layer and its coordinates.
        tools.get_by_role('button', name='放大画框').click()
        page.wait_for_function('([el, w]) => el.getBoundingClientRect().width > w * 1.2',
                               arg=[editing.element_handle(), initial['width']])
        expect(actions).to_contain_text('红色商品')
        tools.get_by_role('button', name='缩小画框').click()
        page.wait_for_function('([el, w]) => Math.abs(el.getBoundingClientRect().width - w) < 1',
                               arg=[editing.element_handle(), initial['width']])
        expect(button('撤销')).to_be_disabled()
        drag(100, 90, 180, 150)
        button('位置尺寸').click()
        width = float(field('宽度').input_value())
        height = float(field('高度').input_value())
        assert abs(width-160) < 1 and abs(height/width-0.75) < .001
        drag(32, 75, 57, 115)
        expect_number('X 坐标', 45)
        button('撤销').click()
        expect_number('X 坐标', 20)
        tools.get_by_role('spinbutton', name='图层宽度').fill('160')
        tools.get_by_role('spinbutton', name='图层 X 坐标').click()
        expect(tools.get_by_role('spinbutton', name='图层高度')).to_have_value('120')
        tools.get_by_role('spinbutton', name='图层 X 坐标').fill('90')
        tools.get_by_role('spinbutton', name='图层 Y 坐标').click()
        button('位置尺寸').click()
        button('上移一层').click()
        browse.click()
        expect(tools.get_by_role('listitem').first).to_have_attribute('data-layer-id', 'layer-1')
        browse.click()
        button('下移一层').click()
        browse.click()
        expect(tools.get_by_role('listitem').first).to_have_attribute('data-layer-id', 'layer-2')
        browse.click()
        button('置顶').click()
        with page.expect_download() as single:
            button('导出单层').click()
        assert single.value.suggested_filename == '图层1-红色商品.png'
        with Image.open(single.value.path()) as image:
            assert image.size == (160, 120)
            assert image.getpixel((0, 0)) == (0, 0, 0, 0)
            assert image.getpixel((40, 60)) == (255, 0, 0, 255)
        page.mouse.click(*point(75, 70))
        expect(actions).to_contain_text('蓝色装饰')
        button('隐藏').click()
        button('撤销').click()
        expect(button('隐藏')).to_be_visible()
        button('重做').click()
        browse.click()
        expect(tools.get_by_role('button', name='显示图层：蓝色装饰', exact=True)).to_be_visible()
        with page.expect_download() as hidden:
            tools.get_by_role('button', name='导出图层：蓝色装饰', exact=True).click()
        with Image.open(hidden.value.path()) as image:
            assert image.size == (80, 60)
            assert image.getpixel((0, 0)) == (0, 0, 0, 0)
            assert image.getpixel((40, 30)) == (0, 0, 255, 255)
        expect(tools.get_by_role('button', name='显示图层：蓝色装饰', exact=True)).to_be_visible()
        # Base layer can be hidden to produce a transparent composite.
        tools.get_by_role('button', name='隐藏图层：底图', exact=True).click()
        tools.get_by_role('button', name='选择图层：红色商品').click()
        screenshot = Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-dark.png'
        page.screenshot(path=str(screenshot))
        with page.expect_download() as merged:
            page.get_by_role('button', name='导出整图 PNG').click()
        with Image.open(merged.value.path()) as image:
            assert image.size == (400, 300)
            assert image.getpixel((0, 0)) == (0, 0, 0, 0)
            assert image.getpixel((150, 90)) == (255, 0, 0, 255)
        with page.expect_download() as download:
            page.get_by_role('button', name='导出图层 ZIP').click()
        import zipfile
        with zipfile.ZipFile(download.value.path()) as archive:
            layout = json.loads(archive.read('canvas-layout.json'))
            assert layout['layers'][-1]['id'] == 'layer-1'
            assert layout['layers'][-1]['width'] == 160
            assert len(layout['assets']) == 3
            with Image.open(io.BytesIO(archive.read('edited.png'))) as image:
                assert image.size == (400, 300)
                assert image.getpixel((0, 0)) == (0, 0, 0, 0)
                assert image.getpixel((150, 90)) == (255, 0, 0, 255)
                assert image.getpixel((50, 50)) == (0, 0, 0, 0)
        page.get_by_role('button', name='保存到画布', exact=True).click()
        expect(page.locator('iframe[title="图层编辑器"]')).to_have_count(0)
        expect(page.locator('[data-node-id]')).to_have_count(2)
        expect(source.locator('img').first).to_have_attribute('src', original_src)
        output_id = page.locator('[data-node-id]:not([data-node-id="layer-source"])').get_attribute('data-node-id')
        assert output_id and output_id != 'layer-source'
        wait_for_async("""async () => {
            const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
            const state = JSON.parse(await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'));
            return state.state.projects[0].nodes[1].metadata.seedreamLayerProject.document.layers.at(-1).x === 90;
        }""")
        page.reload()
        frame = open_editor()
        browse.click()
        expect(tools.get_by_role('button', name='显示图层：底图', exact=True)).to_be_visible()
        tools.get_by_role('button', name='选择图层：红色商品', exact=True).click()
        button('位置尺寸').click()
        expect(tools.get_by_role('spinbutton', name='图层宽度')).to_have_value('160')
        expect(tools.get_by_role('spinbutton', name='图层 X 坐标')).to_have_value('90')
        # Dragging the outer grips scales the whole node, independent of the layer's transform.
        def resize_frame(corner, factor):
            box = editing.bounding_box()
            grip = editing.locator(f'[data-frame-resize="{corner}"]').bounding_box()
            x, y = grip['x'] + grip['width']/2, grip['y'] + grip['height']/2
            dx = box['width'] * (factor-1) * (-1 if 'left' in corner else 1)
            dy = box['height'] * (factor-1) * (-1 if 'top' in corner else 1)
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + dx, y + dy, steps=8)
            page.mouse.up()
            page.wait_for_function('([el, w]) => Math.abs(el.getBoundingClientRect().width - w) < 3',
                                   arg=[editing.element_handle(), box['width'] * factor])
            after = editing.bounding_box()
            assert abs(after['height'] - box['height'] * factor) < 3
            assert abs(after['x'] - box['x'] - (dx if 'left' in corner else 0)) < 3
            assert abs(after['y'] - box['y'] - (dy if 'top' in corner else 0)) < 3
        for corner in ('bottom-right', 'top-left', 'top-right', 'bottom-left'):
            resize_frame(corner, 0.8)
            resize_frame(corner, 1.25)
            expect(field('宽度')).to_have_value('160')
            expect(field('X 坐标')).to_have_value('90')
            expect(button('撤销')).to_be_disabled()
        # Theme changes must reach the shared editor without resetting edits.
        await_theme = """async () => { const {useThemeStore} = await import('/infinite-canvas/src/stores/use-theme-store.ts'); useThemeStore.getState().setTheme('light'); }"""
        page.evaluate(await_theme)
        expect(frame.locator('body')).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
        expect(tools).to_have_css('background-color', 'rgba(251, 250, 247, 0.96)')
        page.screenshot(path=str(Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-light.png'))
        button('恢复原始排列').click()
        page.get_by_role('button', name=re.compile(r'^取\s*消$')).click()
        frame = open_editor()
        browse.click()
        tools.get_by_role('button', name='选择图层：红色商品', exact=True).click()
        button('位置尺寸').click()
        expect(tools.get_by_role('spinbutton', name='图层 X 坐标')).to_have_value('90')
        # A tall selection used to put the toolbar directly on its two top handles.
        page.set_viewport_size({'width': 900, 'height': 650})
        button('恢复原始排列').click()
        browse.click()
        tools.get_by_role('button', name='选择图层：底图', exact=True).click()
        button('解锁').click()
        button('位置尺寸').click()
        stage = frame.locator('#stage').bounding_box()
        scale = min((stage['width']-40)/400, (stage['height']-40)/300)
        for x, y in [(0, 0), (400, 0), (0, 300), (400, 300)]:
            drag(x, y, 40 if x == 0 else 360, 30 if y == 0 else 270)
            expect_number('宽度', 360, 2)
            expect_number('高度', 270, 2)
            button('撤销').click()
            expect(field('宽度')).to_have_value('400')
        page.set_viewport_size({'width': 710, 'height': 768})
        page.wait_for_function('([node, panel]) => node.getBoundingClientRect().bottom < panel.getBoundingClientRect().top',
                               arg=[editing.element_handle(), tools.element_handle()])
        assert tools.bounding_box()['x'] >= 80
        expect(field('宽度')).to_have_value('400')

        # A narrow, tall frame must shrink on the first drag, even below normal node minima.
        page.set_viewport_size({'width': 1060, 'height': 610})
        tall_id = page.evaluate("""async (images) => {
            const { useCanvasStore } = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
            const { storeSeedreamLayerNode } = await import('/infinite-canvas/src/lib/canvas/seedream-layer-project.ts');
            const layers = Array.from({length:20}, (_,i) => ({z_index:i, name:'图层内容/' + i + '商品细节'.repeat(30)}));
            const layerDocument = {version:1, width:1306, height:3212, layers:layers.map((_,i) => ({
                id:'layer-' + i, x:0, y:i ? 100 + i*130 : 0, width:i ? 800 : 1306, height:i ? 120 : 3212,
                locked:i === 0, visible:true
            }))};
            const tall = await storeSeedreamLayerNode({images:layers.map((_,i) => images[i ? 1 : 0]), layers, layerDocument},
                {id:'tall-output', type:'image', position:{x:120,y:90}, width:300, height:320, metadata:{imageFunction:'seedream_layers'}});
            return useCanvasStore.getState().importProject({title:'长图画框', nodes:[tall], connections:[]});
        }""", result['images'])
        wait_for_async("""async () => {
            const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
            return (await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'))?.includes('tall-output');
        }""")
        page.goto(url + f'/infinite-canvas/canvas/{tall_id}?workspace=a_plus')
        page.locator('[data-node-id="tall-output"]').click()
        tools.get_by_role('button', name='图层列表 · 20').click()
        tools.get_by_role('listitem').first.get_by_role('button', name=re.compile('^选择图层')).click()
        expect(actions).to_contain_text('图层内容/19')
        resize_frame('bottom-right', 0.75)
        resize_frame('bottom-right', 1.4)
        tools.get_by_role('button', name='放大画框').click()
        with page.expect_download() as tall_layer:
            button('导出单层').click()
        with Image.open(tall_layer.value.path()) as image:
            assert image.size == (800, 120)
        assert len(tall_layer.value.suggested_filename.encode()) < 255
        expect(tools).to_contain_text('1306 × 3212 px')
        page.screenshot(path=str(Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-tall.png'))
        assert not errors, errors
        browser.close()
        print('PASS: inline generation, transparent hit, resize, reorder, hide, undo/redo, element/PNG/ZIP export, save/reload, cancel and both themes')
        print('Screenshots:', screenshot, Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-light.png')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:3013')
    run(parser.parse_args().url.rstrip('/'))
