"""Exercise confirmation/cancellation in the real template with mocked API calls."""
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from core.utils.dashboard_workspace import extract_features

env = Environment(loader=FileSystemLoader(root / 'templates'))
env.globals['url_for'] = lambda endpoint, **values: '/static/' + values['filename'] if endpoint == 'static' else '/' + endpoint
env.globals['get_flashed_messages'] = lambda **kwargs: []
html = env.get_template('流程与AI部/ai_modules.html').render(can_ai_full=True)
entry = next(item for item in extract_features(html, '/ai_modules') if item['menu'] == '创新项目删除')
entry['allowed'] = True
catalog = dict(success=True, user_key='tester', routes=[], groups=[
    dict(key='ai_dept', name='AI部', items=[entry], errors=[]),
])
dashboard = env.get_template('主站/dashboard.html')
context = dict(user_id='tester', user_name='测试人员', accessible_functions=[], permission_debug_user_name='')
dashboard_url = 'http://delete-preview.local/dashboard'
posts = []
previews = []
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
        elif url == dashboard_url:
            route.fulfill(content_type='text/html', body=dashboard.render(**context, dashboard_deferred=True))
        elif url.endswith('/dashboard_bootstrap'):
            route.fulfill(json=dict(success=True, html=dashboard.render(**context, workspace_catalog=catalog)))
        elif url.startswith('http://delete-preview.local/static/'):
            route.fulfill(path=root / urlsplit(url).path.lstrip('/'))
        elif '/api/dashboard/favorites/state' in url:
            route.fulfill(json=dict(success=True, state={}))
        elif '/api/ai/innovation_project_preview?' in url:
            previews.append(url)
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
    page.goto(dashboard_url)
    page.locator('[data-group="ai_dept"]').click()
    card = page.locator('.workspace-card').filter(has_text='创新项目删除')
    modal = page.get_by_role('dialog', name='创新项目删除')
    card.locator('.favorite-toggle').click()
    expect(modal).not_to_be_visible()
    card.click()
    expect(modal).to_be_visible()
    expect(page.locator('#deleteProjectId')).to_be_focused()
    assert page.url == dashboard_url and not previews and not posts
    modal.screenshot(path=str(root / 'tmp' / 'innovation-delete-dialog.png'))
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
    page.keyboard.press('Escape')
    expect(modal).not_to_be_visible()
    page.locator('[data-group="favorites"]').click()
    card.press('Enter')
    expect(modal).to_be_visible()
    expect(page.locator('#deleteTargetType')).to_have_value('proposal')
    expect(page.locator('#deleteProjectStatus')).to_be_empty()
    # Leave a preview pending and verify closing cancels it before confirmation.
    page.route('**/api/ai/innovation_project_preview*', lambda route: None, times=1)
    page.locator('#deleteProjectId').fill('2988')
    with page.expect_request('**/api/ai/innovation_project_preview*'):
        page.locator('#deleteProjectBtn').click()
    with page.expect_event('requestfailed', predicate=lambda req: 'innovation_project_preview' in req.url, timeout=5000):
        modal.get_by_role('button', name='关闭').click()
    expect(modal).not_to_be_visible()
    assert len(dialogs) == 2 and len(posts) == 1
    card.click()
    expect(page.locator('#deleteProjectId')).to_have_value('')
    expect(page.locator('#deleteProjectBtn')).to_be_enabled()
    page.keyboard.press('Escape')

    entry['allowed'] = False
    page.reload()
    page.locator('[data-group="ai_dept"]').click()
    expect(card).to_be_disabled()
    card.click(force=True)
    assert '暂无该功能权限' in dialogs[-1] and len(posts) == 1
    expect(modal).not_to_be_visible()

    page.goto('http://delete-preview.local/')
    card = page.locator('.module-card').filter(has=page.get_by_role('heading', name='创新项目删除', exact=True))
    card.locator('h3').click()
    expect(page.locator('#deleteProjectId')).to_be_focused()
    card.locator('summary').click()
    expect(page.locator('#deleteProjectId')).not_to_be_visible()
    card.locator('summary').click()
    page.locator('#deleteProjectId').fill('2988')
    page.locator('#deleteProjectBtn').click()
    page.wait_for_function("document.getElementById('deleteProjectStatus').textContent === '删除成功'")
    assert posts[-1]['target_type'] == 'proposal' and posts[-1]['proposal_ids'] == [2988]
    page.locator('#deleteTargetType').select_option('special')
    page.wait_for_function("getComputedStyle(document.getElementById('deleteTargetType').closest('.module-card')).opacity === '1'")
    card.screenshot(path=str(root / 'tmp' / 'innovation-delete-inline.png'))
    assert not errors, errors
    print('Browser passed: one-click dashboard and favorites, permissions, preview, cancel, confirmation and inline deletion.')
    browser.close()
