from contextlib import contextmanager
from io import BytesIO
from unittest import TestCase, mock
from zipfile import ZipFile

from flask import Flask, jsonify, request
from openpyxl import Workbook, load_workbook

from Department.内容生产工厂 import tk_mcf_routes, tk_customer_service_routes
from Department.内容生产工厂.tk_mcf_import import parse_sheet, ImportProblem
from Department.内容生产工厂.tk_tracking import fill_tracking

BASE = '/api/tk_customer_service/mcf'
TRACK = '0001234567890123456789'


def workbook(*rows):
    book = Workbook()
    book.active.append(['Tracking ID', 'Seller Name', 'External Order ID', 'Goods ID', 'Shipped Time'])
    for row in rows:
        book.active.append(row)
    blob = BytesIO()
    book.save(blob)
    return blob.getvalue()


class MemoryStore:
    def __init__(self):
        self.tracks = []
        self.saved = []
        self.opened = []

    @contextmanager
    def transaction(self, write=False):
        self.opened.append(write)
        yield self

    def query(self, sql):
        if 'PinPaiDianPu' in sql:
            return [(81, '店A'), (82, '店B')]
        if 'KuCun3' in sql:
            return [('0001', 81, 'SKU1'), ('0002', 82, 'SKU2')]
        if 'TK_DingDan_shouhou' in sql:
            return self.tracks
        if 'hz.BianHao' in sql:
            return [(81, 'ORD', '达人A', 'SKU1'), (82, 'ORD', '达人B', 'SKU2'),
                    (81, 'AMB', '达人A', 'SKU1'), (81, 'AMB', '达人B', 'SKU2')]
        raise AssertionError(sql)

    def save(self, files, user_id, user_name):
        self.saved.append((files, user_id, user_name))
        for i, file in enumerate(files):
            file['batch'] = i + 1
            for r in file['rows']:
                if r['status'] in tk_mcf_routes.ACTIONS:
                    self.tracks.append((r['order'], None, r['tracking'], file['shop'],
                                        r['shipped'], None, 1, r['status'] == 'replace'))


