"""Offline Feishu multi-tab tests. Run with python tests/dashboard_resume_browser.py."""
import gzip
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
OWNER = "document.querySelector('script[data-owner]').dataset.owner"
STATE = f"'tc:workspace:v2:' + {OWNER} + ':' + sessionStorage.getItem('tc:workspace:tab')"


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
            catalog = dict(success=True, user_key=account, groups=[
                dict(key='operations', name='亚马逊运营部', items=items),
                dict(key='brand_center', name='品牌中心', items=[], legacy_keys=['tech_dept', 'visual_design_dept']),
            ])
            with site.app.test_request_context('/dashboard'):
                html = site.render_template('主站/dashboard.html', user_id=account, user_name='demo',
                                            accessible_functions=[], dashboard_allowed_functions=[], workspace_catalog=catalog)
            return intercept.fulfill(json={'success': True, 'html': html})
        if path not in ('/', '/dashboard', '/tool30', '/tool31'):
            return intercept.abort()
        tool = path.startswith('/tool')
        # Reproduce the real replenishment blueprint's gzip hook on one tool.
        route_path = {'/tool30': '/ai/daily-replenishment-operation', '/tool31': '/training_videos'}.get(path, path)
        with site.app.test_request_context(route_path, headers={'User-Agent': 'Lark/7.0', 'Accept-Encoding': 'gzip'}):
            site.session.update(feishu_user_id=account, feishu_user_name='demo')
            site.register_workspace_resume()
            if tool:
                response = site.make_response(
                    '<html><head></head><body style="height:3000px">'
                    '<main style="overflow:auto;height:300px"><div style="height:1500px;width:2400px">工具</div></main>'
                    '<a href="/dashboard">返回首页</a>' + '<!-- inventory row -->' * 100 + '</body></html>')
            else:
                response = site.dashboard()
            response = site.app.process_response(response)
            body = response.get_data()
            if path == '/tool30':
                assert response.headers.get('Content-Encoding') == 'gzip'
                body = gzip.decompress(body)
                assert body.count(b'workspace_resume.js') == 1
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

    def open_app(page, number=30):
        page.get_by_role('button', name='总览', exact=True).click()
        page.get_by_text(f'工具{number}', exact=True).click()
        page.wait_for_url(f'**/tool{number}*')
        page.locator('main').wait_for()

    def return_to_tool(page, number, y, pane_y, pane_x=0):
        page.goto(ORIGIN + '/dashboard')
        page.wait_for_url(f'**/tool{number}*')
        page.wait_for_function(f"""scrollY==={y} && document.querySelector('main').scrollTop==={pane_y}
                                && document.querySelector('main').scrollLeft==={pane_x}""")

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
    change_saved_state(p, group='visual_design_dept')
    p.goto(ORIGIN)
    home(p, 'brand_center')
    assert p.locator('.workspace-title').inner_text() == '品牌中心'
    p.get_by_role('button', name='总览', exact=True).click()
    p.evaluate('scrollTo(0,520)')
    p.wait_for_timeout(300)
    p.reload()
    home(p, 'overview')
    p.wait_for_function('scrollY===520')
    open_app(p)
    p.evaluate("document.querySelector('main').scrollTo(160,360); scrollTo(0,740)")
    p.wait_for_timeout(350)
    first_key = p.evaluate(STATE)
    p.evaluate(f"localStorage.setItem('tc:workspace:v1:' + {OWNER}, localStorage.getItem({STATE}))")

    # A real Feishu client may destroy the WebView and later reopen only the
    # fixed app URL. The released lease lets that entry reclaim its durable ID.
    p.close()
    p = enter()
    p.wait_for_url('**/tool30*')
    p.wait_for_function("scrollY===740 && document.querySelector('main').scrollTop===360")
    assert p.evaluate(STATE) == first_key

    # Same account, same origin. Each new sidebar entry must land on a clean
    # dashboard, including a window that inherited its opener's session storage.
    second = enter()
    home(second)
    second_key = second.evaluate(STATE)
    assert second_key != first_key
    assert second.evaluate("scrollY") == 0
    assert second.evaluate(f"localStorage.getItem('tc:workspace:v1:' + {OWNER})") is None
    with p.expect_popup() as popup:
        p.evaluate("window.open('/dashboard', '_blank'); void 0")
    third = popup.value
    third.set_default_timeout(5500)
    home(third)
    assert third.evaluate(STATE) not in (first_key, second_key)
    third.close()

    open_app(second)
    second.evaluate("document.querySelector('main').scrollTo(480,820); scrollTo(0,280)")
    second.wait_for_timeout(350)
    second.evaluate("sessionStorage.clear(); history.scrollRestoration='manual'")
    second.reload()
    second.wait_for_function("scrollY===280 && document.querySelector('main').scrollLeft===480")
    assert second.evaluate(STATE) == second_key, second.evaluate("""({
        state: 'tc:workspace:v2:' + document.querySelector('script[data-owner]').dataset.owner + ':' + sessionStorage.getItem('tc:workspace:tab'),
        url: location.href, history: history.state, tab: sessionStorage.getItem('tc:workspace:tab')
    })""")
    assert second.evaluate("JSON.parse(sessionStorage.getItem('tc:workspace:launch')).arrived")
    return_to_tool(p, 30, 740, 360, 160)
    return_to_tool(second, 30, 280, 820, 480)
    second.go_back()
    home(second, 'overview')
    open_app(second, 31)
    second.evaluate("document.querySelector('main').scrollTop=140; scrollTo(0,320)")
    second.wait_for_timeout(350)
    change_saved_state(p, age_minutes=24 * 60 - 1)
    return_to_tool(p, 30, 740, 360, 160)
    assert p.evaluate(f"Date.now() - JSON.parse(localStorage.getItem({STATE})).at < 60000")
    return_to_tool(second, 31, 320, 140)
    assert second.evaluate(STATE) == second_key
    p.go_back()
    home(p, 'overview')
    # A recycled WebView may restore its history entry without sessionStorage.
    p.evaluate('sessionStorage.clear()')
    p.reload()
    home(p, 'overview')
    assert p.evaluate(STATE) == first_key
    open_app(p)
    p.get_by_text('返回首页').click()
    home(p, 'overview')
    open_app(p)
    account = 'dev_second'
    p.goto(ORIGIN)
    home(p)
    assert p.evaluate(STATE) != first_key
    account = 'dev_first'
    allowed = False
    p.goto(ORIGIN)
    home(p, 'overview')
    allowed = True
    p.reload()
    home(p, 'overview')
    open_app(p)
    change_saved_state(p, age_minutes=24 * 60)
    p.goto(ORIGIN)
    home(p)
    return_to_tool(second, 31, 320, 140)
    second.close()
    open_app(p)
    p.goto(ORIGIN + '/?home=1')
    home(p)
    change_saved_state(p, app={'id': 'https://untrusted.invalid', 'path': '/logout'})
    p.goto(ORIGIN)
    home(p)
    p.close()
    home(enter())
    home(enter(disable_storage=True))
    assert not errors, errors
    context.close()
    print('PASS: independent Feishu tabs, popup, reload, 24h expiry, positions, return, accounts and permissions')


if __name__ == '__main__':
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            run(chromium)
        finally:
            chromium.close()
