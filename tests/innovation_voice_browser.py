"""Isolated browser regression: fake mic + real MediaRecorder/WAV conversion; no real writes."""
import io
import json
import math
import os
from pathlib import Path
import struct
import sys
import wave
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flask import render_template, session
from playwright.sync_api import sync_playwright, expect
from test_innovation_sidebar import InnovationSidebarTests
from innovation.config import DEPARTMENTS
from innovation.voice_assistant import VOICE_CATEGORIES

OUT = ROOT / 'outputs/innovation-voice-pet'
OUT.mkdir(parents=True, exist_ok=True)
ASSETS = ROOT / 'outputs/innovation-points-categories/assets'
fixture = InnovationSidebarTests(); fixture.setUp()
fake_audio = OUT / 'browser-mic.wav'
with wave.open(str(fake_audio), 'wb') as file:
    file.setnchannels(1); file.setsampwidth(2); file.setframerate(48000)
    file.writeframes(b''.join(struct.pack('<h', int(6000 * math.sin(2 * math.pi * 220 * n / 48000))) for n in range(48000 * 10)))

draft = {'title': '自动核对订单', 'problem': '每周人工核对订单耗时两小时，容易漏单。', 'solution': '自动对比订单和发货记录，将异常订单单独列出。'}
flags = {'fail_audio': False, 'fail_draft': False, 'missing': False, 'confirm': True}
calls = {'transcribe': 0, 'draft': 0, 'mock_submits': 0}
errors = []

