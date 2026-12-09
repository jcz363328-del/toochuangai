"""Local browser regression: real reward routes, disposable SQL/upload storage."""
import base64
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flask import render_template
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
state = {'fail_rewards': False, 'fail_popular': False}

with sync_playwright() as runtime:
    executable = os.environ.get('INNOVATION_TEST_BROWSER')
    edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    if not executable and edge.exists():
        executable = str(edge)
    browser = runtime.chromium.launch(headless=True, executable_path=executable)
    page = browser.new_page(viewport={'width': 1584, 'height': 1000}, device_scale_factor=1)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda dialog: dialog.dismiss())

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
            else:
                assert request.method == 'GET', 'Unexpected mutation: ' + path
                route.fulfill(json={'success': True, 'data': {'records': [], 'current_points': 60, 'annual_points': 120, 'total_earned_points': 260}})
        elif path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / path.removeprefix('/innovation/static/')))
        elif path.startswith('/uploads/'):
            route.fulfill(path=str(Path(harness.uploads.name) / path.removeprefix('/uploads/')))
        elif path.startswith('/test-reward-'):
            width, height = (800, 200) if path.endswith('1.svg') else (200, 800)
            route.fulfill(content_type='image/svg+xml', body=f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"><rect width="100%" height="100%" fill="#e2e9fb"/><rect x="2" y="2" width="{width-4}" height="{height-4}" fill="none" stroke="#6983d7" stroke-width="4"/></svg>')
        elif path == '/broken-image.png':
            route.fulfill(status=404, body='')
        else:
            template = 'manage.html' if path.endswith('/manage') else 'points.html'
            with fixture.app.test_request_context(path + ('?' + url.query if url.query else '')):
                html = render_template(template, feishu_user_name='测试人员', feishu_user_id='test-user', is_committee_member=False)
            route.fulfill(content_type='text/html', body=html)

    page.route('**/*', respond)
    page.goto('http://preview.local/innovation/points', wait_until='networkidle')
    expect(page.locator('.reward-card')).to_have_count(2)
    expect(page.locator('#current-points')).to_have_text('60')
    expect(page.locator('#rewardCategories label')).to_have_count(6)
    expect(page.locator('#rewardCategories input:checked')).to_have_count(1)
    expect(page.locator('input[data-category="办公用品"]')).to_be_checked()
    expect(page.locator('.popular-reward')).to_have_count(3)
    expect(page.locator('.popular-reward h4')).to_have_text(['午后零食礼包', '便携音箱', '陶瓷马克杯'])
    expect(page.locator('.popular-reward-count strong')).to_have_text(['5', '4', '3'])
    expect(page.locator('[data-popular-reward-id="3"] button')).to_be_disabled()
    page.locator('[data-popular-reward-id="2"] button').click()
    assert not writes
    page.screenshot(path=str(OUT / 'desktop.png'), full_page=True)
    page.locator('#allRewardCategories').check()
    expect(page.locator('.reward-card')).to_have_count(7)
    assert page.locator('#current-points').bounding_box()['y'] < 200
    for image in page.locator('#rewardsList .reward-image-container img[src$=".svg"]').all():
        assert image.evaluate('(image) => image.complete && image.naturalWidth > 0')
        assert image.evaluate('(image) => getComputedStyle(image).objectFit') == 'contain'
        assert image.bounding_box()['height'] >= 180
    expect(page.locator('[data-reward-id="6"] .reward-image-fallback')).to_be_visible()
    expect(page.locator('[data-reward-id="3"] button')).to_be_disabled()
    expect(page.locator('[data-reward-id="4"] button')).to_have_text('积分不足')
    expect(page.locator('[data-reward-id="6"] button')).to_be_enabled()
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
    page.locator('[data-reward-id="1"] button').click()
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
    assert not errors, errors
    browser.close()

harness.close()
print('Browser checks passed: popular top three/counts/global ranking/empty/error states, single category selection, upload/edit, uncropped images, responsive layouts; no real data or exchange touched.')
