import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import session

import app as module
from core import training_streams as streams


class TrainingPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.relocation = patch.object(streams, 'relocate_storage_path', side_effect=lambda path: str(self.root / path.replace('D:/tuchuangai/', '')))
        self.relocation.start()
        self.addCleanup(self.relocation.stop)
        self.folder = self.root / streams.FOLDERS['enterprise-ai']
        self.folder.mkdir(parents=True)
        self.source = self.folder / 'lesson.mp4'
        self.source.write_bytes(b'original-video')

    def test_queue_is_idempotent_and_source_changes_invalidate_derivative(self):
        state, output = streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)
        self.assertEqual('queued', state['status'])
        self.assertEqual('queued', streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)[0]['status'])
        self.assertEqual(1, len(list(output.parent.glob('*.json'))))
        output.write_bytes(b'ready-video')
        self.assertEqual('ready', streams.status('enterprise-ai', 'lesson.mp4')[0]['status'])
        self.source.write_bytes(b'new-original-video')
        state, new_output = streams.status('enterprise-ai', 'lesson.mp4')
        self.assertEqual('not_requested', state['status'])
        self.assertNotEqual(output, new_output)
        self.assertTrue(output.is_file())

    def test_source_validation_rejects_other_folders_and_non_video_files(self):
        (self.root / 'outside.mp4').write_bytes(b'outside')
        (self.folder / 'secret.txt').write_text('secret')
        for course, relative in [('other', 'lesson.mp4'), ('enterprise-ai', '../outside.mp4'), ('enterprise-ai', 'secret.txt')]:
            with self.subTest(course=course, relative=relative), self.assertRaises(FileNotFoundError):
                streams.resolve_source(course, relative)
        try:
            (self.folder / 'escape.mp4').symlink_to(self.root / 'outside.mp4')
        except OSError:
            return
        with self.assertRaises(FileNotFoundError):
            streams.resolve_source('enterprise-ai', 'escape.mp4')

    def test_status_requires_login_and_get_does_not_enqueue(self):
        with module.app.test_request_context('/'):
            self.assertEqual(401, module.training_playback_status('enterprise-ai', 'lesson.mp4')[1])
        with module.app.test_request_context('/'):
            session['feishu_user_id'] = 'test-training'
            response = module.training_playback_status('enterprise-ai', 'lesson.mp4')
            self.assertEqual('not_requested', response.get_json()['status'])
            self.assertEqual('no-store', response.headers['Cache-Control'])
            self.assertFalse(streams.cache_root().exists())

    def test_designated_public_video_works_without_feishu_session(self):
        with patch.object(module, '_PUBLIC_ENTERPRISE_AI_VIDEO', 'lesson.mp4'):
            with module.app.test_request_context('/'):
                response = module.training_playback_status('enterprise-ai', 'lesson.mp4')
                self.assertEqual('not_requested', response.get_json()['status'])
            with module.app.test_request_context('/'):
                response = module.enterprise_ai_training_video_file('lesson.mp4')
                self.assertEqual(200, response.status_code)
                response.close()
            with patch.object(module, '_ENTERPRISE_AI_TRAINING_VIDEO_DIR', str(self.folder)):
                client = module.app.test_client()
                page = client.get('/public/training/dec23', base_url='http://example.com')
                self.assertEqual(200, page.status_code)
                self.assertIn(b'/training_videos/playback/enterprise-ai/status/lesson.mp4', page.data)

    def test_derived_video_supports_range_and_keeps_original(self):
        _, output = streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)
        output.write_bytes(b'0123456789')
        with module.app.test_request_context('/', headers={'Range': 'bytes=2-5'}):
            session['feishu_user_id'] = 'test-training'
            response = module.training_playback_file('enterprise-ai', 'lesson.mp4')
            self.assertEqual(206, response.status_code)
            self.assertEqual('bytes 2-5/10', response.headers['Content-Range'])
            self.assertEqual('video/mp4', response.mimetype)
            response.direct_passthrough = False
            self.assertEqual(b'2345', response.get_data())
            response.close()
        self.assertEqual(b'original-video', self.source.read_bytes())

    def test_failed_conversion_leaves_no_playable_partial_and_can_retry(self):
        _, output = streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)
        with patch.object(streams.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'ffmpeg')):
            streams.encode_job(output.with_suffix('.json'))
        self.assertFalse(output.exists())
        self.assertEqual('failed', streams.status('enterprise-ai', 'lesson.mp4')[0]['status'])
        self.assertEqual('queued', streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)[0]['status'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
    def test_encoder_outputs_h264_faststart_without_modifying_original(self):
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:r=25', '-t', '0.5', '-c:v', 'libx264', '-threads', '1', str(self.source)], check=True)
        original = self.source.read_bytes()
        _, output = streams.status('enterprise-ai', 'lesson.mp4', enqueue=True)
        streams.encode_job(output.with_suffix('.json'))
        self.assertEqual('ready', streams.status('enterprise-ai', 'lesson.mp4')[0]['status'])
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output)]))
        video = probe['streams'][0]
        self.assertEqual('h264', video['codec_name'])
        self.assertLessEqual(video['width'], 1920)
        self.assertLessEqual(video['height'], 1080)
        encoded = output.read_bytes()
        self.assertLess(encoded.index(b'moov'), encoded.index(b'mdat'))
        self.assertEqual(original, self.source.read_bytes())

    def test_all_course_pages_use_shared_player_and_preserve_training_photos(self):
        (self.folder / 'chapter').mkdir()
        (self.folder / 'chapter' / 'other.mp4').write_bytes(b'video')
        pictures = self.root / 'pictures'
        pictures.mkdir()
        (pictures / 'event.jpg').write_bytes(b'image')
        with patch.object(module, '_ENTERPRISE_AI_TRAINING_VIDEO_DIR', str(self.folder)), patch.object(module, '_STRATEGY_TRAINING_VIDEO_DIR', str(self.folder)), patch.object(module, '_ROCOCO_TRAINING_VIDEO_DIR', str(self.folder)), patch.object(module, '_CHUANSHI_TRAINING_VIDEO_DIR', str(self.folder)), patch.object(module, '_CHUANSHI_TRAINING_IMAGE_DIR', str(pictures)):
            with module.app.test_request_context('/'):
                session['feishu_user_id'] = 'test-training'
                for handler in [module.enterprise_ai_training_videos, module.strategy_training_videos, module.rococo_training_videos, module.chuanshi_training]:
                    html = handler()
                    self.assertIn('id="videoQuality"', html)
                    self.assertIn('id="playbackSpeed"', html)
                    self.assertIn('data-status-url="/training_videos/playback/', html)
                    self.assertNotIn(str(self.folder), html)
                self.assertIn('event.jpg', module.chuanshi_training())


if __name__ == '__main__':
    unittest.main()
