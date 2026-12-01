from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

from core import annual_moment_catalog as catalog


class AnnualMomentCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.photos = self.root / 'photos'
        self.photos.mkdir()
        self.cache = self.root / 'index'
        (self.photos / 'first.jpg').write_bytes(b'first')

    def test_index_survives_restart_without_rescanning_sources(self):
        first = catalog.get_catalog(self.photos, {'.jpg'}, self.cache)
        with catalog._LOCK:
            catalog._ENTRIES.clear()
        with patch.object(catalog, '_scan', side_effect=AssertionError('disk index must be reused')):
            restored = catalog.get_catalog(self.photos, {'.jpg'}, self.cache)
        self.assertEqual(first, restored)

    def test_expired_index_returns_immediately_and_refreshes_in_background(self):
        first = catalog.get_catalog(self.photos, {'.jpg'}, self.cache)
        (self.photos / 'new.jpg').write_bytes(b'new')
        entered, release = Event(), Event()
        threads = []
        scan = catalog._scan

        def blocked_scan(*args):
            entered.set()
            if not release.wait(3):
                raise RuntimeError('test refresh timed out')
            return scan(*args)

        def worker(*args, **kwargs):
            thread = Thread(*args, **kwargs)
            threads.append(thread)
            return thread

        try:
            with patch.object(catalog, 'REFRESH_SECONDS', 0), patch.object(catalog, '_scan', side_effect=blocked_scan), patch.object(catalog, 'Thread', side_effect=worker):
                self.assertIs(first, catalog.get_catalog(self.photos, {'.jpg'}, self.cache))
                self.assertTrue(entered.wait(1))
                self.assertIs(first, catalog.get_catalog(self.photos, {'.jpg'}, self.cache))
                self.assertEqual(1, len(threads))
                release.set()
                threads[0].join(3)
                self.assertFalse(threads[0].is_alive())
        finally:
            release.set()
            for thread in threads:
                thread.join(3)
        refreshed = catalog.get_catalog(self.photos, {'.jpg'}, self.cache)
        self.assertEqual(['first.jpg', 'new.jpg'], [item['name'] for item in refreshed['files']])

    def test_empty_missing_and_nested_directories_and_changed_originals(self):
        nested = self.photos / '分组'
        nested.mkdir()
        source = nested / '照片.jpg'
        source.write_bytes(b'old')
        (nested / 'secret.txt').write_text('secret')
        first = catalog.get_catalog(self.photos, {'.jpg'}, self.cache)
        self.assertEqual(2, len(first['files']))
        source.write_bytes(b'new-original')
        changed = catalog.refresh_catalog(self.photos, {'.jpg'}, self.cache)
        self.assertNotEqual(first['files'][1]['version'], changed['files'][1]['version'])
        self.assertEqual('分组/照片.jpg', changed['files'][1]['relpath'])
        missing = catalog.get_catalog(self.root / 'missing', {'.jpg'}, self.cache)
        self.assertFalse(missing['exists'])
        self.assertEqual([], missing['files'])


if __name__ == '__main__':
    unittest.main()
