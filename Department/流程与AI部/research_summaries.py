"""Durable AI reading jobs, shared between the CLI, application processes and automatic imports."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import threading
import time
import uuid

from . import research_digest as digest, research_spark
from .research_knowledge import now

log = logging.getLogger(__name__)
LEASE = 600
CURRENT = """ FROM research_summaries b JOIN sources s ON s.id=b.source_id AND s.digest=b.digest
              WHERE s.status='ready' """


def counts(store):
    with store.connect() as db:
        return dict(db.execute("SELECT b.state,count(*)" + CURRENT + "GROUP BY b.state"))


def claim(store, source_id=None):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT b.source_id,b.digest,b.attempts" + CURRENT + """
            AND b.state<>'ready' AND b.retry_at<=? AND (? IS NULL OR b.source_id=?)
            ORDER BY b.attempts,length(s.content),s.id LIMIT 1""", (time.time(), source_id, source_id)).fetchone()
        if not row:
            return None
        job = dict(row, lease=uuid.uuid4().hex)
        db.execute("""UPDATE research_summaries SET state='running',lease=:lease,attempts=attempts+1,
                   retry_at=:expiry,error='' WHERE source_id=:source_id AND digest=:digest""",
                   dict(job, expiry=time.time()+LEASE))
        return job


def run_one(store, job, provider=None, model=None):
    started = time.monotonic()
    ident = job["source_id"], job["digest"]
    where = " WHERE source_id=? AND digest=? AND lease=?"
    params = (*ident, job["lease"])

    def part(text, make):
        key = hashlib.sha256((digest.NOTES + text).encode()).hexdigest()
        with store.connect() as db:
            cached = db.execute("""SELECT payload FROM research_summary_parts
                        WHERE source_id=? AND digest=? AND part_key=?""", (*ident, key)).fetchone()
        if cached:
            return json.loads(cached[0])
        value = make()
        with store.connect() as db:
            if not db.execute("UPDATE research_summaries SET retry_at=?" + where +
                              " AND EXISTS (SELECT 1 FROM sources WHERE id=? AND digest=? AND status='ready')",
                              (time.time()+LEASE, *params, *ident)).rowcount:
                raise InterruptedError()
            db.execute("INSERT OR REPLACE INTO research_summary_parts VALUES(?,?,?,?)",
                       (*ident, key, digest.pack(value)))
        return value

    try:
        snap = store.snapshot(*ident)
        if not snap:
            raise InterruptedError()
        result = digest.generate(snap, provider or research_spark.complete, part)
        with store.connect() as db:
            saved = db.execute("""UPDATE research_summaries SET state='ready',payload=?,model=?,completed_at=?,
                retry_at=0,error='',lease=''""" + where +
                " AND EXISTS (SELECT 1 FROM sources WHERE id=? AND digest=? AND status='ready')",
                (digest.pack(result), model or research_spark.spark.MODEL, now(), *params, *ident)).rowcount
            if saved:
                db.execute("DELETE FROM research_summary_parts WHERE source_id=? AND digest=?", ident)
        return ("ready" if saved else "superseded", round(time.monotonic()-started, 1))
    except Exception as exc:
        reason = type(exc).__name__
        if type(exc) is ValueError and str(exc).startswith("Summary"):
            reason = str(exc)[:70]
        delay = (30, 120, 600, 3600, 21600, 86400)[min(job["attempts"], 5)]
        with store.connect() as db:
            db.execute("UPDATE research_summaries SET state='failed',retry_at=?,lease='',error=?" + where,
                       (time.time()+delay, reason, *params))
        log.warning("Research summary %s: %s", ident[0][:8], reason)
        return (reason, round(time.monotonic()-started, 1))


def drain(store, workers=1, provider=None, model=None):
    def work():
        while (job := claim(store)):
            status, duration = run_one(store, job, provider, model)
            print(job["source_id"][:8], status, duration, counts(store), flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for task in [pool.submit(work) for _ in range(workers)]:
            task.result()


def start(app):
    from .research_agent import store
    if app.extensions.get("research_summary_worker"):
        return
    shutdown = threading.Event()

    def process():
        while not shutdown.is_set():
            try:
                engine = app.extensions.get("research_summary_engine")
                if engine or research_spark.configured():
                    with app.app_context():
                        knowledge = store()
                        job = claim(knowledge)
                        if job:
                            run_one(knowledge, job, *(engine or ()))
                            continue
            except Exception as exc:
                log.warning("Research summary worker: %s", type(exc).__name__)
            shutdown.wait(15)
    worker = threading.Thread(target=process, daemon=True, name="research-summary")
    app.extensions["research_summary_worker"] = worker
    app.extensions["research_summary_shutdown"] = shutdown
    worker.start()


if __name__ == "__main__":
    import argparse
    from flask import Flask
    from .research_agent import store
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=1)
    args = parser.parse_args()
    with Flask(__name__).app_context():
        if not research_spark.configured():
            raise SystemExit("请先配置 DGX Spark。")
        db = store()
        print(counts(db), flush=True)
        drain(db, args.workers)
        print(counts(db), flush=True)
