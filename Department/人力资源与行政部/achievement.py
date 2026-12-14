"""按《五个部门的达成率-人力》刷新查询和“按月展示”公式生成图表数据。"""
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta

import pytds

from secret_settings import sql_server_config


DEPARTMENTS = (
    ("一部", "周雪"),
    ("二部", "王钰媛"),
    ("三部", "大张雯"),
    ("六部", "郭鑫"),
    ("七部", "侯瑞昕"),
)

MONTHS_SQL = """
    SELECT DISTINCT Nian, Yue FROM dbo.v_ZhiBiao
    WHERE BuMen <> N'TT' ORDER BY Nian DESC, Yue DESC
"""
TARGET_SQL = """
    SELECT Nian, Yue, BuMen, SUM(ZhiBiao)
    FROM dbo.v_ZhiBiao
    WHERE CaiNian = %s AND BuMen <> N'TT'
    GROUP BY Nian, Yue, BuMen
"""
SALES_SQL = """
    SELECT y, m, BuMen, ROUND(SUM(XiaoShouE), 0), MAX(RiQi)
    FROM dbo.v_MaoLiLv
    WHERE RiQi >= %s AND RiQi < %s AND BuMen NOT IN (N'毕景春', N'TT')
    GROUP BY y, m, BuMen
"""


def _fiscal_start(selected):
    return selected.year if selected.month >= 6 else selected.year - 1


def _chart(targets, sales, start, end, today):
    # 先按月、部门在数据库舍入销售额，再按表中 SUMIF / SUMIFS 汇总。
    goals, amounts = defaultdict(float), defaultdict(float)
    for _, _, department, target in targets:
        goals[department] += float(target or 0)
    for _, _, department, actual, _ in sales:
        amounts[department] += float(actual or 0)

    def rate(actual, goal):
        return actual / goal if goal and sales else None

    # D12/F12 覆盖查询返回的所有部门，包括未单列在五个柱子中的销售额。
    return {
        "rows": [
            {"name": label, "leader": leader, "rate": rate(amounts[leader], goals[leader])}
            for label, leader in DEPARTMENTS
        ],
        "rate": rate(sum(amounts.values()), sum(goals.values())),
        "progress": (min(max(today, start), end) - start) / (end - start),
        "asOf": max((row[4].isoformat()[:10] for row in sales), default=None),
    }


def build_achievement(selected, targets, sales, today):
    start_year = _fiscal_start(selected)
    start, end = date(start_year, 6, 1), date(start_year + 1, 6, 1)
    # F7:F12 不带月份条件，切换同一财年内的月份只更新月图。
    monthly = {}
    periods = sorted({(r[0], r[1]) for r in targets})
    for year, month in periods:
        first = date(year, month, 1)
        if first > today:
            continue
        following = first + timedelta(days=monthrange(year, month)[1])
        monthly[first.strftime("%Y-%m")] = _chart(
            [r for r in targets if r[:2] == (year, month)],
            [r for r in sales if r[:2] == (year, month)],
            first, following, today,
        )
    return {
        "fiscalYear": f"{start_year}-{start_year + 1}",
        "targetMonths": len(periods),
        "annual": _chart(targets, sales, start, end, today),
        "monthly": monthly,
    }


def load_achievement(selected, today):
    with pytds.connect(**sql_server_config(), login_timeout=6, timeout=60) as connection:
        with connection.cursor() as cursor:
            cursor.execute(MONTHS_SQL)
            months = (date(y, m, 1) for y, m in cursor.fetchall())
            available = [day for day in months if day <= today]
            if not available:
                return None
            selected = selected or available[0]
            if selected not in available:
                return None
            year = _fiscal_start(selected)
            cursor.execute(TARGET_SQL, (f"{year}-{year + 1}",))
            targets = cursor.fetchall()
            cursor.execute(SALES_SQL, (date(year, 6, 1), date(year + 1, 6, 1)))
            sales = cursor.fetchall()

    data = build_achievement(selected, targets, sales, today)
    data["months"] = [day.strftime("%Y-%m") for day in available]
    return data
