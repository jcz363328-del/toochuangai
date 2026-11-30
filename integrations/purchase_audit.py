"""SQL Server per-item purchase audit with a durable result retry queue."""
from __future__ import annotations
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json
import logging
import os
from pathlib import Path
import uuid
import pytds
from secret_settings import sql_server_config
from integrations.sellfox.sellfox_purchase import PurchaseUncertain

LOG = logging.getLogger(__name__)
SHANGHAI = timezone(timedelta(hours=8))


class AuditUnavailable(RuntimeError):
    pass


def _now():
    return datetime.now(SHANGHAI).replace(tzinfo=None)


def ensure_table():
    migration = Path(__file__).resolve().parents[1] / "migrations/20261128_liuheng_purchase_audit.sql"
    with closing(pytds.connect(**sql_server_config())) as connection:
        connection.cursor().execute(migration.read_text(encoding="utf-8"), None)
        connection.commit()


def template_items(rows, source_skus):
    if len(rows) != len(source_skus):
        raise ValueError("采购留痕明细不完整")
    return [{"source_sku": str(source), "sku": str(row[1]), "store": str(row[2]),
             "warehouse": str(row[5]), "purchaser": str(row[7]), "quantity": int(row[8])}
            for row, source in zip(rows, source_skus)]


def _start(operation_id, module, action, user_id, user_name, items, filename, snapshot):
    if not user_id or not user_name or not items:
        raise ValueError("缺少采购留痕所需的登录身份或商品明细")
    stamp = _now()
    records = [(operation_id, index, stamp, module, action, user_id, user_name,
                item["source_sku"], item["sku"], item["store"], item["purchaser"],
                item["quantity"], item["warehouse"], filename, snapshot)
               for index, item in enumerate(items, 1)]
    with closing(pytds.connect(**sql_server_config())) as connection:
        try:
            cursor = connection.cursor()
            prefix = ("INSERT INTO dbo.LiuHeng (OperationID,[LineNo],OperationAt,Module,Action,UserID,UserName,"
                      "SourceSKU,SKU,Store,Purchaser,Quantity,Warehouse,FileName,SnapshotName,Status) VALUES ")
            placeholder = "(" + ",".join(["%s"] * 15) + ",'pending')"
            for offset in range(0, len(records), 100):
                batch = records[offset:offset + 100]
                cursor.execute(prefix + ",".join([placeholder] * len(batch)), tuple(value for row in batch for value in row))
            connection.commit()
        except Exception:
            connection.rollback()
            raise


def _write_result(event):
    with closing(pytds.connect(**sql_server_config())) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "UPDATE dbo.LiuHeng SET Status=%s,CompletedAt=%s,Reused=%s,ResultMessage=%s,RemoteResult=%s "
            "WHERE OperationID=%s",
            (event["status"], datetime.fromisoformat(event["completed_at"]), event["reused"],
             event["message"], event["result"], event["operation_id"]))
        if cursor.rowcount == 0:
            raise RuntimeError("未找到待更新的留痕明细")
        connection.commit()


def flush_results(queue_dir):
    directory = Path(queue_dir)
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json"))[:20]:
        try:
            _write_result(json.loads(path.read_text(encoding="utf-8")))
            path.unlink(missing_ok=True)
        except Exception:
            LOG.exception("Pending LiuHeng result could not be synchronized")
            break


class trace:
    """Fail before any external action if detail rows cannot be audited."""
    def __init__(self, *, module, action, user_id, user_name, items, queue_dir, filename=None, snapshot=None):
        self.id = str(uuid.uuid4())
        self.module, self.action = module, action
        self.user_id, self.user_name = user_id, user_name
        self.items, self.queue_dir = items, Path(queue_dir)
        self.filename, self.snapshot = filename, snapshot
        self.result, self.reused, self.pending = None, False, False

    def __enter__(self):
        flush_results(self.queue_dir)
        try:
            _start(self.id, self.module, self.action, self.user_id, self.user_name,
                   self.items, self.filename, self.snapshot)
        except Exception as error:
            raise AuditUnavailable("留痕记录写入失败，操作尚未执行，请重试") from error
        return self

    def __exit__(self, kind, error, traceback):
        status = "uncertain" if isinstance(error, PurchaseUncertain) else "failed" if error else "success"
        event = {"operation_id": self.id, "status": status, "completed_at": _now().isoformat(),
                 "reused": self.reused, "message": str(error)[:2000] if error else "重复请求复用已有结果" if self.reused else "操作成功",
                 "result": json.dumps(self.result, ensure_ascii=False, default=str) if self.result is not None else None}
        path = self.queue_dir / (self.id + ".json")
        try:
            self.queue_dir.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                json.dump(event, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            _write_result(event)
            path.unlink(missing_ok=True)
        except Exception:
            self.pending = True
            LOG.exception("LiuHeng completion pending for operation %s", self.id)
        return False