with sync_playwright() as runtime:
    edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    browser = runtime.chromium.launch(headless=True,
        executable_path=os.environ.get('INNOVATION_TEST_BROWSER') or (str(edge) if edge.exists() else None),
        args=['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', f'--use-file-for-fake-audio-capture={fake_audio}'])
    context = browser.new_context(viewport={'width': 1440, 'height': 1000}, permissions=['microphone'])
    context.add_init_script('''
        window.testMicCalls = 0; window.testMicTracks = [];
        if (navigator.mediaDevices) {
            const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (options) => {
                window.testMicCalls++;
                const stream = await original(options);
                window.testMicTracks.push(...stream.getTracks()); return stream;
            };
        }
    ''')
    page = context.new_page()
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda dialog: dialog.accept() if flags['confirm'] else dialog.dismiss())

    def respond(route):
        req = route.request
        url = urlsplit(req.url)
        path = url.path
        if url.hostname != 'localhost':
            asset = ASSETS / path.rsplit('/', 1)[-1]
            if asset.is_file(): route.fulfill(path=str(asset))
            else: route.fulfill(body='', content_type='application/javascript')
        elif path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / path.removeprefix('/innovation/static/')))
        elif path == '/innovation/api/voice/config':
            route.fulfill(json={'success': True, 'csrf': 'test-csrf', 'audio_available': True, 'draft_available': True, 'max_seconds': 120,
                                'departments': DEPARTMENTS, 'categories': VOICE_CATEGORIES})
        elif path == '/innovation/api/voice/draft':
            assert req.headers['x-voice-csrf'] == 'test-csrf'
            assert len(req.post_data_json['text']) >= 5
            calls['draft'] += 1
            if flags['fail_draft']: route.fulfill(status=502, json={'success': False, 'message': '草稿服务暂时不可用，请重试。'})
            else:
                response = dict(draft)
                if flags['missing']: response['solution'] = ''
                route.fulfill(json={'success': True, 'draft': response, 'missing': ['solution'] if flags['missing'] else []})
        elif path == '/innovation/api/voice/transcribe':
            assert req.headers['x-voice-csrf'] == 'test-csrf'
            calls['transcribe'] += 1
            body = req.post_data_buffer
            start = body.index(b'RIFF'); length = struct.unpack_from('<I', body, start + 4)[0] + 8
            with wave.open(io.BytesIO(body[start:start+length]), 'rb') as audio:
                assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
                assert .4 <= audio.getnframes() / 16000 <= 120
            if flags['fail_audio']: route.fulfill(status=502, json={'success': False, 'message': '语音识别暂时不可用，请重试。'})
            else: route.fulfill(json={'success': True, 'text': '每周人工核对订单要花两个小时，还容易漏单。我想系统自动对比订单和发货记录，把异常订单单独列出来。'})
        elif path == '/innovation/api/submit_innovation':
            calls['mock_submits'] += 1
            payload = req.post_data_buffer
            assert payload.count(b'name="department"') == 1 and '流程与AI部'.encode() in payload
            assert b'filename="keep.png"' in payload and b'filename="remove.png"' not in payload
            route.fulfill(json={'success': True, 'notify': {'status': 'queued'}})
        elif path in ('/innovation/api/participant-avatars', '/innovation/api/participant-emblems'):
            assert req.method == 'POST'
            route.fulfill(json={'avatars': {}, 'emblems': {}})
        elif path.startswith('/innovation/api/') or path == '/api/menu_click':
            assert req.method == 'GET' or path == '/api/menu_click'
            route.fulfill(json={'success': True, 'data': {}})
        else:
            with fixture.app.test_request_context(path):
                session['feishu_user_id'] = 'qa-voice-user'
                html = render_template('submit.html' if path == '/innovation/submit' else 'base.html',
                    proposal_type='normal', departments=DEPARTMENTS, feishu_user_name='测试人员')
            route.fulfill(body=html, content_type='text/html')

    page.route('**/*', respond)
    page.goto('http://localhost/innovation/', wait_until='networkidle')
    fold = page.locator('#ivFold')
    launcher = page.locator('#ivLaunch')
    for width in (1440, 390):
        page.set_viewport_size({'width': width, 'height': 900})
        before = launcher.bounding_box()
        page.get_by_role('button', name='收起语音提案助手').click()
        expect(launcher).to_be_hidden()
        expect(fold.locator('.iv-paw')).to_be_visible()
        expect(fold.locator('.iv-fold-chevron')).to_be_hidden()
        assert page.locator('#ivDock').bounding_box()['height'] <= 44
        assert page.evaluate('box => !document.elementFromPoint(box.x + 20, box.y + 35).closest("#innovationVoice")', before)
        page.reload(wait_until='networkidle')
        expect(launcher).to_be_hidden()
        page.get_by_role('button', name='展开语音提案助手').click()
        expect(launcher).to_be_visible()
        expect(page.locator('#ivDialog')).not_to_be_visible()
        assert page.evaluate('testMicCalls') == 0
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivRecord')).to_be_enabled()
    assert page.evaluate('testMicCalls') == 0, 'Opening assistant must not activate microphone'
    page.screenshot(path=str(OUT / 'assistant-desktop.png'), animations='disabled')
    page.locator('#ivTranscript').fill('每周人工核对订单耗时两小时，我想自动比对并列出异常订单。')
    flags['missing'] = True
    page.locator('#ivGenerate').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    expect(page.locator('#ivStatus')).to_contain_text('还需要补充处理方案')
    page.locator('#ivConfirmed').check()
    expect(page.locator('#ivTransfer')).to_be_disabled()
    page.locator('#ivDraftSolution').fill(draft['solution'])
    expect(page.locator('#ivConfirmed')).not_to_be_checked()
    page.locator('#ivConfirmed').check()
    assert calls['mock_submits'] == 0
    page.screenshot(path=str(OUT / 'assistant-review-desktop.png'), animations='disabled')
    page.locator('#ivTransfer').click()
    expect(page).to_have_url('http://localhost/innovation/submit?type=normal')
    expect(page.locator('#ivFold')).to_have_count(0)
    expect(page.locator('.innovation-topbar #ivLaunch')).to_be_visible()
    expect(page.locator('#title')).to_have_value(draft['title'])
    expect(page.locator('#content')).to_have_value(draft['problem'])
    expect(page.locator('#solution')).to_have_value(draft['solution'])
    expect(page.locator('#category')).to_have_value('')
    expect(page.locator('#requiredCount')).to_have_text('必填项 4 / 6')
    assert calls['mock_submits'] == 0
    page.locator('#openProposalExample').click()
    expect(page.locator('#proposalExample')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('#title')).to_have_value(draft['title'])
    page.locator('#submitForm button[type=submit]').click()
    expect(page.locator('#category')).to_be_focused()
    expect(page.locator('#departmentError')).to_be_visible()
    assert calls['mock_submits'] == 0
    # Attachments can be added in separate picks. The payload must follow the preview.
    for filename in ('remove.png', 'keep.png'):
        page.locator('#images').set_input_files({'name': filename, 'mimeType': 'image/png', 'buffer': b'png'})
    expect(page.locator('#imagePreview img')).to_have_count(2)
    page.locator('#imagePreview button').first.click()
    page.locator('#department input[value="流程与AI部"]').check()
    page.locator('#category').select_option('工作内容及流程创新')
    expect(page.locator('#requiredCount')).to_have_text('必填项 6 / 6')
    page.locator('#submitForm button[type=submit]').click()
    expect(page.locator('#title')).to_have_value('')
    expect(page.locator('#requiredCount')).to_have_text('必填项 1 / 6')
    expect(page.locator('#departmentCount')).to_have_text('已选 0 个')
    expect(page.locator('#imagePreview img')).to_have_count(0)
    assert calls['mock_submits'] == 1

    # Existing form data needs a separate explicit replacement confirmation.
    flags['missing'] = False
    page.locator('#title').fill('手写的标题')
    page.locator('#department input[value="财经管理部"]').check()
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivRecord')).to_be_enabled()
    page.locator('#ivTranscript').fill('人工核对订单很慢，我想使用自动比对功能。')
    page.locator('#ivGenerate').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    page.locator('#ivConfirmed').check()
    flags['confirm'] = False
    page.locator('#ivTransfer').click()
    expect(page.locator('#title')).to_have_value('手写的标题')
    flags['confirm'] = True
    page.locator('#ivTransfer').click()
    expect(page.locator('#title')).to_have_value(draft['title'])
    expect(page.locator('#department input[value="财经管理部"]')).to_be_checked()
    assert calls['mock_submits'] == 1

    # Real browser capture/codec decoding, provider is isolated.
    page.goto('http://localhost/innovation/', wait_until='networkidle')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivBack')).to_be_enabled()
    page.locator('#ivBack').click()
    page.locator('#ivClear').click()
    page.locator('#ivRecord').click()
    expect(page.locator('#ivDialog')).to_have_class('iv-dialog is-recording')
    page.wait_for_timeout(1600)
    flags['fail_audio'] = True
    page.locator('#ivRecord').click()
    expect(page.locator('#ivStatus')).to_contain_text('语音识别暂时不可用')
    expect(page.locator('#ivRetry')).to_be_enabled()
    assert page.evaluate('testMicTracks.every(track => track.readyState === "ended")')
    flags['fail_audio'] = False
    flags['fail_draft'] = True
    page.locator('#ivRetry').click()
    expect(page.locator('#ivStatus')).to_contain_text('草稿服务暂时不可用')
    assert '人工核对订单' in page.locator('#ivTranscript').input_value()
    flags['fail_draft'] = False
    page.locator('#ivGenerate').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    assert calls['mock_submits'] == 1

    # Responsive dialog, reduced motion, escape/focus return, persistence.
    for width in (390, 768, 1366):
        page.set_viewport_size({'width': width, 'height': 850})
        box = page.locator('#ivDialog').bounding_box()
        assert box['x'] >= 0 and box['x'] + box['width'] <= width
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if width == 390: page.screenshot(path=str(OUT / 'assistant-review-mobile.png'), animations='disabled')
    page.emulate_media(reduced_motion='reduce')
    assert page.locator('.iv-pet-small').evaluate('(el) => getComputedStyle(el).animationName') == 'none'
    page.keyboard.press('Escape')
    expect(page.locator('#ivLaunch')).to_be_focused()
    page.reload(wait_until='networkidle')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivBack')).to_be_enabled()
    expect(page.locator('#ivDraftTitle')).to_have_value(draft['title'])

    # Closing while recording releases tracks without sending the abandoned recording.
    page.locator('#ivBack').click()
    count = calls['transcribe']
    page.locator('#ivRecord').click()
    expect(page.locator('#ivDialog')).to_have_class('iv-dialog is-recording')
    page.locator('#ivClose').click()
    assert page.evaluate('testMicTracks.every(track => track.readyState === "ended")')
    assert calls['transcribe'] == count

    # Denied permission keeps text entry usable.
    page.evaluate('() => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException("denied", "NotAllowedError"); }; }')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivRecord')).to_be_enabled()
    page.locator('#ivRecord').click()
    expect(page.locator('#ivStatus')).to_contain_text('麦克风权限未开启')
    expect(page.locator('#ivTranscript')).to_be_enabled()

    # Spoken routing is reviewable and follows the draft across navigation.
    page.locator('#ivClear').click()
    draft.update(departments=['流程与AI部', '人力资源与行政部'], category='工作内容及流程创新')
    page.locator('#ivTranscript').fill('人工核单很慢，希望自动比对订单。承接部门是流程与AI部和人力资源与行政部，创新类别是流程创新。')
    page.locator('#ivGenerate').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    expect(page.locator('#ivDepartments input:checked')).to_have_count(2)
    expect(page.locator('#ivCategories input:checked')).to_have_value('工作内容及流程创新')
    page.locator('#ivRouting summary').click()
    page.locator('#ivConfirmed').check()
    page.locator('#ivDepartments input[value="人力资源与行政部"]').uncheck()
    expect(page.locator('#ivConfirmed')).not_to_be_checked()
    page.locator('#ivDepartments input[value="供应链中心"]').check()
    page.locator('#ivConfirmed').check()
    page.locator('#ivTransfer').click()
    expect(page.locator('#department input:checked')).to_have_count(2)
    expect(page.locator('#department input[value="流程与AI部"]')).to_be_checked()
    expect(page.locator('#department input[value="供应链中心"]')).to_be_checked()
    expect(page.locator('#departmentCount')).to_have_text('已选 2 个')
    expect(page.locator('#category')).to_have_value('工作内容及流程创新')
    page.set_viewport_size({'width': 390, 'height': 720})
    # No native multi-select picker or confirmation sheet remains on mobile.
    assert page.locator('select[multiple]').count() == 0
    page.locator('#department input[value="流程与AI部"]').uncheck()
    assert page.locator('#department input').first.evaluate('(el) => el.validity.valid')
    page.locator('#department input[value="供应链中心"]').uncheck()
    assert not page.locator('#department input').first.evaluate('(el) => el.validity.valid')
    page.locator('#department label').filter(has_text='流程与AI部').click()
    page.locator('#department label').filter(has_text='人力资源与行政部').click()
    expect(page.locator('#department input:checked')).to_have_count(2)
    assert page.locator('#submitForm').evaluate('(el) => el.checkValidity()')
    page.screenshot(path=str(OUT / 'mobile-departments.png'), animations='disabled')
    # Manual choices before speaking take precedence over suggested routing.
    page.locator('#ivLaunch').click()
    page.locator('#ivBack').click()
    page.locator('#ivClear').click()
    page.locator('#ivRouting summary').click()
    page.locator('#ivDepartments input[value="品牌中心"]').check()
    page.locator('#ivCategories input[value="产品改善及创新"]').check()
    page.locator('#ivRoutingDone').click()
    page.locator('#ivTranscript').fill('希望自动比对订单，减少人工核对。')
    page.locator('#ivGenerate').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    expect(page.locator('#ivDepartments input:checked')).to_have_count(1)
    expect(page.locator('#ivDepartments input:checked')).to_have_value('品牌中心')
    expect(page.locator('#ivCategories input:checked')).to_have_value('产品改善及创新')
    page.reload(wait_until='networkidle')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivRoutingSummary')).to_contain_text('品牌中心、产品改善及创新')
    assert calls['mock_submits'] == 1
    assert not errors, errors
    browser.close()

print(json.dumps({'result': 'passed', 'calls': calls, 'real_proposal_writes': 0, 'widths': [1440, 390, 768, 1366]}))
