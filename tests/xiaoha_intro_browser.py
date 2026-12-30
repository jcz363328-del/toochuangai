"""Smoke test for the local Xiaoha portal and direct Streamlit entry points.

Run with .venv/Scripts/python.exe tests/xiaoha_intro_browser.py while the
portal and Xiaoha are running. No uploads or jobs are submitted.
"""
import os

from playwright.sync_api import expect, sync_playwright


PORTAL = "http://127.0.0.1:8000/visual_design_dept/image_tool"
DIRECT = os.environ.get("XIAOHA_DIRECT_URL", "http://127.0.0.1:8501/lashforge/")


def launch(browser, url, scenario="play", pending=None):
    page = browser.new_page(reduced_motion="reduce" if scenario == "reduced" else "no-preference")
    if pending is not None:
        page.route("**/*.mp4", lambda route: pending.append(route), times=1)
    elif scenario == "blocked":
        page.route("**/*.mp4", lambda route: route.abort())
    page.add_init_script("""
        window.introEvents = [];
        for (const name of ['play', 'ended']) {
            document.addEventListener(name, e => {
                if (e.target.matches?.('#xiaoha-intro video')) window.introEvents.push(name);
            }, true);
        }
    """)
    page.goto(url, wait_until="domcontentloaded")
    return page


def check_playback(browser, url):
    pending = []
    page = launch(browser, url, pending=pending)
    workbench = page.frame_locator('#lashforge-frame') if url == PORTAL else page
    video = page.locator('#xiaoha-intro video')
    expect(video).to_be_visible(timeout=10000)
    # While video bytes are held back the still must already cover the app.
    page.wait_for_function("document.querySelector('#xiaoha-intro-still')?.naturalWidth === 1920")
    assert page.locator("#xiaoha-intro-still").bounding_box() == video.bounding_box()
    expect(page.locator(".xiaoha-waiting-spinner")).to_have_count(0)
    assert len(pending) == 1
    pending[0].continue_()
    page.wait_for_function("document.querySelector('#xiaoha-intro video')?.currentTime > 0", timeout=4000)
    expect(page.locator("#xiaoha-intro-still")).to_have_count(0, timeout=1200)
    assert video.evaluate("v => [v.duration, v.videoWidth, v.videoHeight, v.muted, v.playsInline]") == [
        3, 1920, 1080, True, True,
    ]
    expect(video).to_have_count(0, timeout=5000)
    expect(workbench.locator('.feature-title')).to_be_visible(timeout=10000)
    assert page.evaluate("introEvents") == ['play', 'ended']
    if url == PORTAL:
        assert workbench.locator('body').evaluate("() => window.introEvents") == []
    else:
        workbench.get_by_test_id('stSidebar').get_by_role('button', name='图片尺寸放大', exact=True).click()
        expect(workbench.locator('.feature-title')).to_contain_text('图片尺寸放大')
        expect(video).to_have_count(0)
        assert page.evaluate("introEvents") == ['play', 'ended']
    page.close()


def check_skip_and_fallback(browser):
    for event in ('click', 'escape', 'blocked', 'reduced'):
        page = launch(browser, DIRECT, event)
        if event in ('click', 'escape'):
            expect(page.locator('#xiaoha-intro')).to_be_visible()
            if event == 'click':
                page.locator('#xiaoha-intro').click()
            else:
                page.keyboard.press('Escape')
        expect(page.locator('.feature-title')).to_be_visible(timeout=10000)
        expect(page.locator('#xiaoha-intro')).to_have_count(0, timeout=1200)
        if event == 'reduced':
            assert page.evaluate("introEvents") == []
        page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        for entry in (PORTAL, DIRECT):
            check_playback(browser, entry)
        check_skip_and_fallback(browser)
        browser.close()
    print("Xiaoha intro checks passed")
