import unittest
from datetime import datetime, timedelta
from functools import partial
from io import BytesIO
from flask import Flask, request, jsonify, send_file
from openpyxl import load_workbook
from Department.内容生产工厂 import tk_customer_service_routes as routes


class McfExportTests(unittest.TestCase):
    def setUp(self):
        self.items = [{'SKU': "SKU-A", 'dian': 'SHOP', 'FaYangDingDanHao': '001234567890123456789', 'wanghongdizhi': 'John, 12 Main St, Austin TX 00123, US'}]
        self.base = {'*订单号': self.items[0]['FaYangDingDanHao'], '*收件人': 'John',
                     '电话': '+11234567890', '*邮编': '00123', '*国家二字码': 'US',
                     '州/省': 'TX', '区/县': '', '*城市': 'Austin', '*地址1': '12 Main St', '地址2': ''}

    def database(self, sql):
        if 'KuCun3' in sql:
            return [('SKU-A', 'SHOP', '2159386248354310'), ('SKU-A', 'OTHER', 'OTHER-ID')]
        return [('SHOP', 'shop@example.com')]

    def builder(self, items):
        return [dict(self.base) for _ in items], []

    def test_resolves_shop_inventory_and_email(self):
        rows, errors = routes._tk_customer_service_build_mcf_rows(
            self.items, build_export_rows=self.builder, sf_db=self.database)
        self.assertEqual(list(rows[0]), routes.MCF_HEADERS)
        self.assertEqual(rows[0]['* Goods ID'], '2159386248354310')
        self.assertEqual(rows[0]['* E-mail'], 'shop@example.com')
        self.assertEqual(errors, [])

    def test_preferred_emails_take_priority_only_for_designated_shops(self):
        preferred = {
            96: 'info@toochunag.com',
            106: 'info@yawamica.com',
            101: 'info@calphdiar.com',
            109: 'info@eydevro.com',
        }
        items = [dict(self.items[0], dian=str(shop)) for shop in [*preferred, 95, 97]]

        def database(sql):
            if 'KuCun3' in sql:
                return [('SKU-A', shop, '123') for shop in [*preferred, 95, 97]]
            return [
                *preferred.items(), *((shop, 'shared@example.com') for shop in preferred),
                (95, 'only@example.com'), (97, 'first@example.com'), (97, 'second@example.com'),
            ]

        rows, errors = routes._tk_customer_service_build_mcf_rows(
            items, build_export_rows=self.builder, sf_db=database)
        self.assertEqual([row['* E-mail'] for row in rows], [*preferred.values(), 'only@example.com', ''])
        self.assertEqual([error['店铺'] for error in errors], ['97'])
        self.assertIn('绑定邮箱', errors[0]['错误原因'])

    def test_preferred_email_keeps_unrelated_goods_error_when_mappings_are_missing(self):
        rows, errors = routes._tk_customer_service_build_mcf_rows(
            [dict(self.items[0], dian=96)], build_export_rows=self.builder, sf_db=lambda sql: [])
        self.assertEqual(rows[0]['* E-mail'], 'info@toochunag.com')
        self.assertIn('Goods ID', errors[0]['错误原因'])
        self.assertNotIn('邮箱', errors[0]['错误原因'])

    def test_missing_mapping_keeps_order_and_reports_errors(self):
        rows, errors = routes._tk_customer_service_build_mcf_rows(
            self.items, build_export_rows=self.builder, sf_db=lambda sql: [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['* Goods ID'], '')
        self.assertIn('绑定邮箱', errors[0]['错误原因'])

    def test_phone_has_us_prefix_without_duplicate_country_code(self):
        for phone in ('2345678901', '+12345678901', '(+1)2345678901', '1 (234) 567-8901'):
            with self.subTest(phone=phone):
                self.base['电话'] = phone
                rows, _ = routes._tk_customer_service_build_mcf_rows(
                    self.items, build_export_rows=self.builder, sf_db=self.database)
                self.assertEqual(rows[0]['* Contact Phone'], '(+1)2345678901')
        self.base['电话'] = ''
        rows, _ = routes._tk_customer_service_build_mcf_rows(
            self.items, build_export_rows=self.builder, sf_db=self.database)
        self.assertEqual(rows[0]['* Contact Phone'], '')

    def test_endpoint_exports_text_ids_and_forwards_filters(self):
        app = Flask(__name__)
        calls = []
        def query(*args):
            calls.append(args)
            return self.items
        with app.test_request_context('/?format=mcf&start_date=2026-11-01&end_date=2026-11-27'):
            response = routes.api_tk_customer_service_export(
                _tk_customer_service_build_export_rows=self.builder,
                _tk_customer_service_query_rows=query,
                _tk_parse_importers_from_request=lambda: ['Alice'],
                _tk_parse_order_nos_from_request=lambda: ['ORDER'],
                _tk_parse_shop_names_from_request=lambda: ['SHOP'],
                datetime=datetime, jsonify=jsonify, request=request,
                send_file=send_file, timedelta=timedelta, sf_db=self.database)
            response.direct_passthrough = False
            workbook = load_workbook(BytesIO(response.get_data()))
        sheet = workbook['全部数据']
        self.assertEqual([c.value for c in sheet[1]], routes.MCF_HEADERS)
        self.assertEqual([c.value or '' for c in sheet[2]], routes.MCF_EXAMPLE_ROW)
        self.assertEqual(sheet['A3'].value, routes.MCF_INSTRUCTIONS)
        self.assertEqual(sheet.freeze_panes, 'A4')
        self.assertEqual(sheet.max_row, 4)
        self.assertEqual(sheet['A4'].value, '001234567890123456789')
        self.assertEqual(sheet['N4'].data_type, 's')
        self.assertEqual(sheet['N4'].value, '2159386248354310')
        self.assertEqual(sheet['L4'].value, self.items[0]['wanghongdizhi'])
        self.assertEqual(sheet['M4'].value, 'SKU-A')
        self.assertEqual(sheet['L1'].value, '短地址')
        self.assertEqual(sheet['K1'].value, 'Address line 2')
        self.assertEqual(sheet['E4'].value, '00123')
        self.assertEqual(sheet['O4'].value, 1)
        self.assertEqual(sheet['O4'].data_type, 'n')
        self.assertEqual(calls[0], (None, None, ['SHOP'], ['Alice'], ['ORDER']))

    def test_order_export_ignores_invalid_date_in_both_formats(self):
        app = Flask(__name__)
        for fmt in ('', 'mcf'):
            calls = []
            with app.test_request_context('/?format=' + fmt + '&start_date=invalid&order_nos=ABC'):
                response = routes.api_tk_customer_service_export(
                    _tk_customer_service_build_export_rows=self.builder,
                    _tk_customer_service_query_rows=lambda *args: calls.append(args) or self.items,
                    _tk_parse_importers_from_request=lambda: [],
                    _tk_parse_order_nos_from_request=lambda: routes._tk_parse_order_nos_from_request(request=request),
                    _tk_parse_shop_names_from_request=lambda: [],
                    datetime=datetime, jsonify=jsonify, request=request,
                    send_file=send_file, timedelta=timedelta, sf_db=self.database)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(calls, [(None, None, [], [], ['ABC'])])
                self.assertNotIn('invalid', response.headers['Content-Disposition'])
                response.close()


if __name__ == '__main__':
    unittest.main()
