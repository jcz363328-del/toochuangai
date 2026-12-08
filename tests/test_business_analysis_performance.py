import copy
import unittest
from unittest.mock import patch

from Department.总经办 import business_analysis_performance as performance
from business_analysis_fiscal_overview import shape_fiscal_overview
from business_analysis_access import prepare_business_analysis_payload


def financial_rows(period="2026-11", latest="2026-12-07"):
    return [dict(
        PeriodStart=f"{period}-01", Store=store, Operator=operator, Department=department,
        Target=500000, Actual=sales, GrossProfit=profit, MarginBase=base,
        LatestActualDate=latest, IsMetricStore=1,
        PreviousMonthDaily=[
            {"day": 1, "sales": 100, "grossProfit": 10, "marginBase": 120},
            {"day": 8, "sales": 500, "grossProfit": 50, "marginBase": 600}],
        YearAgoDaily=[{"day": 1, "sales": 200, "grossProfit": 20, "marginBase": 240}],
    ) for store, operator, department, sales, profit, base in (
        (25, "甲", "周雪", 355719.73, 56213.37, 364455.13),
        (26, "乙", "周雪", 1000, 0, 2000),
        (27, "丙", "王钰媛", 500, -50, 600),
    )]


ENVELOPE = {
    "data": {"meta": {}, "performance": {
        "stores": [{"store": 25, "tier": "金1", "openedOn": "2020-01-01", "current": {"sales": 1}}],
        "periodRows": [{"store": 25, "sales": 1}],
    }, "storeTiers": [{"store": 25, "tier": "金1"}], "shipping": [], "slowMoving": []},
    "formulas": [], "source": {"mode": "daily-snapshot"},
}
OWNER = {"role": "business_owner", "canViewAmounts": True}


class SharedFinancialSnapshotTests(unittest.TestCase):
    def unified(self, rows, period="2026-11", scope=OWNER):
        with patch.object(performance, "_fetch_raw_rows", return_value=rows):
            unified = performance.synchronize_performance(ENVELOPE, period)
        scoped = prepare_business_analysis_payload(unified, scope, period)
        return performance.refresh_financial_formulas(scoped)

    def test_every_store_and_department_agrees_with_home_and_keeps_tiers(self):
        original = copy.deepcopy(ENVELOPE)
        rows = financial_rows()
        home = shape_fiscal_overview(rows, "2026-2027", OWNER,
                                    {"periodType": "month", "period": "2026-11"})
        result = self.unified(rows)
        financials = result["data"]["performance"]
        for store in financials["stores"]:
            expected = next(row for row in home["stores"] if row["key"] == str(store["store"]))
            self.assertEqual(store["current"]["sales"], expected["actual"])
            self.assertEqual(store["current"]["grossMargin"], expected["grossMargin"])
        for department in financials["departments"]:
            if not department["isTotal"]:
                expected = next(row for row in home["departments"] if row["name"] == department["name"])
                self.assertEqual(department["current"]["sales"], expected["actual"])
                self.assertEqual(department["current"]["grossMargin"], expected["grossMargin"])
        self.assertEqual(financials["stores"][0]["tier"], "金1")
        self.assertEqual(result["data"]["storeTiers"], original["data"]["storeTiers"])
        self.assertEqual(result["data"]["meta"]["financialSnapshot"]["latestActualDate"],
                         home["period"]["latestActualDate"])
        self.assertEqual(ENVELOPE, original)

    def test_current_month_compares_same_days_and_traces_match(self):
        result = self.unified(financial_rows("2026-12"), "2026-12")
        store = result["data"]["performance"]["stores"][0]
        self.assertEqual(store["previous"]["sales"], 100)
        self.assertEqual(store["yearAgo"]["sales"], 200)
        self.assertEqual(result["data"]["meta"]["financialSnapshot"]["days"],
                         {"current": 7, "previous": 7, "yearAgo": 7})
        formula = next(row for row in result["formulas"] if row["id"] == "growth.daily_mom")
        self.assertEqual(next(row["value"] for row in formula["inputs"] if row["key"] == "daysCurrent"), 7)
        self.assertAlmostEqual(formula["value"], (355719.73 + 1500) / 300 - 1)

    def test_closed_month_comparison_uses_full_previous_month(self):
        result = self.unified(financial_rows())
        self.assertEqual(result["data"]["performance"]["stores"][0]["previous"]["sales"], 600)
        self.assertEqual(result["data"]["meta"]["financialSnapshot"]["days"],
                         {"current": 30, "previous": 31, "yearAgo": 30})

    def test_leap_year_month_and_year_boundaries(self):
        for period, latest, previous_label, expected_days in (
            ("2028-02", "2028-02-29", "2028-01", {"current": 29, "previous": 31, "yearAgo": 28}),
            ("2027-01", "2027-01-07", "2026-12", {"current": 7, "previous": 7, "yearAgo": 7}),
            ("2026-06", "2026-06-07", "2026-05", {"current": 7, "previous": 7, "yearAgo": 7}),
        ):
            with self.subTest(period=period):
                result = self.unified(financial_rows(period, latest), period)
                self.assertEqual(result["data"]["performance"]["periods"][1]["label"], previous_label)
                self.assertEqual(result["data"]["meta"]["financialSnapshot"]["days"], expected_days)

    def test_scope_filters_canonical_rows_and_formula_inputs(self):
        result = self.unified(financial_rows(), scope={
            "role": "member", "department": "运营一部", "operator": "甲", "canViewAmounts": False,
        })
        self.assertEqual([row["store"] for row in result["data"]["performance"]["stores"]], [25])
        self.assertTrue(all(row["store"] == 25 for row in result["data"]["performance"]["periodRows"]))
        for formula in result["formulas"]:
            if formula["unit"] == "USD":
                self.assertIsNone(formula["value"])
            self.assertTrue(all(row["value"] is None for row in formula["inputs"] if not row["key"].startswith("days")))

    def test_legacy_snapshot_does_not_mix_with_stale_dashboard_financials(self):
        rows = financial_rows()
        del rows[0]["PreviousMonthDaily"]
        with self.assertRaises(performance.FinancialSnapshotUnavailable):
            self.unified(rows)


if __name__ == "__main__":
    unittest.main()
