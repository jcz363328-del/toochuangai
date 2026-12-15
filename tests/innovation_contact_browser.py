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
        page = browser.new_page()
        page.add_init_script("""
            window.nativeCalls = 0;
            window.InnovationFeishuRecorder = {isClient: true,
                authorize: () => new Promise(resolve => { window.finishAuth = resolve; })};
            window.tt = {enterProfile: ({success}) => { window.nativeCalls++; success(); }};
        """)
        page.on('pageerror', lambda error: errors.append(str(error)))

        def respond(route):
            path = urlsplit(route.request.url).path
            if path == '/':
                return route.fulfill(body=html, content_type='text/html; charset=utf-8')
            if path.startswith('/innovation/static/'):
                return route.fulfill(path=ROOT / path.lstrip('/'))
            if path.endswith('/participant-contact'):
                requests.append(route.request.post_data_json)
                pending.append(route)
                return
            return route.fulfill(json={'emblems': {}, 'avatars': {}})

        page.route('**/*', respond)
        page.goto('https://contact.test/')
        alpha = page.locator('body > button[data-name=Alpha]')
        beta = page.locator('body > button[data-name=Beta]')
        dialog = page.locator('#participantContact')
        content = page.locator('#contactContent')
        close = dialog.locator('.person-close')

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
        assert not errors, errors
        browser.close()
    print('Card browser checks passed: immediate details despite pending SDK, shared requests, warm reopen, '
          'stale-response isolation, late-native suppression and retry after failure; no live APIs called.')


if __name__ == '__main__':
    main()
