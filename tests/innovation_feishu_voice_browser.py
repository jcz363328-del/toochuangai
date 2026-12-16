"""Feishu H5 bridge contract regression on insecure HTTP, without real recording or writes."""
import base64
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

fixture = InnovationSidebarTests(); fixture.setUp()
audio = io.BytesIO()
with wave.open(audio, 'wb') as file:
    file.setnchannels(1); file.setsampwidth(2); file.setframerate(16000)
    file.writeframes(b''.join(struct.pack('<h', int(6000 * math.sin(2 * math.pi * 220 * n / 16000))) for n in range(16000)))
encoded = base64.b64encode(audio.getvalue()).decode()
sdk = r'''
    window.mock = {starts: 0, stops: 0, auth: 0, configs: 0, denied: false, waitAuth: false, waitRead: false, errors: []};
    const handlers = {};
    const manager = {
        onStart: fn => handlers.start = fn, onStop: fn => handlers.stop = fn, onError: fn => handlers.error = fn,
        start(options) { mock.starts++; mock.options = options; queueMicrotask(() => handlers.start()); },
        stop() { mock.stops++; queueMicrotask(() => handlers.stop({tempFilePath: 'ttfile://temp/audio.aac', fileSize: 32044})); }
    };
    window.tt = {
        authorize(options) {
            mock.auth++; mock.scope = options.scope;
            mock.authorized = () => mock.denied ? options.fail({errMsg: 'auth deny'}) : options.success({});
            if (!mock.waitAuth) queueMicrotask(mock.authorized);
        },
        getRecorderManager: () => manager,
        getFileSystemManager: () => ({readFile(options) {
            mock.readPath = options.filePath;
            mock.read = () => options.success({data: Uint8Array.from(atob('__WAV__'), c => c.charCodeAt(0)).buffer});
            if (!mock.waitRead) queueMicrotask(mock.read);
        }})
    };
    window.h5sdk = {
        config(options) {
            mock.configs++; mock.signed = options;
            queueMicrotask(() => {
                if (!window.configError) { options.onSuccess({}); return; }
                const error = typeof window.configError === 'object' ? window.configError : {errno: window.configError};
                options.onFail(error); mock.errors.forEach(callback => callback(error));
            });
        },
        error(callback) { mock.errors.push(callback); },
        ready(callback) { queueMicrotask(callback); }
    };
'''.replace('__WAV__', encoded)
calls = {'sign': 0, 'transcribe': 0, 'draft': 0}
errors = []
diagnostics = []
flags = {'sdk_error': False, 'sign_error': False}

