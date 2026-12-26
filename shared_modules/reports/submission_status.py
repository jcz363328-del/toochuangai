"""Owner-scoped submission receipts, committed together with the report in SQL Server."""

import json
from contextlib import contextmanager
from functools import lru_cache

import pytds

from secret_settings import sql_server_config


@contextmanager
def transaction():
    conn = pytds.connect(**sql_server_config())
    try:
        yield conn.cursor()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@lru_cache(maxsize=1)
def ensure_schema():
    # Multiple portal workers may receive their first submission simultaneously.
    with transaction() as cur:
        cur.execute("""
            IF OBJECT_ID(N'dbo.baogao_submission', N'U') IS NULL
            BEGIN
                DECLARE @result int;
                EXEC @result = sys.sp_getapplock @Resource = 'baogao_submission_schema',
                    @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 10000;
                IF @result < 0 THROW 50001, N'报告进度表初始化超时', 1;
                IF OBJECT_ID(N'dbo.baogao_submission', N'U') IS NULL
                BEGIN
                    CREATE TABLE dbo.baogao_submission (
                        owner_id nvarchar(128) NOT NULL,
                        request_id nvarchar(64) NOT NULL,
                        report_id nvarchar(160) NOT NULL,
                        retired_key nvarchar(64) NOT NULL DEFAULT N'',
                        report_kind nvarchar(20) NOT NULL,
                        submitted_at datetime2 NOT NULL,
                        image_count int NOT NULL,
                        stage varchar(24) NOT NULL,
                        updated_at datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
                        retry_data nvarchar(max) NULL,
                        PRIMARY KEY (owner_id, request_id),
                        UNIQUE (owner_id, report_id, retired_key)
                    );
                END
            END
        """)


def lookup(owner, *, request_id=None, report_ids=None):
    """Return only receipt metadata. Never expose stored notification arguments."""
    ids = list(dict.fromkeys(report_ids or []))[:100]
    if not request_id and not ids:
        return []
    ensure_schema()
    if request_id:
        predicate, params = "request_id=%s", (owner, request_id)
    else:
        placeholders = ",".join(["%s"] * len(ids))
        predicate = f"retired_key=N'' AND report_id IN ({placeholders})"
        params = (owner, *ids)
    with transaction() as cur:
        cur.execute(f"""
            SELECT request_id, report_id, report_kind, submitted_at, image_count, stage,
                   DATEDIFF(second, updated_at, SYSUTCDATETIME())
            FROM dbo.baogao_submission WHERE owner_id=%s AND {predicate}
        """, params)
        return [
            dict(request_id=key, report_id=wid, report_kind=kind,
                 submitted_at=when.strftime("%Y-%m-%d %H:%M:%S"), image_count=count,
                 stage=stage, delayed=age > 900 and stage in ("ocr", "analyzing", "notifying"))
            for key, wid, kind, when, count, stage, age in cur.fetchall()
        ]


def save_report(owner, receipt, sql, editing):
    """Only the transaction that won this key may start workers or clear the draft."""
    ensure_schema()
    with transaction() as cur:
        cur.execute("""
            SELECT 1 FROM dbo.baogao_submission WITH (UPDLOCK, HOLDLOCK)
            WHERE owner_id=%s AND request_id=%s
        """, (owner, receipt["request_id"]))
        if cur.fetchone():
            return False
        if editing:
            cur.execute("""
                UPDATE dbo.baogao_submission SET stage='superseded', retired_key=request_id, retry_data=NULL
                WHERE owner_id=%s AND report_id=%s AND stage='recalled'
            """, (owner, receipt["report_id"]))
        cur.execute("""
            INSERT INTO dbo.baogao_submission
                (owner_id, request_id, report_id, report_kind, submitted_at, image_count, stage)
            VALUES (%s, %s, %s, %s, CONVERT(datetime2, %s, 120), %s, %s)
        """, (owner, receipt["request_id"], receipt["report_id"], receipt["report_kind"],
              receipt["submitted_at"], receipt["image_count"], receipt["stage"]))
        cur.execute(sql, None)
        if editing and cur.rowcount == 0:
            raise ValueError("原报告不存在")
    return True


def set_stage(owner, key, stage, retry=None):
    with transaction() as cur:
        cur.execute("""
            UPDATE dbo.baogao_submission SET stage=%s, updated_at=SYSUTCDATETIME(), retry_data=%s
            WHERE owner_id=%s AND request_id=%s AND stage NOT IN ('superseded','recalled')
        """, (stage, json.dumps(retry, ensure_ascii=False) if retry else None, owner, key))


def claim_retry(owner, key):
    ensure_schema()
    with transaction() as cur:
        cur.execute("""
            UPDATE dbo.baogao_submission SET stage='notifying', updated_at=SYSUTCDATETIME()
            OUTPUT inserted.retry_data
            WHERE owner_id=%s AND request_id=%s AND stage='notify_failed' AND retry_data IS NOT NULL
        """, (owner, key))
        row = cur.fetchone()
        return json.loads(row[0]) if row else None


def reserve_recall(owner, wid):
    """Serialize recall against a retry. Older reports have no receipt."""
    ensure_schema()
    with transaction() as cur:
        cur.execute("""
            SELECT request_id, stage FROM dbo.baogao_submission WITH (UPDLOCK, HOLDLOCK)
            WHERE owner_id=%s AND report_id=%s AND retired_key=N''
        """, (owner, wid))
        row = cur.fetchone()
        if not row:
            return None
        if row[1] not in ('sent', 'notify_failed', 'analysis_failed', 'delivery_unknown', 'recalled'):
            raise ValueError('报告仍在处理，请稍后再撤回')
        cur.execute("""
            UPDATE dbo.baogao_submission SET stage='recalling'
            WHERE owner_id=%s AND request_id=%s
        """, (owner, row[0]))
        return row


def finish_recall(owner, reservation, success):
    if not reservation:
        return
    with transaction() as cur:
        cur.execute("""
            UPDATE dbo.baogao_submission SET stage=%s, updated_at=SYSUTCDATETIME(),
                retry_data=CASE WHEN %s=1 THEN NULL ELSE retry_data END
            WHERE owner_id=%s AND request_id=%s AND stage='recalling'
        """, ('recalled' if success else reservation[1], int(success), owner, reservation[0]))
