"""Isolated browser regression for the star pages; no production writes or media."""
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
from innovation.leaderboard import load_points_leaderboard
from test_innovation_sidebar import InnovationSidebarTests
from test_innovation_star_edit import StarEditApiHarness

OUT = ROOT / 'outputs/innovation-star-pages'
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
    cached = ROOT / 'outputs/innovation-points-categories/assets' / filename
    if not target.exists():
        target.write_bytes(cached.read_bytes() if cached.exists() else urlopen('https://cdn.jsdelivr.net/npm/' + remote, timeout=20).read())

fixture = InnovationSidebarTests()
fixture.setUp()
cases = [
    {'_display_no': '2989', '_display_dept': '人力资源与行政部', '_display_name': '测试成员甲',
     '_display_content': '基于人才结构分析，挖掘补贴政策红利，为符合条件的企业申领补贴。',
     '_display_detail': '完成首次申报并审核通过。后续可根据新增符合条件人员继续申报。',
     '_display_time': '2026-11-17 09:26', '_star_summary': ''},
    {'_display_no': '2938', '_display_dept': '财经管理部', '_display_name': '测试成员乙',
     '_display_content': '基于 WorkBuddy 搭建自动化对账流程，缩短人工处理时间。',
     '_display_detail': '自动生成对账确认单；输出结算明细与差异台账；无法自动判断的差异由人工确认。',
     '_display_time': '2026-10-26 16:33', '_star_summary': '以自动化减少重复工作，让团队专注于分析与判断。'},
]
share = [
    dict(id=1, copy='镜头记录实践，案例传递经验 | 年度创新优秀案例分享', images=['missing-image.png', 'sample.svg'], videos=[], submitter='测试作者', created_at='2026-07-15 17:43'),
    dict(id=2, copy='从一个小想法开始，让好方法成为日常。', images=['sample.svg'], videos=[], submitter='分享成员', created_at='2026-07-14 10:30'),
]
harness = StarEditApiHarness(fixture.app)
harness.db.execute('UPDATE chuangxinxing SET WenAn = ?, TuPian = ? WHERE ID = 1', (share[0]['copy'], ';'.join(share[0]['images'])))
harness.db.commit()
talk = [dict(id=3, copy='创新周年纪 | 看见每一次探索，聚力突破，向新而行。', images=[], videos=['missing-video.mp4'], submitter='测试作者', created_at='2026-07-15 17:43')]
leaders = load_points_leaderboard(lambda sql: [('测试成员甲', 860), ('测试成员乙', 590), ('测试成员丙', 510), ('并列第三名', 510), ('测试成员丁', 470)])
state = dict(admin=True, empty=False, rank_error=False)
errors, media_requests, writes = [], [], []
media_urls = []

