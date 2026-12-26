"""Run with python tests/report_submission_browser.py. All HTTP requests are intercepted."""

import base64
import re
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = "https://reports.test"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def run(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 830})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(4500)
    env = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=True)
    env.globals["url_for"] = lambda endpoint, filename="": (
        "/static/" + filename if filename else "/dashboard/" + endpoint.removeprefix("dashboard_").replace("_", "-"))
    receipts, attempts = {}, []
    mode = "lost-response"
    draft = {}

    def intercept(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.hostname != 'reports.test':
            return route.abort()
        if path.startswith('/dashboard/'):
            view = path.rsplit('/', 1)[-1].replace('-', '_')
            html = env.get_template(f'日报与报告/{view}.html').render(user_name="测试用户")
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        if path.startswith('/static/'):
            return route.fulfill(path=ROOT / path.lstrip('/'))
        if path.endswith('/report_cache'):
            return route.fulfill(json=dict(success=True, data=draft))
        if path.endswith('/report_draft'):
            draft["draft_html"] = "<p>云端正文</p>"
            return route.fulfill(json=dict(success=True, data=draft))
        if path.endswith('/report_submit'):
            raw = request.post_data_buffer
            key = re.search(rb'name="request_id"\r\n\r\n([a-f0-9]+)', raw)[1].decode()
            attempts.append((key, raw))
            if mode == "offline":
                return route.abort()
            receipt = dict(request_id=key, report_id="report-1", report_kind="日报",
                           submitted_at="2026-12-26 18:32:59", image_count=raw.count(b'name="images"'),
                           stage="analyzing")
            receipts[key] = receipt
            draft.clear()
            if mode == "lost-response":
                return route.abort()
            return route.fulfill(json=dict(success=True, data=receipt))
        if path.endswith('/report_submission_status'):
            params = request.post_data_json
            key = params.get("request_id")
            rows = [r for r in receipts.values() if not key or r['request_id'] == key]
            if params.get('retry'):
                rows[0]['stage'] = 'sent'
            return route.fulfill(json=dict(success=True, data=rows))
        if path.endswith('/report_history'):
            row = dict(wendangid='report-1', xingming='测试用户', riqi='2026-12-26', leixing='日报',
                       biaoti='测试日报', zhengwen='正文')
            return route.fulfill(json=dict(success=True, data=dict(uploaded=[row], received=[], stats={})))
        return route.fulfill(json=dict(success=True, data=[]))

    page.route("**/*", intercept)
    center_url = URL + '/dashboard/xiaotu-report-center'
    page.goto(center_url)
    submit = page.locator("#submitReportBtn")
    editor = page.locator('#crowdTemplateRich')
    expect(submit).to_be_enabled()
    editor.fill("先保存草稿")
    page.click('#saveDraftBtn')
    expect(page.locator('#reportAutosaveState')).to_contain_text('已同步云端')
    editor.fill('本机最新内容')
    expect(page.locator('#reportAutosaveState')).to_contain_text('已保存到本机')
    page.reload()
    expect(submit).to_be_enabled()
    expect(editor).to_contain_text('本机最新内容')
    page.set_input_files('#reportImageInput', [
        dict(name=name, mimeType="image/png", buffer=PNG) for name in ['a.png', 'b.png']])
    expect(editor.locator('img')).to_have_count(2)
    editor.locator('img').first.evaluate("node => node.remove()")
    submit.evaluate('btn => {btn.click(); btn.click()}')
    expect(page.locator('#receiptTitle')).to_have_text('日报提交成功')
    assert len(attempts) == 1
    assert b"data:image" not in attempts[0][1]
    assert attempts[0][1].count(b'name="images"') == 1
    assert b"about:blank" in attempts[0][1]
    expect(page.locator('#receiptImages')).to_have_text('1 张')
    expect(page.locator('#receiptProgress')).to_contain_text('AI 正在')
    rect = page.locator("#reportReceipt").bounding_box()
    assert rect['x'] >= 0 and rect['width'] + rect['x'] <= width
    if __name__ == '__main__' and (ROOT / 'tmp').exists():
        page.screenshot(path=ROOT / 'tmp' / f'report-receipt-{width}.png')
    page.click('#receiptClose')
    page.reload()
    expect(submit).to_be_enabled()
    expect(editor).to_have_text('')
    assert page.evaluate("localStorage.getItem(getReportDraftStorageKey())") is None
    mode = 'offline'
    editor.fill("断网测试")
    submit.click()
    expect(page.locator('#receiptRetry')).to_be_visible()
    expect(editor).to_have_text("断网测试")
    mode = 'ok'
    page.click('#receiptRetry')
    expect(page.locator('#receiptTitle')).to_have_text('日报提交成功')
    assert len(attempts) == 3 and attempts[1][0] == attempts[2][0]
    receipts.clear()
    receipts[attempts[2][0]] = dict(request_id=attempts[2][0], report_id="report-1", stage="notify_failed")
    page.click('#receiptLink')
    expect(page.locator('#detailTags [data-report-progress]')).to_contain_text("重试失败通知")
    page.click('#detailTags [data-report-progress] button')
    expect(page.locator('#detailTags [data-report-progress]')).to_contain_text('飞书通知已发送')
    assert not errors, errors
    page.close()
    print(f"width={width}: submission, recovery, draft, retry, history passed")


if __name__ == '__main__':
    with sync_playwright() as runtime:
        chromium = runtime.chromium.launch()
        try:
            for viewport in (1440, 390):
                run(chromium, viewport)
        finally:
            chromium.close()
