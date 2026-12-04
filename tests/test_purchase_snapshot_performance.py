import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import daily_replenishment_operation as operation


class PurchaseSnapshotPerformanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'snapshot.json'
        self.payload = {
            'sheets': {
                operation.base.SHEET_NAME: {
                    'columns': ['运营', '店铺', 'SKU', '订货量'],
                    'rows': [['其他运营', '2', 'HIDDEN', 200], ['当前运营', '1', 'SKU-A', 150]],
                    'comments': {'1': {'3': '原有备注'}},
                },
                '每日库存': {'columns': ['SKU', '库存'], 'rows': [['SKU-A', 500]]},
            },
            'generation': {'shared_revision': 'current'},
            'calculation_context': {'history': {'SKU-A': [1, 2, 3]}},
        }
        operation.save_json_snapshot(self.path, self.payload)
        self.access = {'read_stores': {'1'}}
        self.item = {'index': 0, 'quantity': 150, 'sku': 'SKU-A', 'store': '1', 'operator': '当前运营'}

    def test_unchanged_quantity_does_not_read_or_write_full_snapshot(self):
        modified = self.path.stat().st_mtime_ns
        with patch.object(operation, 'load_snapshot', side_effect=AssertionError('cached snapshot reread')), \
             patch.object(operation, 'save_json_snapshot') as save:
            self.assertEqual(operation._save_snapshot_quantity_changes(self.path, self.access, [self.item]), (self.path, 1))
        save.assert_not_called()
        self.assertEqual(self.path.stat().st_mtime_ns, modified)

    def test_changed_quantity_preserves_old_readers_other_rows_and_workbooks(self):
        previous = operation.load_snapshot_cached(self.path, copy_payload=False)
        with patch.object(operation.copy, 'deepcopy', side_effect=AssertionError('whole snapshot copied')):
            operation._save_snapshot_quantity_changes(self.path, self.access, [dict(self.item, quantity=321)])
        current = operation.load_snapshot_cached(self.path, copy_payload=False)
        self.assertEqual(previous, self.payload)
        self.assertEqual(current['sheets'][operation.base.SHEET_NAME]['rows'][1][3], 321)
        self.assertEqual(current['sheets'][operation.base.SHEET_NAME]['rows'][0][3], 200)
        self.assertEqual(current['sheets']['每日库存'], self.payload['sheets']['每日库存'])
        self.assertEqual(current['calculation_context'], self.payload['calculation_context'])
        self.assertEqual(current, operation.load_snapshot(self.path))

    def test_unchanged_quantity_still_validates_identity_and_scope(self):
        for changes in ([dict(self.item, sku='HIDDEN')], [dict(self.item, index=1)], [dict(self.item, store='2')]):
            with self.subTest(changes=changes), self.assertRaises(operation.base.DailyReplenishmentError):
                operation._save_snapshot_quantity_changes(self.path, self.access, changes)
        self.assertEqual(operation.load_snapshot(self.path), self.payload)

    def test_personal_copy_reuses_cache_and_edits_are_isolated(self):
        own = self.path.with_name('personal.json')
        operation._copy_snapshot(self.path, own)
        with patch.object(operation, 'load_snapshot', side_effect=AssertionError('copied snapshot reread')):
            operation._save_snapshot_quantity_changes(own, self.access, [dict(self.item, quantity=321)])
        self.assertEqual(operation.load_snapshot_cached(self.path), self.payload)
        self.assertEqual(operation.load_snapshot(own)['sheets'][operation.base.SHEET_NAME]['rows'][1][3], 321)

    def test_failed_write_keeps_disk_and_cache_unchanged(self):
        before = self.path.read_bytes()
        with patch.object(operation.os, 'replace', side_effect=OSError('write failed')):
            with self.assertRaises(OSError):
                operation._save_snapshot_quantity_changes(self.path, self.access, [dict(self.item, quantity=321)])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(operation.load_snapshot_cached(self.path), self.payload)


if __name__ == '__main__':
    unittest.main()