with sync_playwright() as runtime:
    executable = os.environ.get('INNOVATION_TEST_BROWSER')
    edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    if not executable and edge.exists():
        executable = str(edge)
    browser = runtime.chromium.launch(headless=True, executable_path=executable)
    page = browser.new_page(viewport={'width': 1584, 'height': 1000}, device_scale_factor=1)
    page.on('pageerror', lambda error: errors.append(str(error)))
    # Disposable WebM fixture proves actual playback without adding product assets.
    video_data = base64.b64decode(page.evaluate('''async () => {
        const canvas = document.createElement('canvas');
        canvas.width = 320; canvas.height = 180;
        const context = canvas.getContext('2d');
        const stream = canvas.captureStream(10);
        const recorder = new MediaRecorder(stream, {mimeType: 'video/webm;codecs=vp8'});
        const chunks = [];
        recorder.ondataavailable = e => chunks.push(e.data);
        const result = new Promise(resolve => {
            recorder.onstop = () => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result.split(',')[1]);
                reader.readAsDataURL(new Blob(chunks, {type: 'video/webm'}));
                stream.getTracks().forEach(track => track.stop());
            };
        });
        recorder.start();
        let tick = 0;
        const timer = setInterval(() => {
            context.fillStyle = tick++ % 2 ? '#4568c6' : '#7392e8';
            context.fillRect(0, 0, 320, 180);
        }, 100);
        setTimeout(() => { clearInterval(timer); recorder.stop(); }, 900);
        return result;
    }'''))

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
        elif path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / path.removeprefix('/innovation/static/')))
        elif path.startswith('/innovation/innovation_star_media/'):
            media_requests.append(path)
            media_urls.append(request.url)
            if path.endswith('/sample.svg'):
                route.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500"><rect width="800" height="500" fill="#eaf0ff"/><path d="M200 350L400 150L600 350" fill="none" stroke="#a4b6e5" stroke-width="40"/></svg>')
            elif path.endswith('/sample.webm'):
                route.fulfill(content_type='video/webm', body=video_data)
            elif Path(harness.uploads.name, path.rsplit('/', 1)[-1]).is_file():
                route.fulfill(path=str(Path(harness.uploads.name, path.rsplit('/', 1)[-1])), content_type='image/png')
            else:
                route.fulfill(status=404, body='')
        elif path == '/innovation/api/innovation_star_content/1' and request.method == 'PUT':
            writes.append(path)
            response = harness.client.open(path, method='PUT', data=request.post_data_buffer, content_type=request.headers.get('content-type'))
            updated = harness.row()
            share[0]['copy'] = updated['WenAn'] or ''
            share[0]['images'] = [Path(value).name for value in (updated['TuPian'] or '').split(';') if value]
            route.fulfill(status=response.status_code, body=response.data, content_type=response.content_type)
        else:
            assert request.method == 'GET', 'Unexpected mutation: ' + path
            with fixture.app.test_request_context(path + ('?' + url.query if url.query else '')):
                if path.endswith('/leaderboard'):
                    html = render_template('leaderboard.html', leaders=[] if state['empty'] else leaders, leaderboard_error=state['rank_error'])
                else:
                    html = render_template('excellent_cases.html', cases=[] if state['empty'] else cases,
                        total_count=len(cases), leaderboard=[], star_share_items=[] if state['empty'] else share,
                        star_talk_items=[] if state['empty'] else talk, can_add_star_content=state['admin'],
                        can_manage_proposal_notes=state['admin'], star_editor_name='测试作者', proposal_note_max_length=2000,
                        proposal_note_saved='', proposal_note_target='', proposal_note_error='')
            route.fulfill(content_type='text/html', body=html)

    page.route('**/*', respond)
    base = 'http://preview.local/innovation/'
    def go(section):
        page.goto(base + ('leaderboard' if section == 'rank' else 'excellent_cases?tab=' + section), wait_until='networkidle')

    go('excellent')
    assert not media_requests, 'Inactive media panels must not fetch files'
    expect(page.locator('.case-wrap')).to_have_count(2)
    assert page.locator('.case-summary').first.bounding_box()['height'] < 130
    expect(page.locator('.case-bullets').nth(1).locator('li')).to_have_count(3)
    page.locator('#starSearch').fill('财经')
    expect(page.locator('.case-wrap:visible')).to_have_count(1)
    page.locator('#starSearch').fill('没有匹配')
    expect(page.locator('#starSearchEmpty')).to_be_visible()
    page.get_by_role('button', name='清空搜索').click()
    expect(page.locator('.case-wrap:visible')).to_have_count(2)
    page.locator('.case-summary-side button').first.click()
    expect(page.locator('#proposal-note-modal-1')).to_be_visible()
    page.locator('#proposal-note-modal-1').get_by_role('button', name='取消').click()
    expect(page.locator('#proposal-note-modal-1')).to_be_hidden()
    expect(page.locator('.modal-backdrop')).to_have_count(0)
    page.screenshot(path=str(OUT / 'excellent-desktop.png'), full_page=True)

    go('share')
    expect(page.locator('#tab-share .star-media[data-state="error"]')).to_have_count(1)
    expect(page.locator('#tab-share .star-media[data-state="ready"]')).to_have_count(2)
    assert not any('video' in path for path in media_requests)
    assert all('thumbnail=1' in url for url in media_urls), 'Listing must request thumbnails only'
    expect(page.get_by_role('heading', name='创新光荣墙', exact=True)).to_be_visible()
    expect(page.locator('.honor-entry')).to_have_count(2)
    # Clicking opens the original on demand; the other original is not preloaded.
    before = len(media_urls)
    page.locator('#tab-share .star-image-link').nth(1).click()
    expect(page.locator('#starImageModal')).to_be_visible()
    expect(page.locator('#starImageModal')).to_have_css('opacity', '1')
    expect(page.locator('#starImageStage')).to_have_attribute('data-state', 'ready')
    expect(page.locator('#starImagePosition')).to_have_text('2 / 2')
    assert any('thumbnail=' not in url for url in media_urls[before:])
    expect(page.locator('#starImageNext')).to_be_disabled()
    page.locator('#starImagePrev').click()
    expect(page.locator('#starImageStage')).to_have_attribute('data-state', 'error')
    expect(page.locator('#starImageRetry')).to_be_visible()
    page.locator('#starImageNext').click()
    expect(page.locator('#starImageStage')).to_have_attribute('data-state', 'ready')
    page.keyboard.press('Escape')
    expect(page.locator('#starImageModal')).to_be_hidden()
    expect(page.locator('#tab-share .star-image-link').nth(1)).to_be_focused()
    page.locator('#tab-share .star-edit-button').first.click()
    expect(page.locator('#starEditModal')).to_be_visible()
    expect(page.locator('#starEditCopy')).to_have_value(share[0]['copy'])
    original_copy = share[0]['copy']
    page.locator('#starEditCopy').fill('更新后的分享文案 <script>作为文字展示</script>')
    page.locator('#starEditSubmitButton').click()
    expect(page).to_have_url(base + 'excellent_cases?tab=share')
    expect(page.locator('#tab-share .star-copy').first).to_have_text(share[0]['copy'])
    assert len(writes) == 1
    share[0]['copy'] = original_copy
    harness.db.execute('UPDATE chuangxinxing SET WenAn = ? WHERE ID = 1', (original_copy,))
    harness.db.commit()
    go('share')
    page.locator('#tab-share .star-edit-button').first.click()
    png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lXcAAAAASUVORK5CYII=')
    new_images = [{'name': name, 'mimeType': 'image/png', 'buffer': png} for name in ('new-photo.png', 'second-photo.png')]
    page.locator('#starEditImages').set_input_files(new_images)
    expect(page.locator('#starEditImagePreview img')).to_have_count(2)
    expect(page.locator('#starEditCopy')).to_have_value(original_copy)
    page.get_by_role('button', name='取消替换', exact=True).click()
    expect(page.locator('#starEditImagePreview')).to_be_hidden()
    assert page.locator('#starEditImages').input_value() == ''
    page.locator('#starEditSubmitButton').click()
    expect(page.locator('#starEditStatus')).to_have_text('请修改文字或选择新图片')
    assert len(writes) == 1
    page.locator('#starEditImages').set_input_files(new_images)
    page.screenshot(path=str(OUT / 'edit-images-desktop.png'))
    harness.fail_writes = True
    page.locator('#starEditSubmitButton').click()
    expect(page.locator('#starEditStatus')).to_contain_text('编辑失败')
    expect(page.locator('#starEditSubmitButton')).to_be_enabled()
    expect(page.locator('#starEditImagePreview img')).to_have_count(2)
    harness.fail_writes = False
    page.locator('#starEditSubmitButton').click()
    expect(page.locator('#starEditModal')).to_be_hidden()
    expect(page.locator('#tab-share .star-media[data-state="ready"]')).to_have_count(3)
    assert harness.row()['WenAn'] == original_copy
    assert len(harness.row()['TuPian'].split(';')) == 2
    assert len(writes) == 3
    page.locator('#tab-share .star-edit-button').first.click()
    expect(page.locator('#starEditImageCount')).to_have_text('（当前 2 张）')
    expect(page.locator('#starEditImagePreview')).to_be_hidden()
    expect(page.locator('#starEditSubmitButton')).to_be_enabled()
    page.locator('#starEditImages').set_input_files(new_images)
    page.locator('#starEditModal').get_by_role('button', name='取消', exact=True).click()
    expect(page.locator('#starEditModal')).to_be_hidden()
    assert len(writes) == 3, 'Cancel must not submit an edit'
    expect(page.locator('.modal-backdrop')).to_have_count(0)
    page.screenshot(path=str(OUT / 'share-desktop.png'), full_page=True)

    go('talk')
    error_frame = page.locator('#tab-talk .star-media')
    expect(error_frame).to_have_attribute('data-state', 'error')
    expect(error_frame.get_by_text('视频暂时无法播放')).to_be_visible()
    assert error_frame.bounding_box()['height'] < 220
    assert error_frame.locator('a').get_attribute('href').endswith('/missing-video.mp4')
    before = len(media_requests)
    error_frame.get_by_role('button', name='重新加载').click()
    expect(error_frame).to_have_attribute('data-state', 'error')
    assert len(media_requests) > before
    page.get_by_role('button', name='添加内容', exact=True).click()
    expect(page.locator('#starTypeTalk')).to_be_checked()
    page.locator('#starUploadModal').get_by_role('button', name='取消').click()
    expect(page.locator('#starUploadModal')).to_be_hidden()
    expect(page.locator('.modal-backdrop')).to_have_count(0)
    page.screenshot(path=str(OUT / 'talk-desktop.png'), full_page=True)
    # A valid video uses native controls and really advances; recovery works too.
    talk[0]['videos'] = ['sample.webm']
    go('talk')
    video = page.locator('#tab-talk video')
    expect(page.locator('#tab-talk .star-media')).to_have_attribute('data-state', 'ready')
    video.evaluate('(video) => { video.muted = true; return video.play(); }')
    page.wait_for_function('document.querySelector("#tab-talk video").currentTime > 0.1')
    assert video.evaluate('(video) => video.videoWidth') == 320
    page.locator('#starSearch').fill('隐藏正在播放的内容')
    assert video.evaluate('(video) => video.paused')
    talk[0]['videos'] = ['missing-video.mp4']

    go('rank')
    expect(page.locator('.leaderboard-honor')).to_have_count(3)
    expect(page.locator('.leaderboard-honor[data-rank="3"] h2')).to_have_text(['测试成员丙', '并列第三名'])
    expect(page.locator('.leaderboard-row')).to_have_count(5)
    expect(page.locator('.leaderboard-rank-icon, .leaderboard-rank')).to_have_count(0)
    expect(page.locator('.leaderboard-honor-copy > strong')).to_have_count(3)
    page.locator('#starSearch').fill('并列')
    expect(page.locator('.leaderboard-row:visible')).to_have_count(1)
    expect(page.locator('.leaderboard-row:visible .leaderboard-position')).to_have_text('3')
    page.locator('#starSearch').fill('')
    page.screenshot(path=str(OUT / 'rank-desktop.png'), full_page=True)

    for width in (390, 768, 1024):
        page.set_viewport_size({'width': width, 'height': 1000})
        for section in ('excellent', 'share', 'talk', 'rank'):
            go(section)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), (section, width)
            assert page.locator('h1').bounding_box()['y'] < 150
            if width == 390:
                page.screenshot(path=str(OUT / (section + '-mobile.png')), full_page=True)
                if section == 'share':
                    page.locator('#tab-share .star-image-link').first.click()
                    expect(page.locator('#starImageModal')).to_have_css('opacity', '1')
                    expect(page.locator('#starImageStage')).to_have_attribute('data-state', 'ready')
                    assert page.locator('#starImageModal .modal-content').evaluate('(element) => element.scrollWidth <= element.clientWidth')
                    page.screenshot(path=str(OUT / 'image-preview-mobile.png'))
                    page.get_by_role('button', name='关闭图片预览').click()
                    expect(page.locator('#starImageModal')).to_be_hidden()
                    expect(page.locator('.modal-backdrop')).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 844})
    go('share')
    page.locator('#tab-share .star-edit-button').first.click()
    expect(page.locator('#starEditModal')).to_be_visible()
    expect(page.locator('#starEditModal')).to_have_css('opacity', '1')
    page.locator('#starEditImages').set_input_files(new_images)
    assert page.locator('#starEditForm').evaluate('(form) => form.scrollWidth <= form.clientWidth')
    page.screenshot(path=str(OUT / 'edit-images-mobile.png'), animations='disabled')
    save_button = page.locator('#starEditSubmitButton').bounding_box()
    assert save_button['y'] >= 0 and save_button['y'] + save_button['height'] <= 844
    page.locator('#starEditModal').get_by_role('button', name='取消', exact=True).click()
    state['admin'] = False
    go('share')
    expect(page.locator('.star-edit-button')).to_have_count(0)
    expect(page.locator('.star-delete-button')).to_have_count(0)
    expect(page.locator('#starUploadForm')).to_have_count(0)
    state['empty'] = True
    for section in ('excellent', 'share', 'talk', 'rank'):
        go(section)
        expect(page.locator('.star-empty:visible')).to_have_count(1)
    state['rank_error'] = True
    go('rank')
    expect(page.get_by_role('alert')).to_contain_text('暂时加载失败')
    assert not errors, errors
    browser.close()

harness.close()
print(json.dumps({'result': 'passed', 'pages': 4, 'widths': [1584, 390, 768, 1024], 'synthetic_video_playback': True, 'production_writes': 0, 'screenshots': str(OUT)}, ensure_ascii=False))
