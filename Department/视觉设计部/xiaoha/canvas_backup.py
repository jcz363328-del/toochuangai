"""Private, account-scoped canvas snapshots and immutable media, outside public image routes."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs
from uuid import uuid4

from .canvas_api_proxy import CanvasRequestError, authenticate_canvas_token

KEY = re.compile(r"(?:image|video|audio|file|video-reference|audio-reference|psd):[a-zA-Z0-9_-]{1,160}")
PROJECT_ID = re.compile(r"[a-zA-Z0-9_-]{1,160}")
MAX_PROJECT = 32 * 1024 * 1024
MAX_FILE = 256 * 1024 * 1024


def _require(ok, message="画布数据格式无效", status=400):
    if not ok:
        raise CanvasRequestError(message, status)


def _length(handler, limit):
    size = int(handler.headers.get("Content-Length", "0"))
    _require(0 < size <= limit, f"文件为空或超过 {limit // 1048576} MB", 413)
    return size


def _keys(value):
    if isinstance(value, dict):
        for field, child in value.items():
            if field == "storageKey" and child:
                _require(isinstance(child, str) and KEY.fullmatch(child))
                yield child
            elif field == "references" and isinstance(child, list):
                for ref in child:
                    if isinstance(ref, str) and KEY.fullmatch(ref):
                        yield ref
            yield from _keys(child)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _asset(folder, key):
    _require(isinstance(key, str) and KEY.fullmatch(key))
    return folder / hashlib.sha256(key.encode()).hexdigest()


def _upload(handler, path):
    size = _length(handler, MAX_FILE)
    mime = handler.headers.get_content_type()
    if not re.fullmatch(r"(?:image|audio|video)/[a-z0-9.+-]{1,64}", mime):
        mime = "application/octet-stream"
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write((mime + "\n").encode("ascii"))
            while size:
                chunk = handler.rfile.read(min(size, 1024 * 1024))
                _require(chunk, "媒体文件上传不完整")
                out.write(chunk)
                size -= len(chunk)
            out.close()
            # A storage key is immutable. Never replace an already saved asset.
            if not path.exists():
                tmp.replace(path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)
    handler.send_json({"success": True})


def _download(handler, path):
    _require(path.is_file(), "未找到画布素材", 404)
    with path.open("rb") as stream:
        mime = stream.readline(100).decode("ascii").strip()
        handler.send_response(200)
        handler.send_header("Content-Type", mime)
        handler.send_header("Content-Length", str(path.stat().st_size - stream.tell()))
        handler.send_header("Content-Disposition", "attachment")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Cache-Control", "private, no-store")
        handler.end_headers()
        shutil.copyfileobj(stream, handler.wfile)


def _save(db, files, workspace, body):
    key, base, project = body.get("id"), body.get("base"), body.get("project")
    _require(isinstance(key, str) and PROJECT_ID.fullmatch(key) and isinstance(base, str))
    if project is None:
        _require(body.get("deleted") is True)
        data = None
    else:
        _require(isinstance(project, dict) and project.get("id") == key
                 and isinstance(project.get("title"), str) and isinstance(project.get("viewport"), dict)
                 and isinstance(project.get("nodes"), list) and isinstance(project.get("connections"), list))
        _require(all(_asset(files, k).is_file() for k in set(_keys(project))), "请先补齐画布素材", 422)
        data = json.dumps(project, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Compare and write in a single transaction, including retries after a lost response.
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT rev, data FROM projects WHERE workspace=? AND id=?", (workspace, key)).fetchone()
        if row and row[1] == data:
            return {"rev": row[0]}
        copy_id = None
        if base != (row[0] if row else ""):
            _require(row and body.get("preserve") == row[0] and data is not None, "另一台设备已修改此画布", 409)
            if row[1]:
                # Both devices edited the same base. Preserve the other edit as an independent project.
                other = json.loads(row[1])
                copy_id = uuid4().hex
                other.update(id=copy_id, title=other["title"] + " · 其他设备副本")
                db.execute("INSERT INTO projects VALUES(?,?,?,?)",
                           (workspace, copy_id, uuid4().hex, json.dumps(other, ensure_ascii=False)))
        rev = uuid4().hex
        db.execute("INSERT OR REPLACE INTO projects(workspace,id,rev,data) VALUES(?,?,?,?)",
                   (workspace, key, rev, data))
    return {"rev": rev, "copy": copy_id}


def serve_canvas_backup(handler, site, query):
    try:
        user = authenticate_canvas_token(handler.headers.get("Authorization"), site.build_auth_token).strip().lower()
        _require(user and user not in {"访客", "guest"}, "请登录后使用画布备份", 403)
        params = parse_qs(query)
        workspace = params.get("workspace", [""])[0]
        _require(workspace in ("canvas", "a_plus"))
        op = params.get("op", [""])[0]
        key = params.get("key", [""])[0]
        owner = hashlib.sha256(user.encode("utf-8")).hexdigest()
        folder = Path(handler.history_directory).parent / "画布备份" / owner
        files = folder / "media"
        files.mkdir(parents=True, exist_ok=True)
        post = handler.command == "POST"
        if op == "file":
            return (_upload if post else _download)(handler, _asset(files, key))
        if post:
            size = _length(handler, MAX_PROJECT)
            raw = handler.rfile.read(size)
            _require(len(raw) == size)
            body = json.loads(raw)
            _require(isinstance(body, dict))
            if op == "missing":
                keys = body.get("keys")
                _require(isinstance(keys, list) and len(keys) <= 20000)
                handler.send_json({"missing": [k for k in keys if not _asset(files, k).is_file()]})
                return
        with closing(sqlite3.connect(folder / "canvas.sqlite3", timeout=10)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS projects(workspace TEXT, id TEXT, rev TEXT NOT NULL, "
                       "data TEXT, PRIMARY KEY(workspace,id))")
            if not post and op == "index":
                rows = db.execute("SELECT id,rev,data IS NULL FROM projects WHERE workspace=? ORDER BY rowid DESC",
                                  (workspace,))
                result = {"owner": owner, "projects": [
                    {"id": k, "rev": rev, "deleted": bool(deleted)} for k, rev, deleted in rows]}
            elif not post and op == "project":
                row = db.execute("SELECT rev,data FROM projects WHERE workspace=? AND id=?", (workspace, key)).fetchone()
                _require(row and row[1], "该画布不存在或已删除", 404)
                result = {"rev": row[0], "project": json.loads(row[1])}
            elif post and op == "project":
                result = _save(db, files, workspace, body)
            else:
                raise CanvasRequestError("无效的备份操作")
        handler.send_json(result)
    except CanvasRequestError as exc:
        handler.send_json({"message": str(exc)}, status=exc.status)
    except (ValueError, TypeError, RecursionError):
        handler.send_json({"message": "画布数据格式无效"}, status=400)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return
    except (OSError, sqlite3.Error):
        handler.send_json({"message": "画布存储暂不可用，请稍后重试"}, status=503)
