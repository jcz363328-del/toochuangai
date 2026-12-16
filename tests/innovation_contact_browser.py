"""Exercise card latency and request races with every API response held in memory."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from flask import Blueprint, Flask, render_template, session
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
app = Flask(__name__, template_folder=str(ROOT / 'innovation/templates'))
app.secret_key = 'contact-browser-fixture'
app.register_blueprint(Blueprint('innovation', __name__, static_folder=str(ROOT / 'innovation/static'),
                                 url_prefix='/innovation'))
with app.test_request_context('/'):
    session['feishu_user_id'] = 'ou_viewer'
    html = '<!doctype html><meta charset="utf-8"><button class="proposal-person" data-name="Alpha">Alpha</button>'
    html += '<button class="proposal-person" data-name="Beta">Beta</button>'
    html += render_template('_participant_card.html')


def card(name):
    return dict(success=True, name=name, nickname='', open_id='ou_' + name,
                avatar='', city='City ' + name, department='Department ' + name,
                leader='', leader_avatar='', chat_url='https://example.test/chat/' + name)


def main():
    pending, requests, errors = [], [], []
    with sync_playwright() as runtime:
        edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
        browser = runtime.chromium.launch(headless=True, executable_path=os.getenv('INNOVATION_TEST_BROWSER')
                                          or (str(edge) if edge.exists() else None))
        page = browser.new_page(user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Feishu/7.35.0')
        page.add_init_script("""
            window.nativeCalls = 0;
            window.InnovationFeishuRecorder = {isClient: true,
                authorize: () => new Promise(resolve => { window.finishAuth = resolve; })};
            window.tt = {enterProfile: ({success}) => { window.nativeCalls++; success(); }};
        """)
        page.on('pageerror', lambda error: errors.append(str(error)))

        links, signatures = [], []

        def respond(route):
            path = urlsplit(route.request.url).path
            if path.startswith('/chat/'):
                links.append(route.request.url)
                return route.fulfill(body='AppLink', content_type='text/html')
            if path == '/':
                return route.fulfill(body=html, content_type='text/html; charset=utf-8')
            if path.startswith('/innovation/static/'):
                return route.fulfill(path=ROOT / path.lstrip('/'))
            if path.endswith('/participant-contact'):
                requests.append(route.request.post_data_json)
                pending.append(route)
                return
            if path.endswith('/voice/config'):
                return route.fulfill(json={'csrf': 'test-csrf'})
            if path.endswith('/voice/feishu-config'):
                assert route.request.headers['x-voice-csrf'] == 'test-csrf'
                signatures.append(route.request.post_data_json)
                return route.fulfill(json={'success': True, 'appId': 'test-app'})
            return route.fulfill(json={'emblems': {}, 'avatars': {}})

        page.context.route('**/*', respond)
        page.goto('https://contact.test/')
        alpha = page.locator('body > button[data-name=Alpha]')
        beta = page.locator('body > button[data-name=Beta]')
        dialog = page.locator('#participantContact')
        content = page.locator('#contactContent')
        close = dialog.locator('.person-close')
        message = dialog.locator('.person-actions a')

        def expect_link(button, name):
            count = len(links)
            with page.context.expect_page(timeout=2500) as new_page:
                button.click()
            popup = new_page.value
            expect(popup).to_have_url('https://example.test/chat/' + name)
            popup.close()
            expect(dialog).to_be_hidden()
            assert links[count:] == ['https://example.test/chat/' + name]

        alpha.click()
        expect(dialog).to_be_visible()
        expect(content).to_be_hidden()
        page.wait_for_function('document.querySelector("#participantContact").open')
        assert len(pending) == len(requests) == 1
        pending.pop().fulfill(json=card('Alpha'))
        # This must pass while SDK authorization is still unresolved.
        expect(content).to_be_visible(timeout=800)
        expect(page.locator('#contactCity')).to_have_text('City Alpha')
        assert page.evaluate('window.nativeCalls') == 0
        close.click()
        alpha.click()
        expect(content).to_be_visible()
        assert len(requests) == 1, 'Focus, hover and repeated click must share one result'
        close.click()

        # A response for a closed card cannot overwrite the next person's card.
        beta.click()
        page.wait_for_timeout(50)
        assert len(pending) == 1
        close.click()
        alpha.click()
        expect(page.locator('#contactName')).to_have_text('Alpha')
        pending.pop().fulfill(json=card('Beta'))
        expect(page.locator('#contactName')).to_have_text('Alpha')
        expect(page.locator('#contactCity')).to_have_text('City Alpha')
        close.click()

        # Let native authorization finish after the deadline: it must not pop up late.
        beta.click()
        expect(content).to_be_visible()
        page.wait_for_timeout(1350)
        page.evaluate('window.finishAuth()')
        page.wait_for_timeout(50)
        assert page.evaluate('window.nativeCalls') == 0
        expect(dialog).to_be_visible()
        close.click()

        # A failed lookup is retried rather than becoming a cached error.
        page.reload()
        alpha.click()
        page.wait_for_timeout(50)
        pending.pop().fulfill(status=503, json={'success': False, 'message': 'Unavailable'})
        expect(page.locator('#contactStatus')).to_have_text('Unavailable')
        close.click()  # Restored keyboard focus may start the retry before the next click.
        alpha.click()
        page.wait_for_timeout(50)
        assert len(pending) == 1
        pending.pop().fulfill(json=card('Alpha'))
        expect(content).to_be_visible()

        # Cold bridge: navigation must work before authorization and suppress a late profile.
        expect_link(message, 'Alpha')
        page.evaluate("window.finishAuth('test-app')")
        assert page.evaluate('window.nativeCalls') == 0

        # Exercise the real desktop signing bridge with a local SDK stub.
        page.add_script_tag(path=ROOT / 'innovation/static/js/feishu-voice-recorder.js')
        page.evaluate("""() => {
            window.calls = {access: [], chats: []};
            window.h5sdk = {
                config(options) { calls.apis = options.jsApiList; options.onSuccess(); },
                ready(callback) { callback(); }
            };
            window.tt = {
                requestAccess(options) {
                    calls.access.push([options.appID, options.scopeList]);
                    window.grant = options.success;
                },
                enterProfile(options) { options.fail(); },
                enterChat(options) { calls.chats.push(options.openid); window.chat = options; }
            };
        }""")
        alpha.click()
        page.wait_for_function('window.grant !== undefined')
        assert page.evaluate('calls.apis') == ['enterProfile', 'enterChat']
        assert page.evaluate('calls.access') == [['test-app', []]]
        expect_link(message, 'Alpha')
        page.evaluate('grant()')
        assert page.evaluate('calls.chats') == []

        alpha.click()
        expect(content).to_be_visible()
        count = len(requests)
        # Two clicks in the same task should make exactly one immediate native call.
        assert message.evaluate('a => { a.click(); a.click(); return calls.chats; }') == ['ou_Alpha']
        page.evaluate('chat.success()')
        expect(dialog).to_be_hidden()
        assert len(requests) == count and len(links) == 2

        beta.click()
        page.wait_for_timeout(50)
        pending.pop().fulfill(json=card('Beta'))
        dialog.locator('[data-call="语音"]').click()
        page.evaluate('() => { tt.enterChat = o => { calls.chats.push(o.openid); o.fail(); }; }')
        expect_link(dialog.locator('#contactCall a'), 'Beta')
        assert page.evaluate('calls.chats') == ['ou_Alpha', 'ou_Beta']
        assert len(signatures) == 1 and page.evaluate('calls.access.length') == 1

        # An absent callback must not automatically open another chat.
        page.evaluate('() => { tt.enterChat = o => { window.chat = o; }; }')
        beta.click()
        message.click()
        expect(page.locator('#contactStatus')).to_contain_text('再点一次', timeout=4500)
        assert len(links) == 3
        expect_link(message, 'Beta')
        alpha.click()
        page.evaluate('chat.fail()')
        expect(dialog).to_be_visible()
        assert len(links) == 4
        close.click()

        page.evaluate('window.InnovationFeishuRecorder = undefined; window.tt = undefined')
        alpha.click()
        expect_link(message, 'Alpha')

        # Old SDK, unsupported client API (103), and an explicit rejection.
        # Only the first two may use the legacy login prerequisite for enterChat.
        for mode in ('missing', 'unsupported', 'denied'):
            page.reload()
            page.evaluate("""mode => {
                window.InnovationFeishuRecorder.authorize = async () => 'test-app';
                window.legacy = [];
                window.chats = [];
                window.tt = {
                    requestAuthCode(o) { legacy.push(o.appId); o.success(); },
                    enterChat(o) { chats.push(o.openid); o.success(); }
                };
                if (mode !== 'missing') {
                    tt.requestAccess = o => o.fail({errno: mode === 'unsupported' ? 103 : 1001});
                }
            }""", mode)
            with page.expect_request('**/participant-contact'):
                alpha.click()
            pending.pop().fulfill(json=card('Alpha'))
            expect(content).to_be_visible()
            if mode == 'denied':
                expect_link(message, 'Alpha')
                assert page.evaluate('[legacy, chats]') == [[], []]
            else:
                message.click()
                expect(dialog).to_be_hidden()
                assert page.evaluate('[legacy, chats]') == [['test-app'], ['ou_Alpha']]
        assert not errors, errors
        browser.close()
    print('Card browser checks passed: immediate details despite pending SDK, shared requests, warm reopen, '
          'stale-response isolation, late-native suppression, native chat and link fallbacks; no live APIs called.')


if __name__ == '__main__':
    main()
