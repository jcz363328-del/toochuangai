"""按文件保存 MCF 批次。只写独立物流表，撤销不会改写赛狐数据。"""
import json
from contextlib import contextmanager
from pathlib import Path

import pytds

from secret_settings import sql_server_config
from .tk_mcf_import import ACTIONS, ImportProblem
from .tk_tracking import chunks

SCHEMA = Path(__file__).with_name('tk_mcf_schema.sql')
LOCK = """
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET ANSI_NULLS, ANSI_PADDING, ANSI_WARNINGS, ARITHABORT, CONCAT_NULL_YIELDS_NULL, QUOTED_IDENTIFIER ON;
    SET NUMERIC_ROUNDABORT OFF;
    DECLARE @rc int;
    EXEC @rc = sys.sp_getapplock @Resource='TK_MCF_Tracking_write',
        @LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=10000;
    SELECT @rc;
"""


@contextmanager
def transaction(write=False):
    conn = pytds.connect(**sql_server_config(), autocommit=False)
    try:
        cursor = conn.cursor()
        if write:
            cursor.execute(LOCK, None)
            if cursor.fetchone()[0] < 0:
                raise ImportProblem('其他导入正在进行，请稍后重试')
        yield Store(cursor)
        if write:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class Store:
    def __init__(self, cursor):
        self.cursor = cursor

    def query(self, sql, params=None):
        self.cursor.execute(sql, params)
        return self.cursor.fetchall()

    def ready(self):
        return self.query("SELECT OBJECT_ID(N'dbo.TK_MCF_ImportBatch',N'U')")[0][0] is not None

    def save(self, files, user_id, user_name):
        if not self.ready():
            self.cursor.execute(SCHEMA.read_text(encoding='utf-8'), None)
        for file in files:
            params = (int(file['shop']), file['name'], user_id, user_name, file['total'],
                      file['imported'], file['skipped'], json.dumps(file['rows'], ensure_ascii=False))
            batch_id = self.query("""
                INSERT dbo.TK_MCF_ImportBatch
                    (Dian,FileName,UserID,DaoRuRen,Total,Imported,Skipped,Details)
                OUTPUT inserted.ID VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """, params)[0][0]
            file['batch'] = batch_id
            entries = [
                (batch_id, int(file['shop']), r['order'], r['tracking'], r['shipped'] or None,
                 r['goods'], r['seller'], int(r['status'] == 'replace'))
                for r in file['rows'] if r['status'] in ACTIONS
            ]
            # 每批使用 1600 个参数，低于 SQL Server 的 2100 个参数上限。
            for group in chunks(entries, size=200):
                placeholders = ','.join(['(%s,%s,%s,%s,%s,%s,%s,%s)'] * len(group))
                self.cursor.execute(f"""
                    INSERT dbo.TK_MCF_Tracking
                        (BatchID,Dian,FaYangDingDanHao,GenZongHao,FaHuoShiJian,GoodsID,SellerName,Replaces)
                    VALUES {placeholders}
                """, tuple(value for row in group for value in row))
            if entries:
                self.refresh(batch_id)

    def refresh(self, batch_id):
        # 只重算这个文件涉及的订单。按未撤销批次重放，保留最后一次替换及后续追加。
        self.cursor.execute("""
            DECLARE @orders TABLE (Dian INT, DanHao NVARCHAR(50), PRIMARY KEY(Dian,DanHao));
            INSERT @orders SELECT DISTINCT Dian,FaYangDingDanHao
            FROM dbo.TK_MCF_Tracking WHERE BatchID=%s;
            UPDATE t SET IsActive=0 FROM dbo.TK_MCF_Tracking t
            JOIN @orders o ON o.Dian=t.Dian AND o.DanHao=t.FaYangDingDanHao
            WHERE t.IsActive=1;

            WITH versions AS (
                SELECT t.ID,t.BatchID,
                    MAX(CASE WHEN t.Replaces=1 THEN t.BatchID ELSE 0 END)
                        OVER(PARTITION BY t.Dian,t.FaYangDingDanHao) AS Cutoff,
                    ROW_NUMBER() OVER(PARTITION BY t.Dian,t.FaYangDingDanHao,t.GenZongHao
                                      ORDER BY t.BatchID DESC,t.ID DESC) AS Seq
                FROM dbo.TK_MCF_Tracking t
                JOIN @orders o ON o.Dian=t.Dian AND o.DanHao=t.FaYangDingDanHao
                JOIN dbo.TK_MCF_ImportBatch b ON b.ID=t.BatchID AND b.UndoneAt IS NULL
            )
            UPDATE t SET IsActive=1 FROM dbo.TK_MCF_Tracking t
            JOIN versions v ON v.ID=t.ID AND v.BatchID>=v.Cutoff AND v.Seq=1;
        """, (batch_id,))

    def undo(self, batch_id, user_id):
        if not self.ready() or not self.query("""
            UPDATE dbo.TK_MCF_ImportBatch SET UndoneAt=SYSDATETIME()
            OUTPUT inserted.ID
            WHERE ID=%s AND UserID=%s AND UndoneAt IS NULL AND Imported>0
        """, (batch_id, user_id)):
            raise ImportProblem('仅能撤销本人尚未撤销且已写入物流的批次')
        self.refresh(batch_id)

    def history(self, user_id, before):
        if not self.ready():
            return []
        result = []
        for row in self.query("""
            SELECT TOP (51) ID,Dian,FileName,UserID,DaoRuRen,DaoRuShiJian,
                   Total,Imported,Skipped,UndoneAt FROM dbo.TK_MCF_ImportBatch
            WHERE ID < %s ORDER BY ID DESC
        """, (before,)):
            batch, shop, name, uid, actor, time, total, imported, skipped, undone = row
            result.append(dict(batch=batch, shop=str(shop), name=name, actor=actor,
                               date=str(time), total=total, imported=imported, skipped=skipped,
                               errors=total-imported-skipped, undone=str(undone or ''),
                               canUndo=uid == user_id and not undone and imported > 0))
        return result

    def detail(self, batch_id):
        rows = self.ready() and self.query("""
            SELECT FileName,Dian,Details,UndoneAt FROM dbo.TK_MCF_ImportBatch WHERE ID=%s
        """, (batch_id,))
        if not rows:
            raise ImportProblem('找不到该导入记录')
        name, shop, details, undone = rows[0]
        return dict(batch=batch_id, name=name, shop=str(shop), rows=json.loads(details),
                    undone=str(undone or ''))
