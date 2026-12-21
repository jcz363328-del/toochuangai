"""Exercise Amazon marketplace classification on fixtures, without a live SQL server."""
import sqlite3
import unittest
from datetime import date

import smart_replenishment as smart
from shared_modules.replenishment_sites import PAID_SALES, SALES_SOURCES, SITE_STOCK
from tests.test_smart_replenishment import empty_context, make_row


class AmazonSiteTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.create_function("RIGHT", 2, lambda s, n: s[-n:] if s else None)
        self.db.executescript("""
            CREATE TABLE v_KuCun2(SKU,Dian,ASIN,MSKU,Cang,KeShou,DaiTiaoCang,TiaoCangZhong,ZaiTu,RuCangZhong);
            CREATE TABLE v_KuCun1(SKU,ShuLiang);
            CREATE TABLE MSKU(SKU,ASIN,MSKU,Guo);
            CREATE TABLE v_XiaoShouLiang(SKU,Dian,Guo,RiQi,HeSuanXiaoLiang,LaiYuan);
            CREATE TABLE LiRun(SKU,Dian,Guo,RiQi,XiaoShouLiang);
            CREATE TABLE XiaoLiangLaiYuan(Dian,Guo,LaiYuan);
            INSERT INTO v_KuCun2 VALUES
             ('X',26,'A','UK-X','英国',90,0,0,0,0),
             ('X',26,'A','offer1','英国',20,0,0,10,0),
             ('X',26,'A','X-DE','欧洲仓',10,0,0,0,0),
             ('X',26,'A','X-FR','英国',30,0,0,0,0),
             ('X',26,'A','X-FR','美国仓',70,0,0,0,0),
             ('Y',26,'A','offer1','英国',40,0,0,0,0),
             ('Z',26,'A','shared','英国',50,0,0,0,0);
            INSERT INTO MSKU VALUES
             ('X','A','offer1','德国'), ('X','A','offer1','德国'),
             ('X','A','UK-X','英国'), ('X','A','X-FR','法国'),
             ('Y','B','offer1','法国'), ('Z','A','shared','德国'), ('Z','A','shared','英国');
            INSERT INTO XiaoLiangLaiYuan VALUES (26,'英国','下单'), (26,'德国','付款');
            INSERT INTO v_XiaoShouLiang VALUES
             ('X',26,'法国','2026-12-16',0,NULL), ('X',26,'德国','2026-12-16',20,'付款'),
             ('X',26,'英国','2026-12-16',10,'下单'), ('Y',26,'德国','2026-12-16',0,'付款');
            INSERT INTO LiRun VALUES
             ('X',26,'法国','2026-12-16',6), ('X',26,'德国','2026-12-16',20),
             ('Y',26,'德国','2026-12-16',45), ('X',26,'加拿大','2026-12-16',88);
        """)

    def query(self, sql):
        # Translate just the SQL Server spelling of Unicode, RIGHT and ISNULL.
        sql = sql.replace("N'", "'").replace("RIGHT(", '"RIGHT"(').replace("ISNULL(", "IFNULL(")
        return self.db.execute(sql).fetchall()

    def test_european_stock_is_not_duplicated_or_moved_between_skus(self):
        rows = self.query(f"SELECT SKU,Country,SUM(KeShou) FROM {SITE_STOCK} s GROUP BY SKU,Country")
        self.assertCountEqual(rows, [("X", "英国", 90), ("X", "德国", 30), ("X", "法国", 30),
                                     ("X", "美国", 70), ("Y", "英国", 40), ("Z", "英国", 50)])

    def test_paid_fallback_only_for_unconfigured_store_and_market(self):
        rows = self.query(f"SELECT SKU,Guo,SUM(HeSuanXiaoLiang) FROM {PAID_SALES} s GROUP BY SKU,Guo")
        self.assertCountEqual(rows, [("X", "德国", 20), ("X", "法国", 6), ("X", "英国", 10), ("Y", "德国", 0)])
        self.assertEqual(("GuangGao", "ShuLiang"), SALES_SOURCES["下单"])

    def test_country_demand_uses_its_own_inventory_and_transit(self):
        settings = dict(sales_source="付款", recent_days=2, sales_start=date(2026, 12, 15),
                        sales_end=date(2026, 12, 16), as_of_date=date(2026, 12, 18))
        def execute(sql):
            return self.query(sql) if "daily_replenishment:smart_sites" in sql else []

        context = smart.build_context(settings, [{"values": ["运营", 26, "A", "X"]}],
                                      query_executor=execute, restrict_skus=True, strict_queries=True)
        self.assertEqual(["X"], list(context["sites"]))
        by_site = {s["country"]: (s["fba_sales"], s["fba_days"]) for s in context["sites"]["X"]}
        self.assertEqual((10, 4), by_site["德国"])
        self.assertEqual((3, 10), by_site["法国"])
        self.assertEqual((5, 18), by_site["英国"])

    def test_personal_reference_reslices_both_country_sales_and_sku_totals(self):
        import daily_replenishment_operation as op
        self.db.execute("INSERT INTO v_XiaoShouLiang VALUES ('X',26,'德国','2026-12-15',100,'付款')")
        settings = dict(sales_source="付款", recent_days=2, sales_start=date(2026, 12, 15),
                        sales_end=date(2026, 12, 16), as_of_date=date(2026, 12, 18))
        row = make_row(sku="X", store="26", total=360, fba=72, pending=36)
        def execute(sql):
            return self.query(sql) if "smart_sites" in sql or "smart_sales_history" in sql else []
        context = smart.build_context(settings, [row], query_executor=execute, strict_queries=True)
        self.assertEqual([(date(2026, 12, 15), 100), (date(2026, 12, 16), 36)], context["history"]["X"])
        main = dict(columns=[""] * 21, rows=[row["values"]])
        op._apply_sales_reference(main, context, settings, dict(settings), {"sales_reference_days": 1}, {})
        self.assertEqual([(date(2026, 12, 16), 36)], context["history"]["X"])
        self.assertEqual(1, context["window_days"])
        self.assertEqual([36, 36, None, 2, 10, 11], row["values"][7:13])
        by_site = {s["country"]: (s["fba_sales"], s["fba_days"]) for s in context["sites"]["X"]}
        self.assertEqual((20, 2), by_site["德国"])
        self.assertEqual((6, 5), by_site["法国"])
        self.assertEqual((10, 9), by_site["英国"])
        self.assertEqual((0, 999), by_site["美国"])

    def test_combined_purchase_uses_shared_supply_and_minimum_only_once(self):
        # DE needs 105, FR needs 70. Shared supply covers 25 of the 175.
        sites = [dict(country=c, fba_sales=daily, fba_days=days, local_inv=20)
                 for c, daily, days in [("英国", 5, 80), ("德国", 3, 45), ("法国", 2, 45)]]
        context = empty_context(sites={"X": sites})
        row = make_row(sku="X", store="26", available=65, daily=10, total=645, pending=5)
        result = smart.attach_suggestions({}, [row], context=context)
        self.assertEqual(["X"], list(result))
        self.assertEqual(150, result["X"]["qty"])
        self.assertEqual([150, 80], row["values"][13:15])
        self.assertIn("抵扣本地20件、待到货5件，净缺口150件", result["X"]["order_reason"])
        self.assertIn("德国 105", result["X"]["order_reason"])
        self.assertIn("法国 70", result["X"]["order_reason"])
        context["clearance"].add("X")
        self.assertEqual(0, smart.suggest([row], context)["X"]["qty"])

    def test_combined_minimum_and_sufficient_total_still_preserve_site_warning(self):
        sites = [dict(country=c, fba_sales=4, fba_days=70, local_inv=0) for c in ["德国", "法国"]]
        context = empty_context(sites={"X": sites})
        row = make_row(sku="X", total=560, pending=0, daily=8, available=70)
        self.assertEqual(100, smart.suggest([row], context)["X"]["qty"])
        sites.append(dict(country="英国", fba_sales=2, fba_days=220, local_inv=0))
        row = make_row(sku="X", total=1000, pending=0, daily=10, available=100)
        result = smart.suggest([row], context)["X"]
        self.assertEqual(0, result["qty"])
        self.assertIn("净缺口80件", result["no_order_reason"])
        self.assertIn("核对分站发货", result["no_order_reason"])
