"""Verify media delivery with disposable files, without touching uploaded media."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import Flask
from innovation.innovation_blueprint import innovation_bp
from innovation import web_app as innovation_module


class InnovationStarMediaTests(unittest.TestCase):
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
