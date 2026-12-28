"""Local browser regression: real reward routes, disposable SQL/upload storage."""
import base64
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit, parse_qs
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flask import render_template, request as flask_request
from playwright.sync_api import sync_playwright, expect
from test_innovation_sidebar import InnovationSidebarTests
from test_innovation_rewards import RewardApiHarness

OUT = ROOT / 'outputs/innovation-points-categories'
ASSETS = OUT / 'assets'
ASSETS.mkdir(parents=True, exist_ok=True)
CDN = {
    'bootstrap.min.css': 'bootstrap@5.1.3/dist/css/bootstrap.min.css',
    'bootstrap.bundle.min.js': 'bootstrap@5.1.3/dist/js/bootstrap.bundle.min.js',
    'bootstrap-icons.css': 'bootstrap-icons@1.7.2/font/bootstrap-icons.css',
    'bootstrap-icons.woff2': 'bootstrap-icons@1.7.2/font/fonts/bootstrap-icons.woff2',
    'axios.min.js': 'axios/dist/axios.min.js',
}
for filename, remote in CDN.items():
    target = ASSETS / filename
    cached = ROOT / 'outputs/innovation-responsive/assets' / filename
    if not target.exists():
        target.write_bytes(cached.read_bytes() if cached.exists() and cached.stat().st_size > 1000 else urlopen('https://cdn.jsdelivr.net/npm/' + remote, timeout=20).read())

fixture = InnovationSidebarTests()
fixture.setUp()
fixture.app.jinja_env.globals['can_manage_rewards'] = True
fixture.app.jinja_env.globals['can_view_new_year'] = True
harness = RewardApiHarness(fixture.app)
harness.db.executemany('INSERT INTO 创新_奖品表 VALUES (?, ?, ?, ?, ?, ?, ?)', [
    (1, '创意笔记本', '记录每一个好想法', 20, 5, '/test-reward-1.svg', '办公用品'),
    (2, '午后零食礼包', '为工作补充一点能量', 15, 2, '/test-reward-2.svg', '零食礼包'),
    (3, '陶瓷马克杯', '', 50, 0, '', '生活用品'),
    (4, '无线键盘', '', 120, 3, '', '数码好物'),
    (5, '历史礼品', '', 70, 1, '', None),
    (6, '桌面收纳架', '', 10, -1, '/broken-image.png', '办公用品'),
    (7, '便携音箱', '', 40, 2, '', '数码好物'),
])
harness.db.executemany('INSERT INTO 创新_消费 (花费积分, 备注) VALUES (?, ?)', [
    (20, f'兑换奖品「{name}」')
    for name, count in [('午后零食礼包', 5), ('便携音箱', 4), ('陶瓷马克杯', 3), ('创意笔记本', 2)]
    for _ in range(count)
])
harness.db.commit()
errors = []
writes = []
proposal_queries = []
state = {'fail_rewards': False, 'fail_popular': False, 'comments': [], 'liked': False, 'score_fields': {}}
reaction_writes = []


def likes():
    names = (['测试人员'] if state['liked'] else []) + state.get('other_likes', [])
    return {'success': True, 'likes': len(names), 'like_users': names, 'mine_like': state['liked']}


