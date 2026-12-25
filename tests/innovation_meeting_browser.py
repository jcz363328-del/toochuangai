"""Meeting UI regression with isolated API fixtures; never writes real draws."""
import copy
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flask import render_template
from playwright.sync_api import sync_playwright, expect
from test_innovation_sidebar import InnovationSidebarTests

OUT = ROOT / 'outputs/innovation-meeting'
OUT.mkdir(parents=True, exist_ok=True)
ASSETS = ROOT / 'outputs/innovation-points-categories/assets'
fixture = InnovationSidebarTests()
fixture.setUp()
departments = ['AI', '内容生产工厂', '财务部', '采购部', '技术部', '人力资源与行政部', '摄影部', '视觉设计部', '研发', '运营一部', '运营二部', '运营三部', '运营六部', '运营七部']
initial = {
    'review': {'label': '创新评审会', 'round': 1, 'selected': ['财务部', '人力资源与行政部', '采购部', '运营二部', '运营六部', '运营七部', 'AI'], 'latest_result': ['运营七部', 'AI']},
    'group': {'label': '创新小组会', 'round': 1, 'selected': ['运营一部', '运营三部', '内容生产工厂', 'AI', '摄影部', '采购部', '运营六部', '视觉设计部'], 'latest_result': ['运营六部', '视觉设计部']},
}
state = copy.deepcopy(initial)
errors, writes = [], []
flags = {'fail_state': False, 'fail_action': False, 'fail_after_action': False, 'confirm': True}


def snapshot():
    result = copy.deepcopy(state)
    for kind, info in result.items():
        info['latest_group_excluded'] = result['group']['latest_result'] if kind == 'review' else []
        info['candidates'] = [name for name in departments if name not in info['selected'] and name not in info['latest_group_excluded']]
        info['can_draw'] = len(info['candidates']) >= 2
        info['can_cancel'] = bool(info['latest_result'])
        info['selected_details'] = [{'department': name, 'selected_at': '2026-12-10 10:20:00' if name in info['latest_result'] else '历史导入'} for name in info['selected']]
    return {'success': True, 'meetings': result, 'departments': departments}


