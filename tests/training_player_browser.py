"""Run with Playwright Chromium and FFmpeg (or set FFMPEG_BINARY to its executable)."""
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from flask import Flask, render_template, send_file
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared_modules.training_media import render_training_course


def player_site(clip):
    app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    app.add_url_rule('/', 'dashboard')
    app.add_url_rule('/training_videos', 'training_videos')

    @app.get('/course')
    def course():
        videos = [
            dict(name=f'课程 ({i}).MP4', url=f'/clip/{i}', status_url=f'/status/{i}')
            for i in sorted(range(1, 331), key=str)
        ]
        return render_training_course(
            render_template, page_title='培训测试',
            grouped_videos=[dict(folder_name='第一章', videos=videos)],
        )

    @app.get('/clip/<int:number>')
    @app.get('/smooth/<int:number>')
    def video(number):
        return send_file(clip, mimetype='video/webm', conditional=True)

    @app.post('/status/<int:number>')
    def status(number):
        return {'status': 'ready', 'url': f'/smooth/{number}'}

    return app


def run():
    with TemporaryDirectory() as tmp, sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 320, 'height': 180})
        page.set_default_timeout(5000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        # Use a seekable local clip, so native video keyboard handling is exercised too.
        clip = Path(tmp) / 'sample.webm'
        frame = page.screenshot(type='jpeg')
        subprocess.run([
            os.getenv('FFMPEG_BINARY') or 'ffmpeg', '-loglevel', 'error', '-f', 'image2pipe',
            '-framerate', '2', '-c:v', 'mjpeg', '-i', 'pipe:0', '-c:v', 'libvpx-vp9',
            '-g', '4', '-pix_fmt', 'yuv420p', str(clip),
        ], input=frame * 90, check=True)
        page.set_viewport_size({'width': 1366, 'height': 768})

        def at(seconds):
            page.wait_for_function(
                't => !videoPlayer.seeking && Math.abs(videoPlayer.currentTime - t) < 0.1', arg=seconds,
            )

        with make_server('127.0.0.1', 0, player_site(clip)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                page.goto(f'http://127.0.0.1:{server.server_port}/course')
                check_player(page, at)
                assert not errors, errors
            finally:
                browser.close()
                server.shutdown()


def check_player(page, at):
    page.wait_for_function("videoPlayer.src.endsWith('/smooth/1') && videoPlayer.readyState >= 1")
    assert page.evaluate('lessonList.clientHeight < innerHeight && lessonList.scrollHeight > innerHeight')
    page.locator('#forward').click()
    at(10)
    page.locator('#videoPlayer').focus()
    page.keyboard.press('ArrowRight')
    at(20)
    page.evaluate('videoPlayer.requestFullscreen()')
    page.keyboard.press('ArrowRight')
    at(30)
    page.keyboard.press('ArrowLeft')
    at(20)
    page.evaluate('document.exitFullscreen()')
    page.locator('#courseSearch').fill('课程')
    page.keyboard.press('ArrowLeft')
    assert page.evaluate('courseSearch.selectionStart') == 1
    at(20)
    page.locator('#videoQuality').select_option('original')
    page.wait_for_function("videoPlayer.src.endsWith('/clip/1') && videoPlayer.readyState >= 1")
    at(20)
    page.locator('#nextLesson').click()
    expect(page.locator('#currentVideoName')).to_have_text('课程 (2)')
    expect(page.locator('#downloadVideo')).to_have_attribute('href', '/clip/2')
    page.locator('#previousLesson').click()
    expect(page.locator('#resume')).to_contain_text('0:20')
    page.locator('#rewind').click()
    at(0)
    for _ in range(5):
        page.keyboard.press('ArrowRight')
    at(45)
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#courseSearch').fill('(330)')
    page.locator('.lesson:visible').click()
    page.locator('#locate').click()
    expect(page.locator('.lesson').last).to_be_in_viewport()
    expect(page.locator('#nextLesson')).to_be_disabled()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


if __name__ == '__main__':
    run()
