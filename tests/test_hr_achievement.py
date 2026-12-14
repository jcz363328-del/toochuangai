import unittest
from datetime import date
from functools import wraps
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from core.utils.dashboard_workspace import extract_features
from Department.人力资源与行政部 import achievement, routes


class AchievementTests(unittest.TestCase):
    def test_month_and_year_use_different_periods_and_all_rows_for_totals(self):
        targets = [
            (2026, 6, "周雪", 100), (2026, 6, "王钰媛", 200),
            (2026, 7, "周雪", 100), (2027, 5, "周雪", 200),
        ]
        sales = [
            (2026, 6, "周雪", 120, date(2026, 6, 30)),
            (2026, 6, "王钰媛", 0, date(2026, 6, 30)),
            (2026, 6, "其他", 3, date(2026, 6, 30)),
            (2026, 7, "周雪", 40, date(2026, 7, 12)),
        ]
        report = achievement.build_achievement(date(2026, 6, 1), targets, sales, date(2026, 7, 13))
        june = report["monthly"]["2026-06"]
        annual = report["annual"]
        self.assertEqual(list(report["monthly"]), ["2026-06", "2026-07"])
        self.assertEqual(report["targetMonths"], 3)
        self.assertEqual([item["name"] for item in june["rows"]], ["一部", "二部", "三部", "六部", "七部"])
        self.assertEqual([item["rate"] for item in june["rows"]], [1.2, 0, None, None, None])
        self.assertAlmostEqual(june["rate"], 123 / 300)
        self.assertEqual(june["progress"], 1)
        self.assertEqual(report["monthly"]["2026-07"]["progress"], 12 / 31)
        self.assertEqual(annual["rows"][0]["rate"], 160 / 400)
        self.assertAlmostEqual(annual["rate"], 163 / 600)
        self.assertEqual(annual["asOf"], "2026-07-12")
        self.assertEqual(annual["progress"], 42 / 365)

    def test_fiscal_boundary_leap_year_and_missing_sales(self):
        report = achievement.build_achievement(
            date(2024, 2, 1), [(2024, 2, "周雪", 200)], [], date(2024, 2, 29)
        )
        self.assertEqual(report["fiscalYear"], "2023-2024")
        self.assertIsNone(report["annual"]["rate"])
        self.assertIsNone(report["monthly"]["2024-02"]["rows"][0]["rate"])
        self.assertEqual(report["monthly"]["2024-02"]["progress"], 28 / 29)
        self.assertEqual(report["annual"]["progress"], (date(2024, 2, 29) - date(2023, 6, 1)).days / 366)

    @patch.object(achievement.pytds, "connect")
    def test_refresh_uses_source_filters_and_fiscal_bounds(self, connect):
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [(2027, 1), (2026, 5), (2026, 4)],
            [(2026, 5, "周雪", 100)],
            [(2026, 5, "周雪", 90, date(2026, 5, 31))],
        ]
        report = achievement.load_achievement(None, date(2026, 12, 14))
        self.assertEqual(report["months"], ["2026-05", "2026-04"])
        _, target, sales = cursor.execute.call_args_list
        self.assertEqual(target.args[1], ("2025-2026",))
        self.assertIn("BuMen <> N'TT'", target.args[0])
        self.assertEqual(sales.args[1], (date(2025, 6, 1), date(2026, 6, 1)))
        self.assertIn("ROUND(SUM(XiaoShouE), 0)", sales.args[0])
        self.assertIn("NOT IN (N'毕景春', N'TT')", sales.args[0])


class AchievementRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
        app.add_url_rule("/", endpoint="dashboard", view_func=lambda: "")
        app.add_url_rule("/video", endpoint="feishu_video_card_test_page", view_func=lambda: "")
        self.permission = "hr_admin_dept"

        def require_permission(key):
            def decorate(view):
                @wraps(view)
                def checked():
                    return view() if self.permission == key else ("denied", 403)
                return checked
            return decorate

        routes.register_hr_routes(app, require_permission)
        self.client = app.test_client()

    def test_card_and_routes_use_hr_permission(self):
        html = self.client.get("/hr_admin_modules").get_data(as_text=True)
        cards = extract_features(html, "/hr_admin_modules")
        card = next(item for item in cards if item["href"] == "/hr_admin/achievement")
        self.assertEqual(card["permission"], self.permission)
        page = self.client.get(card["href"]).get_data(as_text=True)
        self.assertEqual(page.count("<canvas"), 2)
        self.assertNotIn("整体达成率", page)
        self.assertEqual(page.count('class="target">目标 100%'), 2)
        self.assertEqual(page.count('class="progress"'), 2)
        for mode in ("monthly", "annual", "both"):
            self.assertIn(f'data-export="{mode}"', page)
        self.permission = ""
        self.assertEqual(self.client.get(card["href"]).status_code, 403)
        self.assertEqual(self.client.get("/api/hr/achievement").status_code, 403)

    @patch.object(routes, "load_achievement")
    def test_malformed_and_future_months_never_reach_database(self, load):
        for value in ("", "2024-13", "2024-1", "2024-01-01", "9999-12", "2024-01'"):
            response = self.client.get("/api/hr/achievement", query_string={"month": value})
            self.assertEqual(response.status_code, 400)
        load.assert_not_called()
        load.return_value = None
        response = self.client.get("/api/hr/achievement?month=2024-02")
        self.assertEqual(load.call_args.args[0], date(2024, 2, 1))
        self.assertIsNone(response.get_json()["data"])
        self.assertTrue(response.cache_control.no_store)
