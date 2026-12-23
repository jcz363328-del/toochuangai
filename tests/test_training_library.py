from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import session
import app as module
from core import training_library as library, training_streams as streams


class TrainingLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        relocate = lambda path: str(self.root / path.replace('D:/tuchuangai/', ''))
        for target in [library, streams]:
            patcher = patch.object(target, 'relocate_storage_path', side_effect=relocate)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.training = self.root / '培训视频'
        self.training.mkdir()

    def test_new_folders_appear_on_refresh_and_support_chapters_and_range(self):
        self.assertEqual([], library.discover_modules())
        lesson = self.training / '新课程' / '第一章' / '课程.mp4'
        lesson.parent.mkdir(parents=True)
        lesson.write_bytes(b'0123456789')
        course = library.discover_modules()[0]['course']
        with module.app.test_request_context('/'):
            session['feishu_user_id'] = 'test-training'
            self.assertIn('新课程', module.training_videos())
            self.assertIn('第一章', module.training_module(course))
            self.assertIn('videoQuality', module.training_module(course))
        with module.app.test_request_context('/', headers={'Range': 'bytes=2-5'}):
            session['feishu_user_id'] = 'test-training'
            response = module.training_module_file(course, '第一章/课程.mp4')
            self.assertEqual(206, response.status_code)
            response.direct_passthrough = False
            self.assertEqual(b'2345', response.get_data())
            response.close()
        self.assertEqual('queued', streams.status(course, '第一章/课程.mp4', enqueue=True)[0]['status'])

    def test_migration_preserves_derivative_identity_and_legacy_links(self):
        old = self.root / library.LEGACY_FOLDERS['enterprise-ai']
        old.mkdir()
        video = old / 'video.mp4'
        video.write_bytes(b'video')
        key = streams.identity(video)
        _, output = streams.status('enterprise-ai', 'video.mp4', enqueue=True)
        output.write_bytes(b'encoded')
        moved = self.training / old.name
        old.rename(moved)
        self.assertEqual(key, streams.identity(moved / 'video.mp4'))
        self.assertEqual('ready', streams.status('enterprise-ai', 'video.mp4')[0]['status'])
        self.assertEqual('enterprise-ai', library.discover_modules()[0]['course'])

    def test_untrusted_paths_and_symlinks_are_rejected(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'secret.mp4').write_bytes(b'secret')
        for course in ['../outside', 'module:../outside', 'module:/outside', 'module:C:outside']:
            with self.assertRaises(FileNotFoundError):
                streams.resolve_source(course, 'secret.mp4')
        (self.training / '外部').symlink_to(outside, target_is_directory=True)
        self.assertEqual([], library.discover_modules())
        with self.assertRaises(FileNotFoundError):
            streams.resolve_source('module:外部', 'secret.mp4')

    def test_alias_named_new_folder_and_empty_module(self):
        (self.training / 'strategy').mkdir()
        course = library.discover_modules()[0]['course']
        self.assertEqual('module:strategy', course)
        with module.app.test_request_context('/'):
            session['feishu_user_id'] = 'test-training'
            self.assertIn('课程视频正在准备中', module.training_module(course))
        with module.app.test_request_context('/'):
            self.assertEqual(302, module.training_module(course).status_code)

    def test_lesson_numbers_sort_within_each_chapter_and_keep_original_urls(self):
        for chapter, numbers in [('A', [10, 2]), ('B', [1])]:
            folder = self.training / 'Training' / chapter
            folder.mkdir(parents=True)
            for number in numbers:
                (folder / f'lesson-{number}.MP4').write_bytes(b'video')
        with module.app.test_request_context('/'):
            session['feishu_user_id'] = 'test-training'
            html = module.training_module('module:Training')
        base = '/training_videos/modules/module:Training/files/'
        self.assertIn(f'src="{base}A/lesson-2.MP4"', html)
        paths = ['A/lesson-2.MP4', 'A/lesson-10.MP4', 'B/lesson-1.MP4']
        positions = [html.index(f'data-src="{base}{path}"') for path in paths]
        self.assertEqual(positions, sorted(positions))

    def test_chuanshi_includes_other_chapters_and_preserves_old_video_urls(self):
        root = self.training / library.LEGACY_FOLDERS['chuanshi']
        for chapter in ['视频', '图片', '产品培训']:
            (root / chapter).mkdir(parents=True)
        (root / '视频/old.mp4').write_bytes(b'video')
        (root / '产品培训/new.mp4').write_bytes(b'video')
        with patch.object(module, '_CHUANSHI_TRAINING_VIDEO_DIR', str(root / '视频')), patch.object(module, '_CHUANSHI_TRAINING_IMAGE_DIR', str(root / '图片')):
            with module.app.test_request_context('/'):
                session['feishu_user_id'] = 'test-training'
                html = module.chuanshi_training()
        self.assertIn('/training_videos/chuanshi/videos/old.mp4', html)
        self.assertIn('new.mp4', html)
        self.assertIn('产品培训', html)
