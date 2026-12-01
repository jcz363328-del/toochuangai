from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
from threading import Event
from zoneinfo import ZoneInfo

BUSINESS_ROOT = Path("/app")
BUSINESS_STATE = BUSINESS_ROOT / "business_analysis/data/.daily-refresh-state.json"
PYTHON = "/usr/local/bin/python"


def business_due(now, last_success):
    return now.hour >= 12 and last_success != now.date().isoformat()


def read_business_success():
    try:
        return json.loads(BUSINESS_STATE.read_text(encoding="utf-8")).get("date")
    except (OSError, ValueError, AttributeError):
        return None


def run_business_job(now):
    try:
        result = subprocess.run([PYTHON, "business_analysis_snapshot_refresh.py"], cwd=BUSINESS_ROOT,
                                check=True, capture_output=True, text=True, encoding="utf-8")
        print(result.stdout, end="", flush=True)
        if result.stderr:
            print(result.stderr, end="", flush=True)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        expected = BUSINESS_ROOT / "business_analysis/data/fiscal-overview-2026-2027.json"
        if payload.get("fiscalYear") != "2026-2027" or payload.get("rowCount", 0) <= 0 or Path(payload.get("cachePath", "")) != expected:
            raise ValueError("Invalid fiscal snapshot result")
        BUSINESS_STATE.parent.mkdir(parents=True, exist_ok=True)
        temporary = BUSINESS_STATE.with_suffix(".tmp")
        temporary.write_text(json.dumps({"date": now.date().isoformat()}), encoding="utf-8")
        os.replace(temporary, BUSINESS_STATE)
        print("scheduled job business: success", flush=True)
    except Exception as exc:
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stdout or "", end="", flush=True)
            print(exc.stderr or "", end="", flush=True)
        print(f"scheduled job business: failed: {exc}", flush=True)


if __name__ == "__main__":
    if os.environ.get("TC_SCHEDULED_JOBS", "0") != "1" or os.environ.get("TC_BUSINESS_SNAPSHOT_JOB", "1") != "1":
        print("Business snapshot job disabled", flush=True)
        Event().wait()
    timezone = ZoneInfo("Asia/Shanghai")
    retry_at = datetime.now(timezone)
    while True:
        now = datetime.now(timezone)
        if now >= retry_at and business_due(now, read_business_success()):
            run_business_job(now)
            retry_at = datetime.now(timezone) + timedelta(hours=1)
        Event().wait(5)
