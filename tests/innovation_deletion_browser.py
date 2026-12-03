"""Exercise confirmation/cancellation in the real template with mocked API calls."""
import json
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
env = Environment(loader=FileSystemLoader(root / 'templates'))
env.globals['url_for'] = lambda endpoint, **values: '/' + endpoint
html = env.get_template('流程与AI部/ai_modules.html').render(can_ai_full=True)
posts = []
dialogs = []
accept = False
with sync_playwright() as runtime:
    browser = runtime.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1050})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    def route_handler(route):
        url = route.request.url
        if url == 'http://delete-preview.local/':
            route.fulfill(content_type='text/html', body=html)
        elif '/api/ai/innovation_project_preview?' in url:
            special = 'target_type=special' in url
            data = dict(target_id=42 if special else 2988, display_number='003' if special else '2988',
                        title='测试专项' if special else '测试提案', content='待删除的测试内容',
                        proposal_count=3 if special else 1, proposal_ids=[3001,3002,3003] if special else [2988],
                        already_deleted=special)
            route.fulfill(content_type='application/json', body=json.dumps({'success':True,'data':data}))
        elif '/api/ai/delete_innovation_project' in url:
            posts.append(route.request.post_data_json)
            route.fulfill(content_type='application/json', body=json.dumps({'success':True,'message':'删除成功'}))
        elif '/api/' in url:
            route.fulfill(content_type='application/json', body=json.dumps({'success':True,'data':{'enabled':False,'departments':[]}}))
        else:
            route.fulfill(body='')
    def on_dialog(dialog):
        dialogs.append(dialog.message)
        dialog.accept() if accept else dialog.dismiss()
    page.route('**/*', route_handler)
    page.on('dialog', on_dialog)
    page.goto('http://delete-preview.local/')
    card = page.locator('.module-card').filter(has=page.get_by_role('heading', name='创新项目删除', exact=True))
    card.locator('summary').click()
    page.locator('#deleteTargetType').select_option('special')
    page.locator('#deleteProjectId').fill('003')
    page.locator('#deleteProjectBtn').click()
    page.wait_for_function("document.getElementById('deleteProjectStatus').textContent === '已取消删除'")
    assert not posts
    assert '此前已标记删除' in dialogs[-1] and '3 条提案' in dialogs[-1] and '3001、3002、3003' in dialogs[-1]
    accept = True
    page.locator('#deleteProjectBtn').click()
    page.wait_for_function("document.getElementById('deleteProjectStatus').textContent === '删除成功'")
    assert posts[-1] == {'project_id':'003','target_type':'special','target_id':42,'proposal_ids':[3001,3002,3003]}
    page.locator('#deleteTargetType').select_option('proposal')
    page.locator('#deleteProjectId').fill('2988')
    page.locator('#deleteProjectBtn').click()
    page.wait_for_function("document.getElementById('deleteProjectStatus').textContent === '删除成功'")
    assert posts[-1]['target_type'] == 'proposal' and posts[-1]['proposal_ids'] == [2988]
    page.locator('#deleteTargetType').select_option('special')
    page.wait_for_function("getComputedStyle(document.getElementById('deleteTargetType').closest('.module-card')).opacity === '1'")
    card.screenshot(path=str(root / 'tmp' / 'innovation-delete-tool.png'))
    assert not errors, errors
    print('Browser passed: special preview, cancel, confirmation, proposal deletion, no page errors.')
    browser.close()
