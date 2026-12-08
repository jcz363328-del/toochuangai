import unittest
from datetime import date, timedelta
from functools import partial
from unittest.mock import patch
from Department.运营部 import shipping_reference as shipping
from tests.shipping_reference_fixture import REFERENCE

recommend = partial(shipping.recommend, reference=REFERENCE)


class RollingShippingP90Tests(unittest.TestCase):
    def test_received_window_deduplication_and_nearest_rank_p90(self):
        today = date(2026, 12, 8)
        start = today - timedelta(days=59)
        rows = [(str(i), '美国', '海运-1', today - timedelta(days=i), today) for i in range(1, 11)]
        rows += [rows[-1]] * 20  # A multi-SKU shipment still contributes one sample.
        rows += [('boundary', '英国', '快线', start - timedelta(days=100), start),
                 ('old', '美国', '海运-1', start - timedelta(days=10), start - timedelta(days=1)),
                 ('future', '美国', '海运-1', today, today + timedelta(days=1)),
                 ('negative', '美国', '海运-1', today + timedelta(days=1), today),
                 ('missing', '美国', '海运-1', None, today),
                 ('no-receipt', '美国', '海运-1', start, None),
                 ('blank', '美国', '', start, today)]
        result = shipping.build_reference(rows, today=today)
        self.assertEqual(('2026-10-10', '2026-12-08', 60, 'received'),
                         tuple(result[key] for key in ('start', 'end', 'window_days', 'date_basis')))
        routes = {r['country']: r for r in result['routes']}
        self.assertEqual((10, 9), (routes['美国']['samples'], routes['美国']['p90_days']))
        self.assertEqual((1, 100), (routes['英国']['samples'], routes['英国']['p90_days']))

    def test_routes_are_not_merged_and_country_alias_is_normalized(self):
        rows = [('A', '澳洲', '海运-1', '2026-11-01', '2026-12-01'),
                ('B', '澳洲', '海运-8', '2026-11-20', '2026-12-01')]
        routes = shipping.build_reference(rows, today=date(2026, 12, 8))['routes']
        self.assertEqual(['海运-1', '海运-8'], [r['method'] for r in routes])
        self.assertTrue(all(r['country'] == '澳大利亚' for r in routes))

    def test_query_boundaries_and_empty_window(self):
        queries = []
        result = shipping.get_reference(today=date(2026, 12, 8), query_executor=lambda sql: queries.append(sql) or [])
        self.assertEqual([], result['routes'])
        self.assertIn("MIN(QianShouRiQi) >= '2026-10-10' AND MIN(QianShouRiQi) < '2026-12-09'", queries[0])
        self.assertIn('MIN(QianShouRiQi)', queries[0])
        self.assertIn('s.FaHuoRiQi <= r.Received', queries[0])

    def test_repeated_logistics_records_use_first_departure_once(self):
        rows = [('A', '美国', '海运-1', '2026-11-01', '2026-12-01'),
                ('A', '美国', '海运-1', '2026-11-20', '2026-12-01')]
        route = shipping.build_reference(rows, today=date(2026, 12, 8))['routes'][0]
        self.assertEqual((1, 30), (route['samples'], route['p90_days']))

    def test_failed_query_is_explicit_and_contains_no_old_reference(self):
        from flask import Flask
        app = Flask(__name__)
        with app.app_context(), patch.object(shipping, 'get_reference', side_effect=RuntimeError('offline')), \
                self.assertLogs(app.logger, level='ERROR'):
            response = shipping.reference_response()
        self.assertEqual(503, response.status_code)
        self.assertFalse(response.get_json()['success'])
        self.assertNotIn('reference', response.get_json())

    def test_cache_rolls_over_expires_and_never_returns_stale_on_failure(self):
        today = date(2026, 12, 8)
        with patch.object(shipping, '_cache', None), patch.object(shipping, 'monotonic', return_value=100) as clock, \
                patch('core.database.bjc.sf_db', return_value=[]) as query:
            result = shipping.get_reference(today=today)
            result['routes'].append({'unexpected': True})
            self.assertEqual([], shipping.get_reference(today=today)['routes'])
            self.assertEqual(1, query.call_count)
            next_day = shipping.get_reference(today=today + timedelta(days=1))
            self.assertEqual('2026-10-11', next_day['start'])
            self.assertEqual(2, query.call_count)
            clock.return_value = 100 + shipping.CACHE_SECONDS
            query.side_effect = RuntimeError('database unavailable')
            with self.assertRaises(RuntimeError):
                shipping.get_reference(today=today + timedelta(days=1))

    def test_shipping_recommendation_uses_current_named_sea_route(self):
        reference = {'routes': [{'country': '美国', 'method': '海运-1', 'p90_days': 20, 'samples': 10}]}
        result = shipping.recommend('美国', 500, 10, today=date(2026, 12, 8), reference=reference)
        self.assertEqual('sea', result['kind'])
        self.assertEqual(20, result['sea']['p90_days'])

class ShippingReferenceTests(unittest.TestCase):
    def test_wait_for_monday_and_sea_priority(self):
        r=recommend('美国',500,10,today=date(2026,11,27))
        self.assertEqual(('sea',3,'2026-11-30',35),(r['kind'],r['monday_wait'],r['monday'],r['sea_total_days']))
        self.assertTrue(all(x['country']=='美国' for x in r['routes']))
        self.assertEqual('2026-12-14',r['latest_monday'])

    def test_bridge_minimum_only_and_earliest_viable_route(self):
        r=recommend('美国',200,10,today=date(2026,11,27))
        self.assertEqual('bridge',r['kind'])
        self.assertEqual('联邦-快',r['method']['method'])
        self.assertEqual(160,r['bridge_qty'])
        self.assertEqual(360,200+r['bridge_qty'])

    def test_monday_and_exact_margin(self):
        r=recommend('美国',330,10,today=date(2026,11,30))
        self.assertEqual('sea',r['kind'])
        self.assertEqual(0,r['monday_wait'])
        self.assertEqual('2026-11-30',r['latest_monday'])

    def test_cannot_bridge_in_time(self):
        r=recommend('美国',100,10,today=date(2026,11,27))
        self.assertEqual('risk',r['kind'])
        self.assertEqual(0,r['bridge_qty'])

    def test_no_other_country_route_or_unsupported_sea(self):
        r=recommend('英国',300,10,today=date(2026,11,27))
        self.assertEqual('express_only',r['kind'])
        self.assertNotIn('sea',r)
        self.assertTrue(all(x['country']=='英国' and x['samples']>=5 for x in r['routes']))
        self.assertEqual([],recommend('未知国家',300,10)['routes'])

    def test_all_country_routes_are_shown_but_small_samples_are_not_used(self):
        r=recommend('美国',300,10,today=date(2026,11,27))
        self.assertGreater(len(r['all_routes']),len(r['routes']))
        self.assertTrue(all(x['country']=='美国' for x in r['all_routes']))
        self.assertTrue(any(x['samples']<5 for x in r['all_routes']))
        self.assertTrue(all(x['samples']>=5 for x in r['routes']))

    def test_no_sales(self):
        self.assertEqual('unavailable',recommend('美国',300,0)['kind'])

if __name__=='__main__':unittest.main()
