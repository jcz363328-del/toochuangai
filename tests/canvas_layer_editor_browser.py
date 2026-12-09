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
    Image.new('RGBA', size, color).save(output, 'PNG')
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
            if path.startswith(prefix):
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
            const { storeSeedreamLayerNode } = await import('/infinite-canvas/src/lib/canvas/seedream-layer-project.ts');
            const node = await storeSeedreamLayerNode(result, { id: 'layer-output', type: 'image', title: '图层画布', position: {x: 200,y: 120}, width: 300,height: 225,
                metadata: { imageFunction: 'seedream_layers', status: 'loading' } });
            return useCanvasStore.getState().importProject({title: '图层编辑回归', nodes: [node], connections: []});
        }""", result)
        # Wait for the application's debounced persistence before navigating.
        wait_for_async("""async () => {
            const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
            return (await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'))?.includes('layer-output');
        }""")
        page.goto(url + f'/infinite-canvas/canvas/{project_id}?workspace=a_plus')

        def open_editor():
            try:
                page.locator('[data-node-id="layer-output"]').wait_for(timeout=15000)
            except Exception:
                print('Browser errors:', errors, 'Page:', page.locator('body').inner_text(), flush=True)
                print(page.evaluate("""async () => {
                    const {useCanvasStore} = await import('/infinite-canvas/src/stores/canvas/use-canvas-store.ts');
                    const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
                    return {stored: await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'), projects: useCanvasStore.getState().projects, url: location.href};
                }"""), flush=True)
                raise
            page.locator('[data-node-id="layer-output"]').click(position={'x': 80, 'y': 80})
            page.get_by_role('button', name='编辑图层 · 3 层').click()
            frame = page.frame_locator('iframe[title="图层编辑器"]')
            expect(frame.locator('#layer-count')).to_have_text('3')
            expect(page.get_by_role('button', name='保存到画布', exact=True)).to_be_enabled()
            return frame

        frame = open_editor()
        frame.get_by_role('button', name='选择图层：红色商品', exact=True).click()
        frame.get_by_role('spinbutton', name='图层宽度').fill('160')
        frame.get_by_role('spinbutton', name='图层 X 坐标').click()
        expect(frame.get_by_role('spinbutton', name='图层高度')).to_have_value('120')
        frame.get_by_role('spinbutton', name='图层 X 坐标').fill('90')
        frame.get_by_role('spinbutton', name='图层 Y 坐标').click()
        frame.get_by_role('button', name='置顶', exact=True).click()
        expect(frame.locator('.layer-row').first).to_have_attribute('data-id', 'layer-1')
        frame.get_by_role('button', name='隐藏图层：蓝色装饰', exact=True).click()
        frame.get_by_role('button', name='撤销', exact=True).click()
        expect(frame.get_by_role('button', name='隐藏图层：蓝色装饰', exact=True)).to_be_visible()
        frame.get_by_role('button', name='重做', exact=True).click()
        expect(frame.get_by_role('button', name='显示图层：蓝色装饰', exact=True)).to_be_visible()
        # Base layer can be hidden to produce a transparent composite.
        frame.get_by_role('button', name='隐藏图层：底图', exact=True).click()
        screenshot = Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-dark.png'
        page.screenshot(path=str(screenshot))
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
                assert image.getpixel((100, 40)) == (255, 0, 0, 255)
                assert image.getpixel((50, 50)) == (0, 0, 0, 0)
        page.get_by_role('button', name='保存到画布', exact=True).click()
        expect(page.locator('iframe[title="图层编辑器"]')).to_have_count(0)
        wait_for_async("""async () => {
            const {localForageStorage} = await import('/infinite-canvas/src/lib/localforage-storage.ts');
            const state = JSON.parse(await localForageStorage.getItem('infinite-canvas:a_plus_canvas_store'));
            return state.state.projects[0].nodes[0].metadata.seedreamLayerProject.document.layers.at(-1).x === 90;
        }""")
        page.reload()
        frame = open_editor()
        frame.get_by_role('button', name='选择图层：红色商品', exact=True).click()
        expect(frame.get_by_role('spinbutton', name='图层宽度')).to_have_value('160')
        expect(frame.get_by_role('spinbutton', name='图层 X 坐标')).to_have_value('90')
        expect(frame.get_by_role('button', name='显示图层：底图', exact=True)).to_be_visible()
        # Theme changes must reach the shared editor without resetting edits.
        await_theme = """async () => { const {useThemeStore} = await import('/infinite-canvas/src/stores/use-theme-store.ts'); useThemeStore.getState().setTheme('light'); }"""
        page.evaluate(await_theme)
        expect(frame.locator('body')).to_have_css('background-color', 'rgb(251, 250, 247)')
        expect(frame.locator('#down')).to_have_css('background-color', 'rgb(251, 250, 247)')
        page.screenshot(path=str(Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-light.png'))
        frame.get_by_role('button', name='恢复原始排列', exact=True).click()
        page.get_by_role('button', name=re.compile(r'^取\s*消$')).click()
        frame = open_editor()
        frame.get_by_role('button', name='选择图层：红色商品', exact=True).click()
        expect(frame.get_by_role('spinbutton', name='图层 X 坐标')).to_have_value('90')
        assert not errors, errors
        browser.close()
        print('PASS: resize, reorder, hide, undo/redo, transparent export, save/reload, cancel and both themes')
        print('Screenshots:', screenshot, Path(tempfile.gettempdir()) / 'xiaoha-layer-editor-light.png')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:3013')
    run(parser.parse_args().url.rstrip('/'))
