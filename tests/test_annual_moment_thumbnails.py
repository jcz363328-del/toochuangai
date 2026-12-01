from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import Flask, redirect, render_template, send_from_directory, session, url_for
from PIL import Image

from core import annual_moment_thumbnails as thumbnails
from core import annual_moment_catalog as catalog
from shared_modules import training_media as media


class AnnualMomentThumbnailTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / 'images'
        self.images.mkdir()
        self.cache = self.root / 'cache'
        self.source = self.images / '分组' / '年会照片.jpg'
        self.source.parent.mkdir()
        Image.new('RGB', (3000, 2000), 'orange').save(self.source)
        self.original = self.source.read_bytes()
        self.extensions = {'.jpg', '.png', '.gif', '.svg'}
        project = Path(__file__).resolve().parents[1]
        self.app = Flask(__name__, template_folder=str(project / 'templates'), static_folder=str(project / 'static'))
        self.app.secret_key = 'test'
        self.app.testing = True
        self.app.config['ANNUAL_MOMENTS_CATALOG_CACHE_DIR'] = str(self.root / 'catalog')
        collect = partial(media._collect_annual_moment_files,
                          _annual_moments_file_size_label=media._annual_moments_file_size_label,
                          datetime=datetime, os=os, url_for=url_for)
        self.app.add_url_rule('/auth', 'feishu_auth', lambda: 'login')
        self.app.add_url_rule('/', 'dashboard', lambda: 'home')
        self.app.add_url_rule('/annual_moments', 'annual_moments', partial(
            media.annual_moments, _ANNUAL_MOMENTS_IMAGE_DIR=str(self.images),
            _ANNUAL_MOMENTS_VIDEO_DIR=str(self.root / 'videos'),
            _IMAGE_EXTENSIONS=self.extensions, _VIDEO_EXTENSIONS={'.mp4'},
            _collect_annual_moment_files=collect, os=os, redirect=redirect,
            render_template=render_template, session=session, url_for=url_for))
        self.app.add_url_rule('/annual_moments/thumbnails/<path:relpath>', 'annual_moment_image_thumbnail',
                               lambda relpath: thumbnails.serve_thumbnail(self.images, relpath, self.extensions, self.cache))
        self.app.add_url_rule('/annual_moments/images/<path:relpath>', 'annual_moment_image_file',
                               lambda relpath: media._send_annual_moment_file(
                                   self.images, relpath, self.extensions, os=os, redirect=redirect,
                                   send_from_directory=send_from_directory, session=session, url_for=url_for))
        self.app.add_url_rule('/annual_moments/videos/<path:relpath>', 'annual_moment_video_file', lambda relpath: '')
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state['feishu_user_id'] = 'test'
        self.url = '/annual_moments/thumbnails/分组/年会照片.jpg'

    def test_page_uses_only_lazy_thumbnails_and_keeps_original_for_click(self):
        from html.parser import HTMLParser

        class Images(HTMLParser):
            def __init__(self):
                super().__init__()
                self.images, self.originals = [], []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == 'img':
                    self.images.append(attrs)
                if 'data-full' in attrs:
                    self.originals.append(attrs['data-full'])

        parser = Images()
        parser.feed(self.client.get('/annual_moments').get_data(as_text=True))
        self.assertEqual(1, len(parser.originals))
        self.assertIn('/annual_moments/images/', parser.originals[0])
        photo, lightbox = parser.images
        self.assertIn('/annual_moments/thumbnails/', photo['src'])
        self.assertIn('?v=', photo['src'])
        self.assertEqual('lazy', photo['loading'])
        self.assertEqual('async', photo['decoding'])
        self.assertNotIn('src', lightbox)
        self.assertFalse(self.cache.exists())

    def test_thumbnail_is_small_original_stays_intact_and_response_is_private(self):
        with self.client.get(self.url) as response:
            self.assertEqual(200, response.status_code)
            self.assertEqual('image/jpeg', response.mimetype)
            self.assertIn('private', response.headers['Cache-Control'])
            preview = response.get_data()
            with Image.open(io.BytesIO(preview)) as image:
                self.assertLessEqual(max(image.size), 640)
                self.assertAlmostEqual(1.5, image.width / image.height, places=2)
            self.assertLess(len(preview), len(self.original) / 5)
        with self.client.get('/annual_moments/images/分组/年会照片.jpg') as response:
            self.assertEqual(self.original, response.get_data())
        self.assertEqual(self.original, self.source.read_bytes())

    def test_cached_preview_is_reused_and_supports_conditional_requests(self):
        with self.client.get(self.url) as response:
            etag = response.headers['ETag']
        with patch.object(thumbnails.Image, 'open', side_effect=AssertionError('cache should avoid decoding')):
            with self.client.get(self.url) as response:
                self.assertEqual(200, response.status_code)
            with self.client.get(self.url, headers={'If-None-Match': etag}) as response:
                self.assertEqual(304, response.status_code)

    def test_replacing_original_changes_preview_and_page_version(self):
        before = self.client.get('/annual_moments').get_data()
        with self.client.get(self.url) as response:
            first = response.get_data()
        Image.new('RGB', (1000, 2000), 'blue').save(self.source)
        with self.client.get(self.url) as response:
            self.assertNotEqual(first, response.get_data())
        catalog.refresh_catalog(self.images, self.extensions, self.root / 'catalog')
        self.assertNotEqual(before, self.client.get('/annual_moments').get_data())

    def test_exif_rotation_and_transparency_are_preserved_in_preview(self):
        rotated = self.images / 'rotated.jpg'
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (1600, 800), 'red').save(rotated, exif=exif)
        transparent = self.images / 'transparent.png'
        Image.new('RGBA', (100, 200), (255, 0, 0, 0)).save(transparent)
        with Image.open(thumbnails.cached_thumbnail(rotated, self.cache)) as preview:
            self.assertEqual((320, 640), preview.size)
        with Image.open(thumbnails.cached_thumbnail(transparent, self.cache)) as preview:
            self.assertEqual((100, 200), preview.size)
            self.assertEqual((255, 255, 255), preview.getpixel((0, 0)))

    def test_auth_and_invalid_paths_never_generate_preview(self):
        with self.client.session_transaction() as state:
            state.clear()
        with self.client.get(self.url) as response:
            self.assertEqual(302, response.status_code)
            self.assertTrue(response.location.endswith('/auth'))
        self.assertFalse(self.cache.exists())
        (self.root / 'outside.jpg').write_bytes(self.original)
        (self.images / 'secret.txt').write_text('secret')
        for relative in ['../outside.jpg', '..\\outside.jpg', 'secret.txt', 'missing.jpg', 'C:/outside.jpg']:
            with self.subTest(relative=relative), self.assertRaises(FileNotFoundError):
                thumbnails.resolve_source(self.images, relative, self.extensions)
        try:
            (self.images / 'escape.jpg').symlink_to(self.root / 'outside.jpg')
        except OSError:
            return
        with self.assertRaises(FileNotFoundError):
            thumbnails.resolve_source(self.images, 'escape.jpg', self.extensions)

    def test_unsupported_preview_uses_placeholder_without_loading_original(self):
        (self.images / 'vector.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        with self.assertLogs(self.app.logger, level='WARNING'):
            with self.client.get('/annual_moments/thumbnails/vector.svg') as response:
                self.assertEqual('image/svg+xml', response.mimetype)
                self.assertIn('点击查看原图', response.get_data(as_text=True))
                self.assertNotIn('Location', response.headers)

    def test_simultaneous_requests_publish_one_complete_thumbnail(self):
        with patch.object(thumbnails.Image, 'open', wraps=Image.open) as decode:
            with ThreadPoolExecutor(max_workers=6) as pool:
                paths = list(pool.map(lambda _: thumbnails.cached_thumbnail(self.source, self.cache), range(6)))
            self.assertEqual(1, decode.call_count)
        self.assertEqual(1, len(set(paths)))
        with Image.open(paths[0]) as preview:
            preview.verify()
        self.assertEqual([paths[0]], list(self.cache.iterdir()))

    def test_pages_limit_tiles_and_search_finds_files_beyond_first_page(self):
        for index in range(120):
            (self.images / f'photo-{index:03d}.jpg').write_bytes(b'photo')
        first = self.client.get('/annual_moments').get_data(as_text=True)
        self.assertEqual(60, first.count('class="photo-thumb"'))
        self.assertIn('第 1 / 3 页', first)
        self.assertIn('>121</div>', first)
        last = self.client.get('/annual_moments?page=3').get_data(as_text=True)
        self.assertEqual(1, last.count('class="photo-thumb"'))
        self.assertIn('第 3 / 3 页', last)
        found = self.client.get('/annual_moments?q=年会照片').get_data(as_text=True)
        self.assertEqual(1, found.count('class="photo-thumb"'))
        self.assertIn('年会照片.jpg', found)
        for page in ['invalid', '-10', '999999']:
            with self.subTest(page=page):
                self.assertEqual(200, self.client.get('/annual_moments?page=' + page).status_code)

    def test_video_filter_and_search_query_survive_pagination(self):
        videos = self.root / 'videos'
        videos.mkdir()
        for index in range(61):
            (videos / f'活动-{index:03d}.mp4').write_bytes(b'video')
        html = self.client.get('/annual_moments?kind=video&q=活动').get_data(as_text=True)
        self.assertEqual(0, html.count('class="photo-thumb"'))
        self.assertEqual(60, html.count('class="video-player"'))
        self.assertIn('kind=video', html)
        self.assertIn('q=%E6%B4%BB%E5%8A%A8', html)
        last = self.client.get('/annual_moments?kind=video&q=活动&page=2').get_data(as_text=True)
        self.assertEqual(1, last.count('class="video-player"'))
        self.assertIn('活动-060.mp4', last)

    def test_warm_page_avoids_filesystem_rescan_and_external_stylesheet(self):
        self.client.get('/annual_moments')
        with patch.object(catalog, '_scan', side_effect=AssertionError('cached page must not scan')):
            html = self.client.get('/annual_moments').get_data(as_text=True)
        self.assertIn('/static/vendor/fontawesome-6.0.0/css/all.min.css', html)
        self.assertNotIn('cdnjs.cloudflare.com', html)


if __name__ == '__main__':
    unittest.main()
