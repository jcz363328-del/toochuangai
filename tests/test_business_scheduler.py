import importlib.util
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("business_scheduler", ROOT / "docker/business_scheduler.py")
scheduler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scheduler)


class BusinessSchedulerTests(unittest.TestCase):
    def test_due_at_noon_and_catches_up_only_without_success(self):
        self.assertFalse(scheduler.business_due(datetime(2026, 12, 1, 11, 59), None))
        self.assertTrue(scheduler.business_due(datetime(2026, 12, 1, 12), None))
        self.assertFalse(scheduler.business_due(datetime(2026, 12, 1, 13), "2026-12-01"))
        self.assertTrue(scheduler.business_due(datetime(2026, 12, 2, 13), "2026-12-01"))

    def test_records_only_valid_success(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            payload = {"fiscalYear": "2026-2027", "rowCount": 516,
                       "cachePath": "/app/business_analysis/data/fiscal-overview-2026-2027.json"}
            class Result:
                stdout = json.dumps(payload) + "\n"
                stderr = ""
            with patch.object(scheduler, "BUSINESS_STATE", state), patch.object(scheduler.subprocess, "run", return_value=Result()):
                scheduler.run_business_job(datetime(2026, 12, 1, 12))
                self.assertEqual("2026-12-01", scheduler.read_business_success())
                state.unlink()
                payload["rowCount"] = 0
                Result.stdout = json.dumps(payload)
                scheduler.run_business_job(datetime(2026, 12, 1, 12))
                self.assertFalse(state.exists())

    def test_empty_query_does_not_replace_snapshot(self):
        from Department.总经办 import business_analysis_fiscal_overview as fiscal
        with patch.object(fiscal, "_query_raw_rows", return_value=[]), patch.object(fiscal, "_write_disk_cache") as write:
            with self.assertRaises(ValueError):
                fiscal.refresh_fiscal_overview_snapshot("2026-2027")
            write.assert_not_called()

    def test_pending_promotion_survives_interruption_and_is_replayed(self):
        from Department.总经办 import business_analysis_snapshot_refresh as refresh
        from datetime import date
        with TemporaryDirectory() as directory:
            fake_file = Path(directory) / "Department" / "总经办" / "refresh.py"
            pending = Path(directory) / "business_analysis/data/.promotion-pending.json"
            def committed_before_crash(before_commit):
                before_commit(date(2026, 11, 29), date(2026, 11, 29))
                raise RuntimeError("interrupted")
            with patch.object(refresh, "__file__", str(fake_file)), patch.object(refresh, "refresh_store_tiers", side_effect=committed_before_crash):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    refresh.main()
            self.assertTrue(pending.exists())
            with patch.object(refresh, "__file__", str(fake_file)), \
                 patch.object(refresh, "refresh_store_tiers", return_value={"status": "up-to-date"}), \
                 patch.object(refresh, "refresh_store_tier_history_snapshot", return_value={}), \
                 patch.object(refresh, "notify_store_tier_promotions", return_value={"failed": []}) as notify, \
                 patch.object(refresh.subprocess, "run", return_value=SimpleNamespace(stdout="{}\n")), \
                 patch.object(refresh, "refresh_fiscal_overview_snapshot", return_value={}):
                refresh.main()
                notify.assert_called_once_with(date(2026, 11, 29), date(2026, 11, 29))
            self.assertFalse(pending.exists())


if __name__ == "__main__":
    unittest.main()
