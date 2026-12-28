"""Offline Feishu reopen tests. Run with python tests/dashboard_resume_browser.py."""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['TC_BACKGROUND_JOBS'] = '0'
import app as site


ORIGIN = 'http://workspace.test'
STATE = "'tc:workspace:v1:' + document.querySelector('script[data-owner]').dataset.owner"


def run(browser):
    context = browser.new_context(viewport={'width': 1024, 'height': 680}, reduced_motion='reduce')
    account = 'dev_first'
    allowed = True
    errors = []

    def route(intercept):
        url = urlsplit(intercept.request.url)
        path = url.path
        if url.hostname != 'workspace.test' or intercept.request.method != 'GET':
            return intercept.abort()
        if path.startswith('/static/'):
            asset = (ROOT / path.lstrip('/')).resolve()
            if asset.is_relative_to(ROOT / 'static') and asset.is_file():
                return intercept.fulfill(path=asset)
            return intercept.abort()
        if path == '/api/dashboard/favorites/state':
            return intercept.fulfill(json={'success': True, 'state': {}})
        if path == '/api/dashboard/bootstrap':
            items = [dict(menu=f'工具{i}', href=f'/tool{i}', allowed=allowed, id=str(i)) for i in range(70)]
            catalog = dict(success=True, user_key=account, groups=[dict(key='operations', name='运营部', items=items)])
            with site.app.test_request_context('/dashboard'):
                html = site.render_template('主站/dashboard.html', user_id=account, user_name='demo',
                                            accessible_functions=[], dashboard_allowed_functions=[], workspace_catalog=catalog)
            return intercept.fulfill(json={'success': True, 'html': html})
        if path not in ('/', '/dashboard', '/tool30'):
            return intercept.abort()
        with site.app.test_request_context(path if path != '/tool30' else '/training_videos',
                                           headers={'User-Agent': 'Lark/7.0'}):
            site.session.update(feishu_user_id=account, feishu_user_name='demo')
            if path == '/tool30':
                response = site.make_response('<html><head></head><body style="height:3000px">'
                    '<main style="overflow:auto;height:300px"><div style="height:1500px">工具</div></main>'
                    '<a href="/dashboard">返回首页</a></body></html>')
            else:
                response = site.dashboard()
            body = site.app.process_response(response).get_data()
        return intercept.fulfill(body=body, content_type='text/html; charset=utf-8')

    context.route('**/*', route)

    def enter(path='/', disable_storage=False):
        page = context.new_page()
        page.set_default_timeout(5500)
        page.on('pageerror', lambda error: errors.append(str(error)))
        if disable_storage:
            page.add_init_script("Storage.prototype.getItem=Storage.prototype.setItem=()=>{throw Error('blocked')}")
        page.goto(ORIGIN + path)
        return page

    def home(page, group='favorites'):
        page.locator(f'.side-nav-item.active[data-group="{group}"]').wait_for(state='attached')
        page.wait_for_timeout(220)
        assert urlsplit(page.url).path in ('/', '/dashboard')

    def open_app(page):
        page.get_by_role('button', name='总览', exact=True).click()
        page.get_by_text('工具30', exact=True).click()
        page.wait_for_url('**/tool30')
        page.locator('main').wait_for()

    def change_saved_state(page, *, age_minutes=0, **changes):
        key = page.evaluate(STATE)
        # Leave the document first, so its last pagehide save cannot undo the fixture.
        page.goto(ORIGIN + '/static/js/workspace_resume.js')
        page.evaluate("""([key, minutes, changes]) => {
            const entry = JSON.parse(localStorage.getItem(key));
            entry.at = Date.now() - minutes * 60000;
            localStorage.setItem(key, JSON.stringify({...entry, ...changes}));
        }""", [key, age_minutes, changes])

    p = enter()
    home(p)
    p.get_by_role('button', name='总览', exact=True).click()
    p.evaluate('scrollTo(0,520)')
    p.wait_for_timeout(300)
    p.close()
    p = enter()
    home(p, 'overview')
    p.wait_for_function('scrollY===520')
    open_app(p)
    p.evaluate("document.querySelector('main').scrollTop=360; scrollTo(0,740)")
    p.wait_for_timeout(350)
    change_saved_state(p, age_minutes=24 * 60 - 1)
    p.close()
    p = enter('/dashboard')
    p.wait_for_url('**/tool30')
    p.wait_for_function("scrollY===740 && document.querySelector('main').scrollTop===360")
    assert p.evaluate(f"Date.now() - JSON.parse(localStorage.getItem({STATE})).at < 60000")
    p.go_back()
    home(p, 'overview')
    open_app(p)
    p.get_by_text('返回首页').click()
    home(p, 'overview')
    open_app(p)
    p.close()
    account = 'dev_second'
    p = enter()
    home(p)
    p.close()
    account = 'dev_first'
    allowed = False
    p = enter()
    home(p, 'overview')
    allowed = True
    p.close()
    p = enter()
    open_app(p)
    change_saved_state(p, age_minutes=24 * 60)
    p.close()
    p = enter()
    home(p)
    open_app(p)
    p.close()
    p = enter('/?home=1')
    home(p)
    change_saved_state(p, app={'id': 'https://untrusted.invalid', 'path': '/logout'})
    p.close()
    p = enter()
    home(p)
    p.close()
    home(enter(disable_storage=True))
    assert not errors, errors
    context.close()
    print('PASS: Feishu 24h resume, scroll, return, expiry, account, permissions, explicit home and storage failures')


if __name__ == '__main__':
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            run(chromium)
        finally:
            chromium.close()