with sync_playwright() as p:
    edge = Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
    browser = p.chromium.launch(headless=True, executable_path=os.environ.get('INNOVATION_TEST_BROWSER') or (str(edge) if edge.exists() else None))
    context = browser.new_context(user_agent='Mozilla/5.0 (Linux; Android 14) Chrome/130.0 Mobile Lark/7.35.0 Feishu', viewport={'width': 1200, 'height': 900})
    page = context.new_page()
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda dialog: dialog.accept())

    def respond(route):
        req = route.request
        url = urlsplit(req.url)
        if 'h5-js-sdk-' in url.path:
            if flags['sdk_error']: route.abort()
            else: route.fulfill(body=sdk, content_type='application/javascript')
        elif url.hostname != 'voice.test':
            asset = ROOT / 'outputs/innovation-points-categories/assets' / url.path.rsplit('/', 1)[-1]
            if asset.is_file(): route.fulfill(path=str(asset))
            else: route.fulfill(body='', content_type='application/javascript')
        elif url.path.startswith('/innovation/static/'):
            route.fulfill(path=str(ROOT / 'innovation/static' / url.path.removeprefix('/innovation/static/')))
        elif url.path == '/innovation/api/voice/config':
            route.fulfill(json={'success': True, 'csrf': 'test-csrf', 'audio_available': True, 'draft_available': True,
                                'departments': DEPARTMENTS, 'categories': VOICE_CATEGORIES, 'https_origin': 'https://voice.test'})
        elif url.path == '/innovation/api/voice/feishu-diagnostic':
            assert req.headers['x-voice-csrf'] == 'test-csrf'
            diagnostics.append(req.post_data_json)
            route.fulfill(json={'success': True})
        elif url.path == '/innovation/api/voice/feishu-config':
            assert req.headers['x-voice-csrf'] == 'test-csrf'
            assert req.post_data_json['url'] == 'http://voice.test/innovation/?section=test&x=1'
            calls['sign'] += 1
            if flags['sign_error']: route.fulfill(status=502, json={'success': False, 'message': '暂时无法连接飞书录音服务'})
            else: route.fulfill(json={'success': True, 'appId': 'test-app', 'timestamp': 1700000000000, 'nonceStr': 'nonce', 'signature': 'signature'})
        elif url.path == '/innovation/api/voice/transcribe':
            calls['transcribe'] += 1
            assert req.headers['x-voice-csrf'] == 'test-csrf'
            body = req.post_data_buffer
            start = body.index(b'RIFF'); length = struct.unpack_from('<I', body, start + 4)[0] + 8
            with wave.open(io.BytesIO(body[start:start + length]), 'rb') as file:
                assert (file.getnchannels(), file.getsampwidth(), file.getframerate()) == (1, 2, 16000)
            route.fulfill(json={'success': True, 'text': '人工核单容易漏单，希望自动比对并列出异常。'})
        elif url.path == '/innovation/api/voice/draft':
            calls['draft'] += 1
            route.fulfill(json={'success': True, 'draft': {'title': '自动核单', 'problem': '人工核单容易漏单', 'solution': '自动比对并列出异常',
                                                       'departments': ['流程与AI部'], 'category': '工作内容及流程创新'}})
        elif url.path in ('/innovation/api/participant-avatars', '/innovation/api/participant-emblems'):
            assert req.method == 'POST' and set(req.post_data_json) == {'names', 'me'}
            route.fulfill(json={'success': True, 'avatars': {}, 'emblems': {}})
        elif url.path.startswith('/innovation/api/') or url.path == '/api/menu_click':
            assert req.method == 'GET' or url.path == '/api/menu_click', 'No proposal writes allowed'
            route.fulfill(json={'success': True, 'data': {}})
        else:
            with fixture.app.test_request_context('/innovation/'):
                session['feishu_user_id'] = 'qa-feishu-user'
                html = render_template('base.html')
            route.fulfill(body=html, content_type='text/html')

    page.route('**/*', respond)
    url = 'http://voice.test/innovation/?section=test&x=1#fragment'
    page.goto(url, wait_until='networkidle')
    assert page.evaluate('!isSecureContext && !navigator.mediaDevices')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivStatus')).to_contain_text('已连接飞书录音')
    expect(page.locator('#ivRecord')).to_be_enabled()
    assert page.evaluate('mock.auth === 0 && mock.starts === 0')  # Opening is not consent to record.
    assert page.evaluate("mock.signed.jsApiList.includes('getRecorderManager') && mock.signed.jsApiList.includes('authorize')")
    assert page.evaluate("mock.signed.jsApiList.includes('enterProfile') && mock.signed.jsApiList.includes('enterChat')")
    page.locator('#ivRecord').click()
    expect(page.locator('#ivDialog')).to_have_class('iv-dialog is-recording')
    assert page.evaluate("mock.scope === 'scope.record' && mock.options.duration === 120000 && mock.options.sampleRate === 16000")
    page.locator('#ivRecord').click()
    expect(page.locator('#ivReviewView')).to_be_visible()
    expect(page.locator('#ivDraftTitle')).to_have_value('自动核单')
    expect(page.locator('#ivRoutingSummary')).to_contain_text('流程与AI部、工作内容及流程创新')
    expect(page.locator('#ivTransfer')).to_be_disabled()
    assert calls['transcribe'] == calls['draft'] == 1
    assert page.evaluate("mock.readPath === 'ttfile://temp/audio.aac'")

    # Reopen reuses initialized SDK, but permission remains explicit per recording.
    page.locator('#ivClose').click(); page.locator('#ivLaunch').click()
    expect(page.locator('#ivBack')).to_be_enabled(); page.locator('#ivBack').click()
    assert calls['sign'] == 1
    page.evaluate('mock.denied = true')
    page.locator('#ivRecord').click()
    expect(page.locator('#ivStatus')).to_contain_text('麦克风权限未开启')
    expect(page.locator('#ivTranscript')).to_be_enabled()
    assert page.evaluate('mock.starts === 1')

    # Closing while permission is pending must not start a late recording.
    page.evaluate('mock.denied = false; mock.waitAuth = true')
    page.locator('#ivRecord').click(); page.locator('#ivClose').click()
    page.evaluate('mock.authorized()')
    assert page.evaluate('mock.starts === 1')
    assert calls['transcribe'] == 1

    # Closing during capture discards audio and stops the native recorder.
    page.evaluate('mock.waitAuth = false')
    page.locator('#ivLaunch').click(); expect(page.locator('#ivRecord')).to_be_enabled()
    page.locator('#ivRecord').click()
    expect(page.locator('#ivDialog')).to_have_class('iv-dialog is-recording')
    page.locator('#ivClose').click()
    assert page.evaluate('mock.stops === 2')
    assert calls['transcribe'] == 1

    # A file read completing after close must not transcribe or replace the draft.
    page.locator('#ivLaunch').click(); expect(page.locator('#ivRecord')).to_be_enabled()
    page.evaluate('mock.waitRead = true')
    page.locator('#ivRecord').click(); expect(page.locator('#ivDialog')).to_have_class('iv-dialog is-recording')
    page.locator('#ivRecord').click(); page.locator('#ivClose').click(); page.evaluate('mock.read()')
    assert calls['transcribe'] == 1

    # SDK authorization failures are actionable and never block text entry.
    page.reload(wait_until='networkidle'); page.evaluate('window.configError = 333448')
    page.locator('#ivLaunch').click()
    expect(page.locator('#ivStatus')).to_contain_text('应用安全设置')
    expect(page.locator('#ivRecord')).to_be_disabled()
    expect(page.locator('#ivTranscript')).to_be_enabled()
    page.locator('#ivClose').click(); page.evaluate('window.configError = 0'); page.locator('#ivLaunch').click()
    expect(page.locator('#ivRecord')).to_be_enabled()
    assert page.evaluate('mock.auth === 0')

    # Real native clients use code/msg or errorCode/errorMessage, not only errno.
    for failure, expected, code in [
        ({'code': 333448, 'msg': 'domain error'}, '应用安全设置', 333448),
        ({'errorCode': 333441, 'errorMessage': 'private-ticket server-only-secret'}, '333441', 333441),
        ({'code': 1014, 'message': 'network error'}, '错误码 1014', 1014),
        ({'errno': 2601002, 'errorCode': 333448, 'errString': 'Authentication failed'}, '应用安全设置', 333448),
        ({'errno': 2601002, 'errString': 'Authentication failed. private-ticket server-only-secret (error code: 333441)'}, '333441', 333441),
        ({'code': 2601002, 'msg': '{"errorCode":333447,"errorMessage":"private-ticket"}'}, '应用安全设置', 333447),
    ]:
        page.reload(wait_until='networkidle')
        page.evaluate('(error) => window.configError = error', failure)
        count = len(diagnostics)
        with page.expect_response('**/innovation/api/voice/feishu-diagnostic'):
            page.locator('#ivLaunch').click()
        expect(page.locator('#ivStatus')).to_contain_text(expected)
        expect(page.locator('#ivStatus')).not_to_contain_text('private-ticket')
        expect(page.locator('#ivTranscript')).to_be_enabled()
        assert diagnostics[count:] == [{'stage': 'config', 'code': code}]

    flags['sdk_error'] = True
    page.reload(wait_until='networkidle'); page.locator('#ivLaunch').click()
    expect(page.locator('#ivStatus')).to_contain_text('组件加载失败')
    expect(page.locator('#ivTranscript')).to_be_enabled()
    assert not errors, errors

    # The real native recorder is mobile-only. Desktop HTTP explains the
    # limitation; HTTPS uses browser recording without attempting native auth.
    desktop = browser.new_context(user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Lark/7.35.0 Feishu')
    desktop_page = desktop.new_page()
    desktop_page.route('**/*', respond)
    signs_before = calls['sign']
    desktop_page.goto(url, wait_until='networkidle')
    desktop_page.locator('#ivLaunch').click()
    expect(desktop_page.locator('#ivStatus')).to_contain_text('电脑端飞书不支持')
    expect(desktop_page.locator('#ivHttpsLink')).to_be_visible()
    expect(desktop_page.locator('#ivHttpsLink')).to_have_attribute('href', url.replace('http:', 'https:'))
    expect(desktop_page.locator('#ivRecord')).to_be_disabled()
    expect(desktop_page.locator('#ivTranscript')).to_be_enabled()
    desktop_page.goto(url.replace('http:', 'https:'), wait_until='networkidle')
    desktop_page.locator('#ivLaunch').click()
    expect(desktop_page.locator('#ivRecord')).to_be_enabled()
    expect(desktop_page.locator('#ivHttpsLink')).to_be_hidden()
    assert calls['sign'] == signs_before
    assert desktop_page.evaluate('!window.mock')
    desktop.close()
    browser.close()

print(json.dumps({'result': 'passed', 'http_feishu_bridge': True, 'calls': calls, 'real_recordings_or_proposal_writes': 0}))
