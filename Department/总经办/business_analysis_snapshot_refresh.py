"""Scheduled entry point for refreshing the business-analysis fiscal snapshot."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date
from pathlib import Path

from business_analysis_fiscal_overview import refresh_fiscal_overview_snapshot
from business_analysis_store_tier_promotion import notify_store_tier_promotions
from business_analysis_store_tier_refresh import refresh_store_tiers
from business_analysis_store_tier_history_snapshot import refresh_store_tier_history_snapshot


def main():
    root = Path(__file__).resolve().parents[2]
    pending_path = root / "business_analysis" / "data" / ".promotion-pending.json"

    def remember_pending(start, end):
        if pending_path.exists():
            prior = json.loads(pending_path.read_text(encoding="utf-8"))
            start = min(start, date.fromisoformat(prior["fromDate"]))
            end = max(end, date.fromisoformat(prior["throughDate"]))
        pending_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = pending_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"fromDate": start.isoformat(), "throughDate": end.isoformat()}), encoding="utf-8")
        os.replace(temporary, pending_path)

    store_tier_result = refresh_store_tiers(before_commit=remember_pending)
    store_tier_history_result = refresh_store_tier_history_snapshot()
    promotion_result = None
    if pending_path.exists():
        pending = json.loads(pending_path.read_text(encoding="utf-8"))
        promotion_result = notify_store_tier_promotions(
            date.fromisoformat(pending["fromDate"]),
            date.fromisoformat(pending["throughDate"]),
        )
        if promotion_result.get("failed"):
            raise RuntimeError(f"Promotion notification failed: {promotion_result['failed']}")
        pending_path.unlink()
    dashboard = subprocess.run(
        ["node", "scripts/refresh-dashboard-snapshot.mjs"],
        cwd=root / "Department" / "总经办" / "business_analysis",
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    dashboard_result = json.loads(dashboard.stdout.strip().splitlines()[-1])
    result = refresh_fiscal_overview_snapshot("2026-2027")
    result["storeTierRefresh"] = store_tier_result
    result["storeTierHistorySnapshot"] = store_tier_history_result
    result["storeTierPromotionNotifications"] = promotion_result or {
        "status": "up-to-date",
        "detected": 0,
        "sent": 0,
        "skipped": 0,
        "failed": [],
        "recipients": ["蔡晶", "王晓菁", "韩雅俊", "陈子烨", "周俊成", "崔晓晨"],
    }
    result["dashboardSnapshot"] = dashboard_result
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