with sync_playwright() as runtime:
    edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    browser = runtime.chromium.launch(headless=True, executable_path=os.environ.get('INNOVATION_TEST_BROWSER') or (str(edge) if edge.exists() else None))
    page = browser.new_page(viewport={'width': 1584, 'height': 1000}, device_scale_factor=1)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda dialog: dialog.accept() if flags['confirm'] else dialog.dismiss())

    def respond(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.netloc != 'preview.local':
            asset = ASSETS / path.rsplit('/', 1)[-1]
            if asset.is_file():
                route.fulfill(path=str(asset))
            else:
                route.fulfill(body='', content_type='application/javascript')
        elif path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / path.removeprefix('/innovation/static/')))
        elif path == '/innovation/api/meeting_draw/state':
            route.fulfill(status=500 if flags['fail_state'] else 200, json={'success': False, 'message': '状态加载失败'} if flags['fail_state'] else snapshot())
        elif path.startswith('/innovation/api/meeting_draw/'):
            assert request.method == 'POST'
            payload = request.post_data_json
            kind = payload['meeting_type']
            action = path.rsplit('/', 1)[-1]
            assert kind in state and action in ('draw', 'cancel', 'new_round')
            writes.append((action, kind))
            if flags['fail_action']:
                route.fulfill(status=409, json={'success': False, 'message': '请稍后重试'})
                return
            if action == 'draw':
                winners = snapshot()['meetings'][kind]['candidates'][:2]
                assert len(winners) == 2
                state[kind]['selected'].extend(winners)
                state[kind]['latest_result'] = winners
                response = {'success': True, 'winners': winners}
            elif action == 'cancel':
                winners = state[kind]['latest_result']
                state[kind]['selected'] = [name for name in state[kind]['selected'] if name not in winners]
                state[kind]['latest_result'] = []
                response = {'success': True, 'departments': winners, 'message': '已撤销'}
            else:
                state[kind].update(round=state[kind]['round'] + 1, selected=[], latest_result=[])
                response = {'success': True, 'message': '已开启新一轮'}
            if flags['fail_after_action']:
                flags['fail_state'] = True
            route.fulfill(json=response)
        elif path in ('/innovation/api/participant-avatars', '/innovation/api/participant-emblems'):
            route.fulfill(json={'success': True, 'avatars': {}, 'emblems': {}})
        elif path.startswith('/innovation/api/') or path == '/api/menu_click':
            assert request.method == 'GET' or path == '/api/menu_click', path
            route.fulfill(json={'success': True, 'data': {}})
        else:
            with fixture.app.test_request_context('/innovation/manage?section=meeting-draw'):
                html = render_template('manage.html', is_committee_member=False, feishu_user_name='测试人员', feishu_user_id='test-user')
            route.fulfill(body=html, content_type='text/html')

    page.route('**/*', respond)
    page.goto('http://preview.local/innovation/manage?section=meeting-draw', wait_until='networkidle')
    expect(page.locator('.meeting-draw-card')).to_have_count(2)
    expect(page.locator('#meetingResult-review .meeting-department-badge')).to_have_text(initial['review']['latest_result'])
    expect(page.locator('.meeting-review .meeting-history-name').first).to_have_text('AI')
    expect(page.locator('.meeting-review .meeting-history')).to_contain_text('人力资源与行政部')
    expect(page.locator('#meetingCandidates-group')).to_contain_text('人力资源与行政部')
    expect(page.locator('#meetingCandidates-review')).not_to_contain_text('人力资源与行政部')
    cards = page.locator('.meeting-draw-card').all()
    assert abs(cards[0].bounding_box()['y'] - cards[1].bounding_box()['y']) < 1
    assert abs(cards[0].bounding_box()['height'] - cards[1].bounding_box()['height']) < 1
    page.screenshot(path=str(OUT / 'desktop.png'), full_page=True)
    page.locator('#meetingCandidates-review summary').click()
    page.locator('#meetingRefresh').click()
    expect(page.locator('#meetingCandidates-review')).to_have_attribute('open', '')

    page.locator('#meetingDraw-review').click()
    expect(page.locator('#meetingResult-review')).to_have_class('meeting-draw-result is-drawing')
    expect(page.locator('#meetingRefresh')).to_be_disabled()
    expect(page.locator('#meetingDraw-group')).to_be_disabled()
    page.evaluate('drawMeetingDepartments("group", document.getElementById("meetingDraw-group"))')
    expect(page.locator('#meetingDraw-review')).to_be_enabled(timeout=10000)
    assert writes == [('draw', 'review')]
    expect(page.locator('#meetingResult-review .meeting-department-badge')).to_have_text(state['review']['latest_result'])
    expect(page.locator('.meeting-review .meeting-section-heading h3')).to_contain_text('9')
    expect(page.locator('#meetingCandidates-review')).to_have_attribute('open', '')
    flags['confirm'] = False
    page.locator('#meetingCancel-review').click()
    assert len(writes) == 1
    flags['confirm'] = True
    page.locator('#meetingCancel-review').click()
    expect(page.locator('#meetingCancel-review')).to_be_disabled()
    expect(page.locator('.meeting-review .meeting-section-heading h3')).to_contain_text('7')
    page.locator('#meetingRound-review').click()
    expect(page.locator('.meeting-review .meeting-round')).to_have_text('第 2 轮')
    expect(page.locator('.meeting-review .meeting-history-empty')).to_be_visible()
    expect(page.locator('#meetingResult-review .meeting-department-badge')).to_have_text(['等待抽签', '等待抽签'])

    flags['fail_action'] = True
    page.locator('#meetingDraw-review').click()
    expect(page.locator('#meetingDraw-review')).to_be_enabled()
    expect(page.locator('#meetingCancel-review')).to_be_disabled()
    expect(page.locator('#meetingResult-review .meeting-department-badge')).to_have_text(['等待抽签', '等待抽签'])
    flags['fail_action'] = False
    page.emulate_media(reduced_motion='reduce')
    flags['fail_after_action'] = True
    page.locator('#meetingDraw-review').click()
    expect(page.locator('#meetingDrawNotice')).to_be_visible()
    expect(page.locator('#meetingDraw-review')).to_be_disabled()
    expect(page.locator('#meetingRefresh')).to_be_enabled()
    expect(page.locator('#meetingResult-review .meeting-department-badge')).to_have_text(state['review']['latest_result'])
    flags.update(fail_after_action=False, fail_state=False)
    page.locator('#meetingRefresh').click()
    expect(page.locator('#meetingDraw-review')).to_be_enabled()
    expect(page.locator('#meetingDrawNotice')).to_be_hidden()

    state['review'].update(selected=departments[:], latest_result=[])
    page.locator('#meetingRefresh').click()
    expect(page.locator('#meetingDraw-review')).to_be_disabled()
    expect(page.locator('.meeting-round-complete')).to_be_visible()
    state = copy.deepcopy(initial)
    for width in (390, 768, 1024, 1366):
        page.set_viewport_size({'width': width, 'height': 900})
        page.reload(wait_until='networkidle')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        assert page.locator('.meeting-draw-card').first.bounding_box()['width'] <= width
        for button in page.locator('.meeting-draw-actions .btn').all():
            assert button.evaluate('(button) => button.scrollWidth <= button.clientWidth + 1'), (width, button.inner_text())
        if width == 390:
            page.screenshot(path=str(OUT / 'mobile.png'), full_page=True)
    flags['fail_state'] = True
    page.reload(wait_until='networkidle')
    expect(page.locator('.meeting-state-placeholder')).to_contain_text('暂时无法加载')
    expect(page.locator('#meetingRefresh')).to_be_enabled()
    flags['fail_state'] = False
    page.locator('#meetingRefresh').click()
    expect(page.locator('.meeting-draw-card')).to_have_count(2)
    assert not errors, errors
    browser.close()

print(json.dumps({'result': 'passed', 'widths': [1584, 390, 768, 1024, 1366], 'mock_actions': writes, 'real_draws': 0}))