class McfImportTests(TestCase):
    def setUp(self):
        self.store = MemoryStore()
        patch = mock.patch.object(tk_mcf_routes, 'transaction', self.store.transaction)
        patch.start()
        self.addCleanup(patch.stop)
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.app.register_blueprint(tk_mcf_routes.make_blueprint(lambda permission: lambda fn: fn))
        self.client = self.app.test_client()
        with self.client.session_transaction() as user:
            user.update(feishu_user_id='user1', feishu_user_name='测试人')
        self.a = workbook([TRACK, '店A', 'ORD', '0001', '2026-12-16 09:10:11.000'])
        self.b = workbook(['BB', '店B', 'ORD', '0002'])

    def upload(self, files, shops, token=None, mode='skip', sync='1'):
        return self.client.post(BASE + ('/preview' if token is None else '/confirm'), data={
            'files': [(BytesIO(f), f'{i}.xlsx') for i, f in enumerate(files)],
            'shops': shops, 'mode': mode, 'syncTime': sync, 'token': token or ''
        }).get_json()

    def test_bad_dimensions_and_original_text(self):
        blob = BytesIO()
        with ZipFile(BytesIO(self.a)) as src, ZipFile(blob, 'w') as dst:
            for name in src.namelist():
                data = src.read(name)
                if name.endswith('sheet1.xml'):
                    data = data.replace(b'ref="A1:E2"', b'ref="A1"')
                dst.writestr(name, data)
        row = parse_sheet(blob.getvalue(), True)[0]
        self.assertEqual(row['tracking'], TRACK)
        self.assertEqual(row['shipped'], '2026-12-16 09:10:11')
        self.assertEqual(parse_sheet(self.a, False)[0]['shipped'], '')

    def test_multiple_files_same_order_separate_shops_and_signed_commit(self):
        args = ([self.a, self.b], ['81', '82'])
        data = self.upload(*args)
        self.assertEqual([f['imported'] for f in data['files']], [1, 1])
        self.assertEqual(self.store.saved, [])
        self.assertFalse(self.upload(*args, token='invalid')['success'])
        self.assertFalse(self.upload(args[0], ['82', '81'], token=data['token'])['success'])
        self.assertFalse(self.upload(*args, token=data['token'], mode='replace')['success'])
        result = self.upload(*args, token=data['token'])
        self.assertTrue(result['success'])
        self.assertEqual(len(self.store.saved), 1)
        self.assertEqual(self.store.saved[0][1:], ('user1', '测试人'))
        self.assertEqual([f['batch'] for f in result['files']], [1, 2])
        self.assertFalse(self.upload(*args, token=data['token'])['success'])
        self.assertEqual([f['skipped'] for f in self.upload(*args)['files']], [1, 1])
        items = [dict(FaYangDingDanHao='ORD', dian=i) for i in [81, 82]]
        fill_tracking(items, self.store.query)
        self.assertEqual([i['GenZongHao'] for i in items], [TRACK, 'BB'])

    def test_changed_tracking_after_preview_requires_preview_again(self):
        token = self.upload([self.a], ['81'])['token']
        self.store.tracks.append(('ORD', 'SKU1', 'NEW', 81))
        self.assertFalse(self.upload([self.a], ['81'], token)['success'])
        self.assertFalse(self.store.saved)

    def test_multiple_packages_and_cross_file_duplicates(self):
        file = workbook([TRACK, '店A', 'ORD'], ['PK2', '店A', 'ORD'], ['pk2', '店A', 'ORD'])
        result = self.upload([self.a, file], ['81', '81'])
        self.assertEqual([r['status'] for r in result['files'][1]['rows']],
                         ['duplicate', 'import', 'duplicate'])
        repeated = self.upload([self.a, self.a], ['81', '81'])
        self.assertEqual([f['skipped'] for f in repeated['files']], [0, 1])

    def test_replace_does_not_hide_existing_tracking_when_an_order_is_incomplete(self):
        self.store.tracks = [('ORD', 'SKU1', 'A', 81)]
        partial = workbook(['ABC', '店A', 'ORD'], [None, '店A', 'ORD'])
        result = self.upload([partial], ['81'], mode='replace')
        self.assertEqual(result['files'][0]['imported'], 0)
        other = workbook(['XYZ', '店A', 'ORD'])
        split = self.upload([self.a, other], ['81', '81'], mode='replace')
        self.assertEqual([f['imported'] for f in split['files']], [0, 0])
        append = self.upload([self.a, other], ['81', '81'], mode='append')
        self.assertEqual([f['imported'] for f in append['files']], [1, 1])

    def test_conflicts_skip_append_or_replace_without_touching_other_shop(self):
        self.store.tracks = [('ORD', 'SKU1', 'A', 81), ('ORD', 'SKU2', 'B', 82)]
        for mode, expected in [('skip', 'conflict'), ('append', 'append'), ('replace', 'replace')]:
            data = self.upload([self.a], ['81'], mode=mode)
            row = data['files'][0]['rows'][0]
            self.assertEqual(row['old'], 'A')
            self.assertEqual(row['status'], expected)
        self.upload([self.a], ['81'], data['token'], 'replace')
        items = [dict(FaYangDingDanHao='ORD', dian=i) for i in [81, 82]]
        fill_tracking(items, self.store.query)
        self.assertEqual([i['GenZongHao'] for i in items], [TRACK, 'B'])

    def test_invalid_shop_blank_tracking_ambiguous_owner_and_error_download(self):
        file = workbook(['X', '', 'ORD', '0002'], ['Y', '', 'MISSING'], ['Z', '', 'AMB'],
                        [None, '', 'ORD'], [1234567890123456789, '', 'ORD'], ['=1+1', '', 'ORD'])
        data = self.upload([file, self.b], ['81', '81'])
        self.assertEqual([f['errors'] for f in data['files']], [6, 1])
        self.assertFalse(self.upload([file, self.b], ['81', '81'], token=data['token'])['success'])
        response = self.client.post(BASE + '/errors', json={**data, 'mode':'skip', 'syncTime':True})
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.data))
        self.assertEqual(book.active.max_row, 8)
        self.assertIn('Goods ID', book.active['G2'].value)
        self.assertIn('卖家', book.active['G8'].value)
        book.close()

    def test_missing_shop_identical_files_corrupt_file_and_mixed_sellers(self):
        for files, shops in [([self.a], []), ([self.a], ['99']), ([self.a, self.a], ['81', '82']),
                             ([b'invalid'], ['81']), ([self.a, self.b], ['81'])]:
            self.assertFalse(self.upload(files, shops)['success'])
        with self.assertRaises(ImportProblem):
            parse_sheet(workbook(['A', '店A', 'ORD'], ['B', '店B', 'ORD']), True)

    def test_notes_are_scoped_to_shop(self):
        write = mock.Mock()
        for shop in ['', '81']:
            with self.app.test_request_context('/', method='POST', json=dict(
                    FaYangDingDanHao='ORD', SKU='SKU1', dian=shop, kefubeizhu="50% '")):
                tk_customer_service_routes.api_tk_customer_service_update_note(
                    dui_db=write, request=request, jsonify=jsonify)
        write.assert_called_once()
        self.assertIn('WHERE Dian=%s AND DanHao=%s AND SKU=%s', write.call_args.args[0])
        self.assertEqual(write.call_args.kwargs['params'][-4:], (81, 'ORD', 'SKU1', "50% '"))