with sync_playwright() as runtime:
    executable = os.environ.get('INNOVATION_TEST_BROWSER')
    edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    if not executable and edge.exists():
        executable = str(edge)
    browser = runtime.chromium.launch(headless=True, executable_path=executable)
    page = browser.new_page(viewport={'width': 1584, 'height': 1000}, device_scale_factor=1)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda dialog: dialog.accept() if state.pop('accept_test_exchange', False) else dialog.dismiss())

    def respond(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.netloc != 'preview.local':
            filename = path.rsplit('/', 1)[-1]
            if filename in CDN:
                content_type = 'text/css' if filename.endswith('.css') else 'font/woff2' if filename.endswith('.woff2') else 'application/javascript'
                route.fulfill(path=str(ASSETS / filename), content_type=content_type)
            else:
                route.fulfill(body='', content_type='application/javascript')
            return
        if path.startswith('/innovation/api/'):
            name = path.rsplit('/', 1)[-1]
            if name in ('get_rewards', 'add_reward', 'add_reward_with_image', 'update_reward'):
                if name == 'get_rewards' and state['fail_rewards']:
                    route.fulfill(status=500, json={'success': False})
                    return
                if request.method != 'GET':
                    writes.append(name)
                response = harness.client.open(path + ('?' + url.query if url.query else ''), method=request.method, data=request.post_data_buffer, content_type=request.headers.get('content-type'))
                if name == 'get_rewards' and state['fail_popular']:
                    payload = response.json
                    payload['data'].update(popular_rewards=[], popular_rewards_available=False)
                    route.fulfill(json=payload)
                else:
                    route.fulfill(status=response.status_code, body=response.data, content_type=response.content_type)
            elif name in ('participant-avatars', 'participant-emblems'):
                assert request.method == 'POST'
                route.fulfill(json={'avatars': {'评论人': 'https://preview.local/test-avatar.svg'}, 'emblems': {}})
            elif path == '/innovation/api/react/stats':
                route.fulfill(json={**likes(), 'comments': state['comments']})
            elif path == '/innovation/api/react':
                assert request.method == 'POST'
                with fixture.app.test_request_context(path, method='POST', data=request.post_data_buffer, content_type=request.headers.get('content-type')):
                    payload = flask_request.get_json(silent=True) or flask_request.form.to_dict()
                reaction_writes.append(payload)
                if 'like' in payload:
                    assert isinstance(payload['like'], bool)
                    state['liked'] = payload['like']
                else:
                    assert payload.get('comment')
                    state['comments'].append({'operator': '测试人员', 'comment': payload['comment'], 'time': '2026-12-10 10:00:00'})
                route.fulfill(json=likes())
            elif name == 'get_innovations':
                query = parse_qs(url.query)
                proposal_queries.append(query)
                number, size = int(query['page'][0]), int(query['per_page'][0])
                total = state.get('proposal_total', 1)
                rows = [{'id': i + 1, 'title': '测试提案', 'content': '用于验证筛选条件保留',
                         'status': '待承接', 'department': '流程与AI部', **state['score_fields']}
                        for i in range((number - 1) * size, min(number * size, total))]
                route.fulfill(json={'success': True, 'data': rows, 'total': total, 'page': number,
                                    'total_pages': (total + size - 1) // size, 'per_page': size})
            elif name == 'get_point_records':
                route.fulfill(json={'success': True, 'data': {'records': [
                    {'record_time': '2026-12-01T10:00:00', 'points': 50, 'formatted_points': '+50', 'source': '创新提案', 'description': '测试积分奖励'},
                    {'record_time': '2026-12-02T10:00:00', 'points': -20, 'formatted_points': '-20', 'source': '积分兑换', 'description': '测试兑换记录'},
                ]}})
            else:
                assert request.method == 'GET', 'Unexpected mutation: ' + path
                route.fulfill(json={'success': True, 'data': {'records': [], 'current_points': 60, 'annual_points': 120, 'total_earned_points': 260}})
        elif path == '/api/menu_click':
            route.fulfill(json={'success': True})
        elif path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / path.removeprefix('/innovation/static/')))
        elif path.startswith('/uploads/'):
            route.fulfill(path=str(Path(harness.uploads.name) / path.removeprefix('/uploads/')))
        elif path == '/test-avatar.svg':
            route.fulfill(content_type='image/svg+xml', body="""<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">
                <rect width="64" height="64" fill="#6377cc"/><circle cx="32" cy="23" r="13" fill="white"/>
                <circle cx="32" cy="62" r="22" fill="white"/></svg>""")
        elif path.startswith('/test-reward-'):
            width, height = {'1.svg': (800, 200), '2.svg': (200, 800), '3.svg': (900, 1500)}[path.split('-')[-1]]
            route.fulfill(content_type='image/svg+xml', body=f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"><rect width="100%" height="100%" fill="#e2e9fb"/><rect x="2" y="2" width="{width-4}" height="{height-4}" fill="none" stroke="#6983d7" stroke-width="4"/></svg>')
        elif path == '/broken-image.png':
            route.fulfill(status=404, body='')
        else:
            template = {'manage': 'manage.html', 'new-year': 'new_year_rewards.html'}.get(path.split('/')[-1], 'points.html')
            with fixture.app.test_request_context(path + ('?' + url.query if url.query else '')):
                html = render_template(template, feishu_user_name='测试人员', feishu_user_id='test-user', is_committee_member=False, departments=['流程与AI部', '品牌中心'])
            route.fulfill(content_type='text/html', body=html)

    page.route('**/*', respond)
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    expect(page.locator('.reward-card')).to_have_count(2)
    expect(page.locator('#current-points')).to_have_text('60')
    expect(page.locator('#pointRecordsPanel')).to_be_hidden()
    expect(page.locator('#pointRecordsToggle')).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('#rewardCategories label')).to_have_count(6)
    expect(page.locator('#rewardCategories input:checked')).to_have_count(1)
    expect(page.locator('input[data-category="办公用品"]')).to_be_checked()
    expect(page.locator('.popular-reward')).to_have_count(3)
    expect(page.locator('.popular-reward h4')).to_have_text(['午后零食礼包', '便携音箱', '陶瓷马克杯'])
    expect(page.locator('.popular-reward-count strong')).to_have_text(['5', '4', '3'])
    expect(page.locator('[data-popular-reward-id="3"] button.btn')).to_be_disabled()
    page.locator('[data-popular-reward-id="2"] button.btn').click()
    preview = page.locator('#rewardPreview')
    page.locator('[data-popular-reward-id="2"] .reward-zoom').click()
    expect(preview).to_be_visible()
    expect(preview.locator('img')).to_have_attribute('alt', '午后零食礼包')
    page.keyboard.press('Escape')
    expect(preview).to_be_hidden()
    assert not writes
    page.screenshot(path=str(OUT / 'desktop.png'), full_page=True)
    page.locator('#allRewardCategories').check()
    expect(page.locator('.reward-card')).to_have_count(7)
    assert page.locator('#current-points').bounding_box()['y'] < 200
    for image in page.locator('#rewardsList .reward-image-container img[src$=".svg"]').all():
        assert image.evaluate('(image) => image.complete && image.naturalWidth > 0')
        assert image.evaluate('(image) => getComputedStyle(image).objectFit') == 'contain'
        assert image.bounding_box()['height'] >= 180
    page.locator('[data-reward-id="1"] .reward-zoom img').click()
    expect(preview).to_be_visible()
    assert preview.locator('img').bounding_box()['height'] > 230
    page.mouse.click(5, 5)
    expect(preview).to_be_hidden()
    assert not writes
    expect(page.locator('[data-reward-id="6"] .reward-image-fallback')).to_be_visible()
    expect(page.locator('[data-reward-id="3"] button.btn')).to_be_disabled()
    expect(page.locator('[data-reward-id="4"] button.btn')).to_have_text('积分不足')
    expect(page.locator('[data-reward-id="6"] button.btn')).to_be_enabled()
    # One category at a time, including repeat clicks and refresh persistence.
    page.locator('input[data-category="零食礼包"]').check()
    expect(page.locator('.reward-card')).to_have_count(1)
    expect(page.locator('.reward-card-category')).to_have_text('零食礼包')
    expect(page.locator('.popular-reward h4')).to_have_text(['午后零食礼包', '便携音箱', '陶瓷马克杯'])
    expect(page.locator('#rewardCategories input:checked')).to_have_count(1)
    page.locator('input[data-category="办公用品"]').check()
    page.locator('input[data-category="办公用品"]').click()
    expect(page.locator('.reward-card')).to_have_count(2)
    expect(page.locator('#rewardCategories input:checked')).to_have_count(1)
    page.locator('#rewardSearch').fill('笔记本')
    expect(page.locator('.reward-card')).to_have_count(1)
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('.reward-card')).to_have_count(1)
    expect(page.locator('input[data-category="办公用品"]')).to_be_checked()
    page.locator('#rewardSearch').fill('')
    page.locator('#rewardSort').select_option('points-desc')
    assert page.locator('.reward-card').first.get_attribute('data-reward-id') == '1'
    page.locator('#allRewardCategories').check()
    page.locator('#redeemableOnly').check()
    expect(page.locator('.reward-card')).to_have_count(4)
    page.locator('#rewardSearch').fill('不存在的礼品')
    expect(page.locator('.reward-card')).to_have_count(0)
    page.get_by_role('button', name='重置筛选').click()
    expect(page.locator('.reward-card')).to_have_count(2)
    expect(page.locator('input[data-category="办公用品"]')).to_be_checked()
    page.locator('input[data-category="生活用品"]').check()
    page.locator('#redeemableOnly').check()
    expect(page.locator('.reward-card')).to_have_count(0)
    expect(page.locator('input[data-category="生活用品"]')).to_be_checked()
    page.get_by_role('button', name='重置筛选').click()
    # Exchange confirmation is cancelled; no exchange endpoint may be called.
    page.locator('[data-reward-id="1"] button.btn').click()
    assert not writes

    for width in (390, 768, 1024):
        page.set_viewport_size({'width': width, 'height': 844})
        if width < 768:
            page.wait_for_function("document.querySelector('.innovation-sidebar').getBoundingClientRect().right <= 0")
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        if width == 390:
            page.screenshot(path=str(OUT / 'mobile.png'), full_page=True)
    page.set_viewport_size({'width': 1584, 'height': 1000})

    state['fail_rewards'] = True
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.get_by_role('button', name='重新加载', exact=True)).to_be_visible()
    state['fail_rewards'] = False
    page.get_by_role('button', name='重新加载', exact=True).click()
    expect(page.locator('.reward-card')).to_have_count(2)
    state['fail_popular'] = True
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('#popularRewardsList')).to_contain_text('热门兑换暂时无法加载')
    expect(page.locator('.reward-card')).to_have_count(2)
    state['fail_popular'] = False
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('.popular-reward')).to_have_count(3)

    # Records open on demand, remain open on data refresh, and reset on page load.
    page.locator('#pointRecordsToggle').click()
    expect(page.locator('#pointRecordsPanel')).to_be_visible()
    expect(page.locator('#pointRecordsPanel tbody tr')).to_have_count(2)
    expect(page.locator('#pointRecordsToggle')).to_have_attribute('aria-expanded', 'true')
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('#pointRecordsPanel')).to_be_visible()
    page.locator('#pointRecordsClose').click()
    expect(page.locator('#pointRecordsPanel')).to_be_hidden()
    page.locator('#pointRecordsToggle').click()
    page.reload(wait_until='networkidle')
    expect(page.locator('#pointRecordsPanel')).to_be_hidden()

    # Upload a gift with a required category, then recategorize it in the editor.
    page.goto('http://preview.local/innovation/manage?section=rewards', wait_until='networkidle')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(7)
    page.get_by_role('button', name='添加奖品').click()
    page.locator('#rewardName').fill('测试上传礼品')
    page.locator('#rewardPoints').fill('25')
    page.locator('#addRewardModal .modal-footer .btn-primary').click()
    assert not writes
    expect(page.locator('#addRewardModal')).to_be_visible()
    assert page.locator('#rewardCategory').evaluate('(element) => !element.validity.valid')
    page.locator('#rewardCategory').select_option('零食礼包')
    page.locator('#rewardImage').set_input_files({'name': 'gift.png', 'mimeType': 'image/png', 'buffer': base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lXcAAAAASUVORK5CYII=')})
    page.screenshot(path=str(OUT / 'upload.png'))
    page.locator('#addRewardModal .modal-footer .btn-primary').click()
    expect(page.locator('#addRewardModal')).not_to_be_visible()
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(8)
    page.locator('#rewardManageCategory').select_option('零食礼包')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(2)
    row = page.locator('#rewardsManageList tr').filter(has_text='测试上传礼品')
    row.get_by_title('编辑', exact=True).click()
    expect(page.locator('#editRewardCategory')).to_have_value('零食礼包')
    page.locator('#editRewardCategory').select_option('生活用品')
    page.locator('#editRewardModal .modal-footer .btn-primary').click()
    expect(page.locator('#editRewardModal')).not_to_be_visible()
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(1)
    page.locator('#rewardManageCategory').select_option('生活用品')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(2)
    page.screenshot(path=str(OUT / 'manage.png'))
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    expect(page.locator('.reward-card')).to_have_count(2)
    page.locator('input[data-category="生活用品"]').check()
    expect(page.locator('.reward-card')).to_have_count(2)
    uploaded = page.locator('.reward-card').filter(has_text='测试上传礼品')
    expect(uploaded.locator('.reward-card-category')).to_have_text('生活用品')
    assert writes == ['add_reward_with_image', 'update_reward'], writes

    # Disabling persists, hides from the default list and storefront (including
    # the popular ranking), but keeps an explicit route to re-enable the gift.
    page.goto('http://preview.local/innovation/manage?section=rewards', wait_until='networkidle')
    expect(page.locator('#rewardManageStatus')).to_have_value('active')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(8)
    page.locator('#rewardsManageList tr').filter(has_text='午后零食礼包').get_by_title('编辑', exact=True).click()
    page.locator('#editRewardStatus').select_option('0')
    page.locator('#editRewardModal .modal-footer .btn-primary').click()
    expect(page.locator('#editRewardModal')).not_to_be_visible()
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(7)
    expect(page.locator('#rewardsManageList')).not_to_contain_text('午后零食礼包')
    page.reload(wait_until='networkidle')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(7)
    page.locator('#rewardManageStatus').select_option('inactive')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(1)
    expect(page.locator('#rewardsManageList')).to_contain_text('午后零食礼包')
    page.locator('#rewardManageCategory').select_option('办公用品')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(0)
    page.locator('#rewardManageCategory').select_option('零食礼包')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(1)
    page.locator('#rewardManageCategory').select_option('')
    page.locator('#rewardManageStatus').select_option('all')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(8)
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    page.locator('#allRewardCategories').check()
    expect(page.locator('.reward-card')).to_have_count(7)
    expect(page.locator('#rewardsList')).not_to_contain_text('午后零食礼包')
    expect(page.locator('.popular-reward h4')).to_have_text(['便携音箱', '陶瓷马克杯', '创意笔记本'])
    page.goto('http://preview.local/innovation/manage?section=rewards', wait_until='networkidle')
    page.locator('#rewardManageStatus').select_option('inactive')
    page.locator('#rewardsManageList tr').filter(has_text='午后零食礼包').get_by_title('编辑', exact=True).click()
    expect(page.locator('#editRewardStatus')).to_have_value('0')
    page.locator('#editRewardStatus').select_option('1')
    page.locator('#editRewardModal .modal-footer .btn-primary').click()
    expect(page.locator('#editRewardModal')).not_to_be_visible()
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(0)
    page.locator('#rewardManageStatus').select_option('active')
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(8)
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    expect(page.locator('.popular-reward h4').first).to_have_text('午后零食礼包')
    assert writes == ['add_reward_with_image', 'update_reward', 'update_reward', 'update_reward'], writes

    # A catalog containing only legacy gifts selects that populated category.
    harness.db.execute('UPDATE 创新_奖品表 SET 商品分类 = NULL')
    harness.db.commit()
    page.reload(wait_until='networkidle')
    expect(page.locator('input[data-category="未分类"]')).to_be_checked()
    expect(page.locator('#rewardCategories input:checked')).to_have_count(1)
    expect(page.locator('.reward-card')).to_have_count(8)
    page.locator('input[data-category="办公用品"]').check()
    expect(page.locator('.reward-card')).to_have_count(0)
    harness.db.execute('DELETE FROM 创新_消费')
    harness.db.commit()
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('.popular-reward')).to_have_count(0)
    expect(page.locator('#popularRewardsList')).to_contain_text('暂无兑换记录')
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('input[data-category="办公用品"]')).to_be_checked()
    expect(page.locator('.reward-card')).to_have_count(0)
    # All filters are immediately available in one row and still reach the API.
    page.goto('http://preview.local/innovation/manage?section=innovations', wait_until='networkidle')
    expect(page.locator('#advancedFiltersToggle')).to_have_count(0)
    expect(page.locator('.innovation-proposal-card')).to_have_count(1)
    page.screenshot(path=str(OUT / 'filters-desktop.png'), full_page=True)
    # Empty comments collapse; text/image comments show automatically after loading.
    panel = page.locator('#comments-panel-1')
    toggle = page.locator('#comment-toggle-1')
    expect(panel).to_be_hidden()
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    toggle.click()
    expect(panel).to_be_visible()
    expect(toggle.locator('b')).to_have_text('0')
    expect(page.locator('#comments-1')).to_be_empty()
    editor = page.locator('#comment-input-1')
    send = page.get_by_role('button', name='提交评论', exact=True)
    expect(editor).to_be_focused()
    expect(editor).to_have_attribute('placeholder', '写下第一条评论…')
    expect(send).to_be_disabled()
    assert panel.bounding_box()['width'] <= 880 and panel.bounding_box()['height'] < 60
    assert toggle.bounding_box()['x'] - page.locator('#like-button-1').bounding_box()['x'] < 150
    editor.fill('   ')
    expect(send).to_be_disabled()
    page.locator('#comment-image-1').set_input_files({
        'name': 'draft.png', 'mimeType': 'image/png',
        'buffer': base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
    })
    expect(page.locator('#comment-image-preview-1 img')).to_be_visible()
    expect(send).to_be_enabled()
    editor.fill('未提交的草稿')
    toggle.click()
    expect(panel).to_be_hidden()
    toggle.click()
    like = page.locator('#like-button-1')
    expect(like).to_have_attribute('aria-pressed', 'false')
    like.click()
    expect(page.locator('#like-count-1')).to_have_text('1')
    expect(like).to_have_attribute('data-motion', 'like')
    expect(like).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#like-users-1')).to_contain_text('测试人员')
    assert reaction_writes[-1] == {'id': 1, 'like': True}
    expect(panel).to_be_visible()
    expect(page.locator('#comment-input-1')).to_have_value('未提交的草稿')
    expect(page.locator('#comment-image-preview-1 img')).to_be_visible()
    page.get_by_role('button', name='移除评论图片').click()
    expect(page.locator('#comment-image-preview-1')).to_be_hidden()
    state['comments'] = [{'operator': '测试人员', 'comment': '<b>已有评论</b>', 'time': '2026-12-10 09:00:00'}]
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(panel).to_be_visible()
    expect(toggle).to_have_attribute('aria-expanded', 'true')
    expect(page.locator('#comments-1')).to_contain_text('<b>已有评论</b>')
    expect(page.locator('#comments-1 b')).to_have_count(0)
    toggle.click()
    expect(like).to_have_attribute('aria-pressed', 'true')
    expect(like).not_to_have_attribute('data-motion', 'like')
    expect(toggle.locator('b')).to_have_text('1')
    like.press('Enter')
    expect(page.locator('#like-count-1')).to_have_text('0')
    expect(page.locator('#like-users-1')).to_be_empty()
    expect(like).to_have_attribute('aria-pressed', 'false')
    assert reaction_writes[-1] == {'id': 1, 'like': False}
    expect(panel).to_be_hidden()
    # Optimistic feedback must roll back on a rejected write, with repeat clicks ignored.
    pending = []
    page.route('**/api/react', lambda route: pending.append(route), times=1)
    with page.expect_request(lambda req: req.url.endswith('/api/react')):
        like.click()
    expect(like).to_have_attribute('aria-busy', 'true')
    like.click()
    expect(page.locator('#like-count-1')).to_have_text('1')
    pending.pop().fulfill(status=500, json={'success': False})
    expect(like).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#like-count-1')).to_have_text('0')
    expect(page.locator('.like-feedback')).to_contain_text('点赞失败')
    assert len(reaction_writes) == 2
    state['other_likes'] = ['小林', '小叶', '小刘', '小张', '小陈']
    like.click()
    expect(page.locator('#like-count-1')).to_have_text('6')
    expect(page.locator('.like-feedback')).to_be_empty()
    page.get_by_role('button', name='查看其余 3 位点赞人').click()
    expect(page.locator('#like-users-1 .proposal-person:visible')).to_have_count(6)
    page.get_by_role('button', name='收起点赞人').click()
    expect(page.locator('#like-users-1 .proposal-person:visible')).to_have_count(3)
    page.emulate_media(reduced_motion='reduce')
    like.click()
    expect(page.locator('#like-count-1')).to_have_text('5')
    assert like.evaluate('el => el.getAnimations({subtree: true}).length') == 0
    page.emulate_media(reduced_motion='no-preference')
    state['other_likes'] = []
    state['comments'] = [{'operator': '评论人', 'comment': '  ', 'image_url': '/test-reward-1.svg', 'time': '2026-12-10 09:00:00'}]
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(panel).to_be_visible()
    attachment = panel.get_by_alt_text('查看评论图片')
    expect(attachment).to_be_visible()
    avatar = panel.locator('.proposal-avatar')
    avatar.scroll_into_view_if_needed()
    photo = avatar.locator('img')
    expect(photo).to_be_visible()
    # The comment attachment's indentation and mobile width limit must not affect the photo.
    for width in (1584, 390):
        page.set_viewport_size({'width': width, 'height': 1000})
        assert photo.bounding_box() == avatar.bounding_box(), (width, photo.bounding_box(), avatar.bounding_box())
        expect(photo).to_have_css('object-fit', 'cover')
        expect(attachment).to_have_css('margin-left', '32px')
        assert 0 < attachment.bounding_box()['width'] <= 160
    page.set_viewport_size({'width': 1584, 'height': 1000})
    state['comments'] = [{'operator': '测试人员', 'comment': '  ', 'image_url': '', 'time': '2026-12-10 09:00:00'}]
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(panel).to_be_hidden()
    toggle.click()
    # A normal Enter adds a line; Ctrl+Enter submits once and a rejected draft remains editable.
    editor.fill('第一行')
    initial_height = editor.bounding_box()['height']
    editor.press('Enter')
    editor.press_sequentially('abc')
    expect(editor).to_have_value('第一行\nabc')
    assert editor.bounding_box()['height'] > initial_height
    page.route('**/api/react', lambda route: pending.append(route), times=1)
    with page.expect_request(lambda req: req.url.endswith('/api/react')):
        editor.press('Control+Enter')
    expect(send).to_be_disabled()
    editor.press('Control+Enter')
    pending.pop().fulfill(status=500, json={'success': False, 'message': '评论发送失败，请重试'})
    expect(panel.locator('.comment-feedback')).to_have_text('评论发送失败，请重试')
    expect(editor).to_have_value('第一行\nabc')
    expect(send).to_be_enabled()
    assert not any('comment' in payload for payload in reaction_writes)
    editor.fill('新提交的评论')
    send.click()
    expect(page.locator('#comments-1')).to_contain_text('新提交的评论')
    expect(panel).to_be_visible()
    expect(page.locator('#comment-input-1')).to_have_value('')
    assert reaction_writes[-1] == {'id': '1', 'comment': '新提交的评论'}
    state['comments'] = []
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(panel).to_be_hidden()
    # A stamp reflects a recorded score, never the pending default zero.
    stamp = page.locator('.proposal-score-stamp')
    score_cases = [
        ({'score': 0, 'committee_score': '-1', 'department_status': {'测试部': {'status': '待承接', 'score': 0}}}, None),
        ({'score': 10, 'committee_score': ''}, 10),
        ({'score': '20', 'committee_score': '-1'}, 20),
        ({'score': 20, 'committee_score': '50'}, 50),
        ({'score': 50, 'committee_score': 'D'}, 10),
        ({'score': 20, 'committee_score': 'A'}, 50),
        ({'score': 20, 'committee_score': 'A+'}, 100),
        ({'score': 50, 'committee_score': '0'}, 0),
        ({'score': 50, 'committee_score': 'E'}, 0),
        ({'score': 0, 'committee_score': '-1', 'department_status': {'甲': {'status': '已完成', 'score': 20}, '乙': {'status': '已完成', 'score': '30'}}}, 30),
        ({'score': 0, 'committee_score': '-1', 'department_status': {'甲': {'status': '已完成', 'score': 0, 'handle_time': '2026-12-10'}}}, 0),
        ({'score': -1, 'committee_score': '无'}, None),
        ({'score': '', 'committee_score': '  '}, None),
        ({'score': 1000, 'committee_score': 'invalid'}, None),
    ]
    for fields, expected in score_cases:
        state['score_fields'] = fields
        with page.expect_response(lambda response: '/get_innovations?' in response.url):
            page.get_by_role('button', name='刷新', exact=True).click()
        expect(stamp).to_have_count(0 if expected is None else 1)
        if expected is not None:
            expect(stamp).to_have_attribute('aria-label', f'提案评分：{expected}分')
            expect(stamp.locator('strong')).to_have_text(str(expected))
    state['score_fields'] = {'score': 50, 'committee_score': '50', 'title': '优化提案评审与跟踪流程', 'content': '为提案建立统一的评审记录与跟踪机制，定期同步实施进展，并将处理结果及时反馈给发起人，减少重复沟通。'}
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(stamp).to_have_attribute('aria-label', '提案评分：50分')
    page.screenshot(path=str(OUT / 'proposal-score-stamp-desktop.png'))
    for width in (390, 768, 1024):
        page.set_viewport_size({'width': width, 'height': 1000})
        expect(page.locator('.innovation-shell')).to_have_css('margin-left', '0px' if width < 768 else '224px')
        stamp_box = stamp.bounding_box()
        summary_box = page.locator('.innovation-proposal-summary').bounding_box()
        title_box = page.locator('.innovation-proposal-summary .card-title').bounding_box()
        actions_box = page.locator('.innovation-proposal-actions').bounding_box()
        assert stamp_box['x'] >= title_box['x'] + title_box['width'], width
        assert stamp_box['x'] + stamp_box['width'] <= summary_box['x'] + summary_box['width'] + 1, width
        assert stamp_box['y'] + stamp_box['height'] <= actions_box['y'] or stamp_box['x'] + stamp_box['width'] <= actions_box['x'], width
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
        if width == 390:
            page.screenshot(path=str(OUT / 'proposal-score-stamp-mobile.png'))
    page.set_viewport_size({'width': 1584, 'height': 1000})
    expect(page.locator('.innovation-shell')).to_have_css('margin-left', '224px')
    state['score_fields'] = {}
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(stamp).to_have_count(0)
    # Searchable select menus expose real options and keep native API values in sync.
    page.locator('#departmentFilterTrigger').click()
    page.get_by_role('searchbox', name='搜索承接部门', exact=True).fill('不存在')
    expect(page.locator('#departmentFilterPopover .filter-select-empty')).to_be_visible()
    page.get_by_role('searchbox', name='搜索承接部门', exact=True).fill('流程')
    page.get_by_role('searchbox', name='搜索承接部门', exact=True).press('ArrowDown')
    page.get_by_role('option', name='流程与AI部', exact=True).press('Enter')
    expect(page.locator('#departmentFilterPopover')).to_be_hidden()
    expect(page.locator('#departmentFilterTrigger')).to_have_attribute('aria-expanded', 'false')
    page.get_by_role('button', name='刷新', exact=True).click()
    assert proposal_queries[-1]['department'] == ['流程与AI部']
    page.locator('#statusFilterTrigger').press('ArrowDown')
    page.get_by_role('option', name='全部状态', exact=True).press('ArrowDown')
    page.get_by_role('option', name='待承接', exact=True).press('Enter')
    expect(page.locator('#statusFilter')).to_have_value('待承接')
    page.locator('#statusFilterTrigger').click()
    page.get_by_role('option', name='待承接', exact=True).press('Escape')
    expect(page.locator('#statusFilterTrigger')).to_be_focused()
    page.get_by_role('button', name='清除筛选', exact=True).click()
    expect(page.locator('#departmentFilterTrigger')).to_have_text('承接部门')
    # Resolve an older request after a newer one, including the stale response's page count.
    delayed = []
    page.route('**/get_innovations?*', lambda route: delayed.append(route), times=1)
    page.locator('#statusFilterTrigger').click()
    with page.expect_request(lambda req: '/get_innovations?' in req.url):
        page.get_by_role('option', name='进行中', exact=True).click()
    page.locator('#statusFilterTrigger').click()
    with page.expect_response(lambda res: '/get_innovations?' in res.url):
        page.get_by_role('option', name='待承接', exact=True).click()
    assert proposal_queries[-1]['status'] == ['待承接']
    expect(page.locator('.innovation-proposal-summary .card-title .badge')).to_have_text('待承接')
    with page.expect_response(lambda res: '/get_innovations?' in res.url):
        delayed.pop().fulfill(json={'success': True, 'data': [{'id': 3077, 'title': '过时响应', 'status': '进行中'}],
                                    'total': 100, 'page': 1, 'total_pages': 10, 'per_page': 10})
    page.wait_for_load_state('networkidle')
    expect(page.locator('.innovation-proposal-summary .card-title .badge')).to_have_text('待承接')
    expect(page.locator('#paginationContainer')).to_be_hidden()
    # Page size stays accessible even on a single page and doesn't clear active filters.
    size_button = page.locator('#proposalPageSizeTrigger')
    expect(size_button).to_have_text('10 条/页')
    state['proposal_total'] = 113
    for size in (15, 20, 50, 100):
        size_button.click()
        page.get_by_role('option', name=f'{size} 条/页', exact=True).click()
        expect(page.locator('.innovation-proposal-card')).to_have_count(size)
        assert proposal_queries[-1] == {'page': ['1'], 'per_page': [str(size)], 'status': ['待承接']}
        expect(page.locator('#currentStart')).to_have_text('1')
        expect(page.locator('#currentEnd')).to_have_text(str(size))
        expect(page.locator('#lastPageNum')).to_have_text(str((113 + size - 1) // size))
        if size == 15:
            page.locator('#nextPage button').click()
            expect(page.locator('#currentStart')).to_have_text('16')
            expect(page.locator('#currentEnd')).to_have_text('30')
    expect(page.locator('#comment-toggle-1 b')).to_have_text('0')
    expect(page.locator('#comment-toggle-100 b')).to_have_text('–')
    page.locator('.innovation-proposal-card').last.scroll_into_view_if_needed()
    expect(page.locator('#comment-toggle-100 b')).to_have_text('0')
    page.locator('#nextPage button').click()
    expect(page.locator('.innovation-proposal-card')).to_have_count(13)
    expect(page.locator('#currentStart')).to_have_text('101')
    expect(page.locator('#currentEnd')).to_have_text('113')
    page.get_by_role('button', name='清除筛选', exact=True).click()
    expect(page.locator('.innovation-proposal-card')).to_have_count(100)
    page.reload(wait_until='networkidle')
    expect(size_button).to_have_text('100 条/页')
    expect(page.locator('.innovation-proposal-card')).to_have_count(100)
    state['proposal_total'] = 1
    size_button.click()
    page.get_by_role('option', name='10 条/页', exact=True).click()
    expect(page.locator('.innovation-proposal-card')).to_have_count(1)
    page.locator('#operationTypeFilterTrigger').click()
    page.get_by_role('option', name='待处理', exact=True).click()
    page.locator('#dateRangeFilterBtn').click()
    page.locator('#filterRangeStart').fill('2026-12-01')
    page.get_by_role('button', name='应用', exact=True).click()
    page.locator('#scoreFilterBtn').click()
    page.locator('#score20').check()
    page.locator('#score50').check()
    page.locator('#scoreFilterBtn').click()
    expect(page.locator('#scoreFilterBtn')).to_contain_text('20、50 分')
    expect(page.locator('#advancedFiltersToggle')).to_have_count(0)
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('.innovation-proposal-card')).to_have_count(1)
    assert proposal_queries[-1]['operation_type'] == ['pending']
    assert proposal_queries[-1]['start_date'] == ['2026-12-01']
    assert proposal_queries[-1]['max_score'] == ['20', '50']
    # Date changes are drafts until applied; invalid ranges cannot be submitted.
    page.locator('#dateRangeFilterBtn').click()
    page.locator('#filterRangeEnd').fill('2026-11-20')
    expect(page.get_by_role('button', name='应用', exact=True)).to_be_disabled()
    expect(page.locator('#filterDateHint')).to_have_text('结束日期不能早于开始日期')
    page.get_by_role('button', name='取消', exact=True).click()
    expect(page.locator('#endDateFilter')).to_have_value('')
    page.locator('#dateRangeFilterBtn').click()
    page.locator('#filterRangeStart').fill('2026-12-01')
    page.get_by_role('button', name='2026-12-10', exact=True).click()
    page.get_by_role('button', name='应用', exact=True).click()
    expect(page.locator('#endDateFilter')).to_have_value('2026-12-10')
    page.get_by_role('button', name='刷新', exact=True).click()
    assert proposal_queries[-1]['end_date'] == ['2026-12-10']
    page.locator('#dateRangeFilterBtn').click()
    page.get_by_role('button', name='近 7 天', exact=True).click()
    start = page.locator('#filterRangeStart').input_value()
    end = page.locator('#filterRangeEnd').input_value()
    from datetime import date
    assert (date.fromisoformat(end) - date.fromisoformat(start)).days == 6
    page.get_by_role('button', name='取消', exact=True).click()
    page.screenshot(path=str(OUT / 'filters-selected.png'), full_page=True)
    page.get_by_role('button', name='清除筛选', exact=True).click()
    expect(page.locator('#scoreFilterBtn')).to_contain_text('不限分数')
    expect(page.locator('.innovation-proposal-card')).to_have_count(1)
    assert set(proposal_queries[-1]) == {'page', 'per_page'}
    for width in (1366, 390, 768, 1024):
        page.set_viewport_size({'width': width, 'height': 1000})
        expect(page.locator('.innovation-shell')).to_have_css('margin-left', '0px' if width < 768 else '224px')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
        tops = page.locator('.innovation-filter-grid > div').evaluate_all('(els) => els.map(el => Math.round(el.getBoundingClientRect().y))')
        assert len(set(tops)) == 1, (width, tops)
        if width >= 1366:
            assert page.locator('.innovation-filter-grid').evaluate('(el) => el.scrollWidth <= el.clientWidth + 1')
        page.locator('#dateRangeFilterBtn').click()
        date_box = page.locator('#dateRangePopover').bounding_box()
        assert date_box['x'] >= 0 and date_box['x'] + date_box['width'] <= width + 1
        assert date_box['y'] >= 0 and date_box['y'] + date_box['height'] <= 1000
        if width == 390:
            page.screenshot(path=str(OUT / 'filters-calendar-mobile.png'))
        page.get_by_role('button', name='取消', exact=True).click()
        page.locator('#departmentFilterTrigger').click()
        expect(page.get_by_role('searchbox', name='搜索承接部门', exact=True)).to_be_visible()
        page.get_by_role('searchbox', name='搜索承接部门', exact=True).press('Escape')
        if width == 390:
            page.screenshot(path=str(OUT / 'filters-mobile.png'), full_page=True)
    # All groups open by default; parent controls still toggle with mouse and keyboard.
    page.set_viewport_size({'width': 1366, 'height': 768})
    nav = page.get_by_role('navigation', name='功能菜单', exact=True)
    expect(nav.get_by_role('button', name='提案管理', exact=True)).to_have_attribute('aria-expanded', 'true')
    expect(nav.get_by_role('link', name='创新提案管理', exact=True)).to_be_visible()
    nav.get_by_role('button', name='提案管理', exact=True).click()
    expect(nav.get_by_role('link', name='创新提案管理', exact=True)).to_be_hidden()
    nav.get_by_role('button', name='提案管理', exact=True).press('Enter')
    expect(nav.get_by_role('link', name='创新提案管理', exact=True)).to_be_visible()
    for parent, child in [('新建提案', '常规创新提案'), ('会议管理', '会议抽签'), ('创新星主场', '创新星享'), ('积分与激励', '个人积分与兑换')]:
        expect(nav.get_by_role('link', name=child, exact=True)).to_be_visible()
        nav.get_by_role('button', name=parent, exact=True).click()
        expect(nav.get_by_role('link', name=child, exact=True)).to_be_hidden()
        nav.get_by_role('button', name=parent, exact=True).press('Space')
        expect(nav.get_by_role('link', name=child, exact=True)).to_be_visible()
    expect(page).to_have_url('http://preview.local/innovation/manage?section=innovations')
    for control in nav.get_by_role('button').all():
        if control.get_attribute('aria-expanded') == 'false':
            control.click()
    assert page.locator('.innovation-menu').evaluate('(el) => el.scrollHeight <= el.clientHeight + 1')
    page.screenshot(path=str(OUT / 'navigation-expanded.png'))
    row_heights = nav.locator('.innovation-nav-item').evaluate_all('(els) => els.filter(el => el.getClientRects().length).map(el => el.getBoundingClientRect().height)')
    assert len(set(row_heights)) == 1, row_heights
    page.get_by_role('button', name='收起侧栏', exact=True).click()
    expect(page.locator('.innovation-sidebar')).to_have_css('width', '72px')
    expect(page.locator('.innovation-shell')).to_have_css('margin-left', '72px')
    expect(nav.get_by_role('link', name='数据总览', exact=True)).to_be_visible()
    expect(nav.get_by_role('link', name='创新星享', exact=True)).to_be_hidden()
    expect(nav.locator('.innovation-nav-label').first).to_have_css('opacity', '0')
    page.screenshot(path=str(OUT / 'navigation-icons.png'))
    for parent, child in [('新建提案', '常规创新提案'), ('提案管理', '专项创新管理'), ('会议管理', '会议抽签'), ('创新星主场', '创新星享'), ('积分与激励', '奖品管理')]:
        nav.get_by_role('button', name=parent, exact=True).press('ArrowRight')
        popup = page.get_by_role('region', name=parent + '菜单', exact=True)
        expect(popup.get_by_role('link', name=child, exact=True)).to_be_visible()
        assert popup.bounding_box()['x'] >= 72
        assert popup.bounding_box()['y'] + popup.bounding_box()['height'] <= 768
        if parent == '创新星主场':
            page.screenshot(path=str(OUT / 'navigation-flyout.png'))
        page.keyboard.press('Escape')
        expect(popup).to_be_hidden()
        expect(nav.get_by_role('button', name=parent, exact=True)).to_be_focused()
    # Moving to another page retains compact mode and each popup keeps its real links.
    nav.get_by_role('button', name='积分与激励', exact=True).click()
    page.get_by_role('region', name='积分与激励菜单', exact=True).get_by_role('link', name='奖品管理', exact=True).click()
    expect(page).to_have_url('http://preview.local/innovation/manage?section=rewards')
    expect(page.locator('.innovation-sidebar')).to_have_css('width', '72px')
    expect(page.get_by_role('button', name='展开侧栏', exact=True)).to_have_attribute('aria-expanded', 'false')
    page.get_by_role('button', name='展开侧栏', exact=True).click()
    expect(page.locator('.innovation-sidebar')).to_have_css('width', '224px')
    expect(nav.get_by_role('link', name='奖品管理', exact=True)).to_have_attribute('aria-current', 'page')
    expect(nav.get_by_role('link', name='创新星享', exact=True)).to_be_visible()
    # Mobile uses its drawer even when desktop was left in icon mode.
    page.get_by_role('button', name='收起侧栏', exact=True).click()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.get_by_role('button', name='展开导航', exact=True).click()
    expect(nav.get_by_role('link', name='奖品管理', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.get_by_role('button', name='展开导航', exact=True)).to_have_attribute('aria-expanded', 'false')
    page.set_viewport_size({'width': 1366, 'height': 768})
    expect(page.locator('.innovation-sidebar')).to_have_css('width', '72px')
    page.get_by_role('button', name='展开侧栏', exact=True).click()
    expect(page.locator('.innovation-sidebar')).to_have_css('width', '224px')
    assert writes == ['add_reward_with_image', 'update_reward', 'update_reward', 'update_reward']
    # The seasonal storefront has no category or ranking, even with no gifts yet.
    page.get_by_role('link', name='新年兑换', exact=True).click()
    expect(page.locator('.new-year-empty')).to_be_visible()
    expect(page.locator('#popularRewardsList, #rewardCategories')).to_have_count(0)
    expect(page.locator('.new-year-ram')).to_have_css('animation-name', 'sheep-hop')
    mascot = page.locator('.points-greeting .new-year-mascot')
    expect(mascot).to_have_css('animation-name', 'mascot-hop')
    page.emulate_media(reduced_motion='reduce')
    expect(page.locator('.new-year-ram')).to_have_css('animation-name', 'none')
    expect(mascot).to_have_css('animation-name', 'none')
    page.screenshot(path=str(OUT / 'new-year-empty.png'))
    expect(page.get_by_role('link', name='管理新年礼品')).to_be_visible()
    page.get_by_role('link', name='上传奖品', exact=True).click()
    expect(page.locator('#rewardManageStorefront')).to_have_value('new-year')
    expect(page.locator('#rewardManageCategory')).to_be_hidden()
    expect(page.locator('#addRewardModal')).to_be_visible()
    expect(page.locator('#rewardImage')).to_be_in_viewport()
    expect(page.locator('#rewardStorefront')).to_have_value('new-year')
    expect(page.locator('#rewardCategory')).to_be_disabled()
    page.locator('#rewardName').fill('新春福袋')
    page.locator('#rewardPoints').fill('50')
    page.locator('#addRewardModal .modal-footer .btn-primary').click()
    expect(page.locator('#rewardsManageList tbody tr')).to_have_count(1)
    page.locator('#rewardsManageList').get_by_title('编辑', exact=True).click()
    expect(page.locator('#editRewardStorefront')).to_have_value('new-year')
    expect(page.locator('#editRewardCategory')).to_be_hidden()
    page.locator('#editRewardStorefront').select_option('regular')
    expect(page.locator('#editRewardCategory')).to_be_enabled()
    page.locator('#editRewardModal .modal-footer .btn-secondary').click()
    harness.db.executemany('INSERT INTO 创新_奖品表 (奖品, 商品描述, 奖品对应积分, 库存, 奖励图片, 商品分类) VALUES (?, ?, ?, ?, ?, ?)', [
        ('新春年礼', '', 20, 5, '/test-reward-3.svg', '新年兑换'),
        ('团圆礼盒', '', 90, 5, '/test-reward-1.svg', '新年兑换'),
    ])
    harness.db.commit()
    page.goto('http://preview.local/innovation/new-year', wait_until='networkidle')
    expect(page.locator('.reward-card')).to_have_count(3)
    expect(page.get_by_role('link', name='上传奖品', exact=True)).to_be_visible()
    expect(page.locator('.reward-card-category, .popular-reward')).to_have_count(0)
    poster = page.locator('.reward-zoom img').first
    for width in (1880, 1366, 768, 686, 390, 320):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        mascot_box = mascot.locator('image').bounding_box()
        assert mascot_box['x'] + mascot_box['width'] <= page.locator('.new-year-title').bounding_box()['x'], width
        box = poster.bounding_box()
        assert abs(box['height'] / box['width'] - 5 / 3) < .01, box
        assert box['width'] >= (330 if width >= 1366 else 140), box
        expect(poster).to_have_css('object-fit', 'contain')
        if width in (1366, 390):
            page.screenshot(path=str(OUT / f'new-year-{width}.png'), full_page=True)
    poster.click()
    expect(preview).to_be_visible()
    page.keyboard.press('Escape')
    page.locator('#redeemableOnly').check()
    expect(page.locator('.reward-card')).to_have_count(2)
    page.locator('#rewardSearch').fill('福袋')
    expect(page.locator('.reward-card')).to_have_count(1)
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.locator('.reward-card h3')).to_have_text('新春福袋')
    # Only the intercepted request is approved. The real exchange endpoint is never called.
    page.route('**/api/exchange_reward', lambda route: route.fulfill(json={'success': True}), times=1)
    state['accept_test_exchange'] = True
    with page.expect_request('**/api/exchange_reward') as redemption:
        page.locator('.reward-card .btn-primary').click()
    assert redemption.value.post_data_json == {
        'reward_id': int(page.locator('.reward-card').get_attribute('data-reward-id')),
        'storefront': 'new-year',
    }
    expect(page.locator('.reward-card .btn-primary')).to_be_enabled()
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    page.locator('#allRewardCategories').check()
    expect(page.locator('.reward-card')).to_have_count(8)
    expect(page.locator('#rewardsList')).not_to_contain_text('新春福袋')
    assert writes[-1] == 'add_reward_with_image'
    assert not errors, errors
    browser.close()

harness.close()
print('Browser checks passed: points/catalog, new-year storefront and posters, reward disable/hide/re-enable lifecycle, scored proposal stamps and responsive layout, comment auto-expansion and manual state, icon sidebar persistence/flyouts/keyboard/mobile, single-row filters, department search, keyboard selection, date ranges/cancel/validation, multiple scores, reset and responsive popovers; no real data or exchange touched.')
