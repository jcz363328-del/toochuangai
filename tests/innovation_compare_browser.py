"""Run the management template with mocked API responses, including all scoring writes."""
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from flask import render_template
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_innovation_sidebar import InnovationSidebarTests

assets = ROOT / 'outputs/innovation-points-categories/assets'
out = ROOT / 'outputs/innovation-compare'
out.mkdir(parents=True, exist_ok=True)
fixture = InnovationSidebarTests()
fixture.setUp()
with fixture.app.test_request_context('/innovation/manage'):
    html = render_template('manage.html', is_committee_member=True, feishu_user_id='test-user',
                           feishu_user_name='林明', can_manage_rewards=False)

current = dict(id=3110, bianhao='3110', status='待承接', title='批量新增技术部权限', initiator='陈晓宁',
               initiator_department='技术部', department='流程与AI部', project_type='工作内容及流程创新',
               initiation_time='2026-12-21 16:02:27', deadline='2026-12-31 00:00:00',
               content='技术部需要获得多个店铺的测评权限。目前需要逐个添加人员，耗时且容易遗漏。',
               solution='选择店铺后，批量为技术部成员开通测评权限。',
               department_status={'流程与AI部': dict(status='待承接', score=0)},
               similar_top1=dict(bianhao='2999', title='优化店铺账号授权流程', score_percent=85))
other = dict(bianhao='2999', title='优化店铺账号授权流程', initiator='王文琪', initiation_time='2026-11-12 14:00:10',
             content='新同事入职后，多个店铺的账号权限需要逐一配置，容易遗漏。',
             solution='按部门配置店铺权限模板，允许管理员批量应用。')
matches = [other, dict(other, bianhao='2893', title='为新员工自动分配系统权限', initiator='张玲'),
           dict(other, bianhao='2836', title='统一店铺权限申请与审批入口', initiator='李晨')]
errors, writes = [], []


def respond(route):
    url = urlsplit(route.request.url)
    path = url.path
    args = parse_qs(url.query)
    if url.hostname != 'compare.test':
        asset = assets / Path(path).name
        if asset.is_file():
            return route.fulfill(path=asset)
        if url.hostname == 'cdn.jsdelivr.net':
            return route.continue_()
        return route.fulfill(body='', content_type='application/javascript')
    if path == '/innovation/manage':
        return route.fulfill(body=html, content_type='text/html')
    if path.startswith('/innovation/static/'):
        return route.fulfill(path=ROOT / path[1:])
    if path.endswith('/get_innovations'):
        return route.fulfill(json=dict(success=True, data=[current], page=1, total=1, total_pages=1))
    if path.endswith('/search_innovation_compare'):
        assert args['current_bianhao'] == ['3110']
        items = {'权限': matches, '#2999': [other]}.get(args['search'][0], [])
        return route.fulfill(json=dict(success=True, data=items, has_more=False))
    if path.endswith('/get_innovation_compare'):
        assert args == dict(current_bianhao=['3110'], target_bianhao=['2999'])
        return route.fulfill(json=dict(success=True, data=dict(current=current, target=other)))
    if path.endswith(('/update_committee_score', '/add_favorite_category')):
        writes.append(route.request.post_data_json)
    return route.fulfill(json=dict(success=True, data={}, avatars={}, emblems={}, likes=0, like_users=[], comments=[]))


with sync_playwright() as runtime:
    browser = runtime.chromium.launch(headless=True)
    page = browser.new_page(viewport=dict(width=1600, height=956))
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', respond)
    page.goto('http://compare.test/innovation/manage?search=批量')
    score = page.locator('#committeeScoreModal')
    dialog = page.locator('#similarCompareModal')
    query = page.locator('#committeeCompareQuery')
    results = page.locator('#committeeCompareResults')
    author = page.locator('#innovationsList .proposal-initiator')
    expect(author).to_contain_text('陈晓宁')
    expect(author.locator('.proposal-initiator-department')).to_have_text('直属部门：技术部')
    page.locator('.committee-score-btn').click()
    expect(score).to_be_focused()
    expect(score).not_to_contain_text('直属部门')
    page.locator('#committeeScoreSelect').select_option('C')
    page.locator('#committeeFollowCategory').select_option('长期看效果')
    page.locator('#committeeNotes').fill('对比后继续评审')
    query.fill('3110')
    expect(results).to_contain_text('这是当前提案')
    query.press('Escape')
    expect(results).to_be_hidden()
    expect(score).to_be_visible()

    for width, height in [(1600, 956), (390, 844)]:
        page.set_viewport_size(dict(width=width, height=height))
        query.fill('权限')
        expect(results.locator('.compare-match')).to_have_count(3)
        page.screenshot(path=out / f'search-{width}.png')
        if width == 1600:
            results.locator('.compare-match').first.click()
        else:
            query.fill('#2999')
            query.press('Enter')
        expect(dialog).to_be_focused()
        expect(dialog).not_to_contain_text('直属部门')
        expect(dialog.locator('thead')).to_contain_text('当前提案 #3110对比提案 #2999')
        expect(dialog.locator('[data-field=solution] td')).to_have_text([current['solution'], other['solution']])
        assert dialog.locator('.modal-body').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        page.screenshot(path=out / f'compare-{width}.png')
        dialog.get_by_text('返回打分').click()
        expect(query).to_be_focused()
        expect(page.locator('#committeeScoreSelect')).to_have_value('C')
        expect(page.locator('#committeeFollowCategory')).to_have_value('长期看效果')
        expect(page.locator('#committeeNotes')).to_have_value('对比后继续评审')
        expect(page.locator('#searchInput')).to_have_value('批量')
        assert not writes

    score.get_by_text('确认打分').click()
    expect(page.locator('.modal-backdrop')).to_have_count(0)
    assert writes == [dict(innovation_id=3110, committee_score='C', committee_notes='对比后继续评审'),
                      dict(innovation_id=3110, fenlei='长期看效果')]

    # The shared dialog must still be clickable when opened directly from the proposal list.
    page.locator('#innovationsList .alert a').click()
    expect(dialog).to_be_focused()
    expect(dialog.locator('thead')).to_contain_text('相似提案 #2999')
    dialog.locator('.btn-close').click()
    expect(page.locator('.modal-backdrop')).to_have_count(0)
    assert not errors, errors
    browser.close()
