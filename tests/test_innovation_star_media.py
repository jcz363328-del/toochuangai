"""Verify media delivery with disposable files, without touching uploaded media."""
from pathlib import Path
from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import Flask
from PIL import Image
from innovation.innovation_blueprint import innovation_bp
from innovation import web_app as innovation_module


class InnovationStarMediaTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = 'test-only'
        self.app.register_blueprint(innovation_bp)
        self.client = self.app.test_client()

    def login(self):
        with self.client.session_transaction() as session:
            session['feishu_user_id'] = 'test-user'

    def test_thumbnail_is_small_cached_private_and_keeps_original_unchanged(self):
        with TemporaryDirectory() as directory, patch.object(innovation_module, 'INNOVATION_STAR_MEDIA_FOLDER', directory):
            source = Path(directory, 'large.png')
            Image.effect_noise((2800, 1800), 80).convert('RGB').save(source)
            original = source.read_bytes()
            url = '/innovation/innovation_star_media/large.png?thumbnail=1'
            self.assertEqual(self.client.get(url).status_code, 401)
            self.assertFalse(Path(directory, '.thumbnails').exists())
            self.login()
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, 'image/jpeg')
            with Image.open(BytesIO(response.data)) as thumbnail:
                self.assertEqual(thumbnail.width, 640)
                self.assertLessEqual(thumbnail.height, 640)
            self.assertLess(len(response.data), len(original) * .15)
            self.assertIn('private', response.headers['Cache-Control'])
            self.assertIn('Cookie', response.headers['Vary'])
            etag = response.headers['ETag']
            response.close()
            cached_files = list(Path(directory, '.thumbnails').glob('*.jpg'))
            self.assertEqual(len(cached_files), 1)
            cached_mtime = cached_files[0].stat().st_mtime_ns
            with patch('core.annual_moment_thumbnails.Image.open', side_effect=AssertionError('cache must avoid decoding')):
                response = self.client.get(url, headers={'If-None-Match': etag})
                self.assertEqual(response.status_code, 304)
                response.close()
            self.assertEqual(cached_files[0].stat().st_mtime_ns, cached_mtime)
            self.assertEqual(source.read_bytes(), original)
            response = self.client.get('/innovation/innovation_star_media/large.png')
            self.assertEqual(response.data, original)
            response.close()
            Image.new('RGB', (900, 600), 'blue').save(source)
            response = self.client.get(url, headers={'If-None-Match': etag})
            self.assertEqual(response.status_code, 200)
            self.assertNotEqual(response.headers['ETag'], etag)
            response.close()

    def test_thumbnail_orientation_transparency_and_no_upscaling(self):
        self.login()
        with TemporaryDirectory() as directory, patch.object(innovation_module, 'INNOVATION_STAR_MEDIA_FOLDER', directory):
            image = Image.new('RGB', (1200, 800), 'red')
            exif = Image.Exif()
            exif[274] = 6
            image.save(Path(directory, 'rotated.jpg'), exif=exif)
            response = self.client.get('/innovation/innovation_star_media/rotated.jpg?thumbnail=1')
            with Image.open(BytesIO(response.data)) as preview:
                self.assertGreater(preview.height, preview.width)
                self.assertLessEqual(max(preview.size), 640)
            response.close()
            Image.new('RGBA', (80, 60), (0, 0, 0, 0)).save(Path(directory, 'transparent.png'))
            response = self.client.get('/innovation/innovation_star_media/transparent.png?thumbnail=1')
            with Image.open(BytesIO(response.data)) as preview:
                self.assertEqual(preview.size, (80, 60))
                self.assertEqual(preview.mode, 'RGB')
                self.assertTrue(all(value > 245 for value in preview.getpixel((0, 0))))
            response.close()

    def test_thumbnail_failures_never_redirect_to_large_original(self):
        self.login()
        with TemporaryDirectory() as directory, patch.object(innovation_module, 'INNOVATION_STAR_MEDIA_FOLDER', directory):
            Path(directory, 'broken.jpg').write_bytes(b'not an image')
            Path(directory, 'video.mp4').write_bytes(b'video')
            response = self.client.get('/innovation/innovation_star_media/broken.jpg?thumbnail=1')
            self.assertEqual(response.status_code, 503)
            self.assertNotIn('Location', response.headers)
            for name in ('missing.png', '../broken.jpg', '..%5Cbroken.jpg', 'video.mp4'):
                with self.subTest(name=name):
                    self.assertEqual(self.client.get('/innovation/innovation_star_media/' + name + '?thumbnail=1').status_code, 404)

    def test_media_requires_login_and_supports_partial_video_requests(self):
        app = Flask(__name__)
        app.secret_key = 'test-only'
        app.register_blueprint(innovation_bp)
        client = app.test_client()
        path = '/innovation/innovation_star_media/sample.mp4'
        self.assertEqual(client.get(path).status_code, 401)
        with client.session_transaction() as session:
            session['feishu_user_id'] = 'test-user'
        with TemporaryDirectory() as directory, patch.object(innovation_module, 'INNOVATION_STAR_MEDIA_FOLDER', directory):
            payload = bytes(range(256)) * 10
            Path(directory, 'sample.mp4').write_bytes(payload)
            response = client.get(path, headers={'Range': 'bytes=100-299'})
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, payload[100:300])
            self.assertEqual(response.headers['Content-Range'], 'bytes 100-299/2560')
            self.assertEqual(response.mimetype, 'video/mp4')
            response.close()
            self.assertEqual(client.get('/innovation/innovation_star_media/missing.mp4').status_code, 404)
            self.assertEqual(client.get('/innovation/innovation_star_media/../sample.mp4').status_code, 404)
