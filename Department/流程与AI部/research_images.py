"""Private customer images. Paths and source file names never go to the browser."""

import re
import secrets
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from flask import send_file

from secret_settings import TUCHUANGAI_STORAGE_ROOT, env

from .research_workbench import Problem

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = "私域客户资产库V1_附件"
KINDS = {"portrait": "照片", "product": "产品图片"}
AVATAR_SCHEMA = ROOT / "migrations/20261230_research_user_avatars.sql"
AVATAR_LIMIT = 5 * 1024 * 1024


def storage_root():
    """Use the mounted library as a whole. Never mix a partial copy with local files."""
    storage = ROOT / TUCHUANGAI_STORAGE_ROOT
    if env("TC_CONTAINER_MODE") == "1" or (storage / DIRECTORY).exists():
        return storage
    # A Windows import may run outside Docker on the server hosting the volume.
    host_root = env("DOCKER_STORAGE_PATH")
    if host_root and (ROOT / host_root / DIRECTORY).exists():
        return ROOT / host_root
    return ROOT


def path_for(kind, image_id, extension):
    if (
        kind not in KINDS
        or not re.fullmatch(r"[a-f0-9]{64}", image_id)
        or extension not in ("jpg", "png", "bin")
    ):
        raise ValueError("无效的图片路径")
    return Path(DIRECTORY, KINDS[kind], image_id + "." + extension)


def indexed_path(root, item):
    """Reconstruct a safe path from the index before opening any private file."""
    extension = item["relative_path"].rsplit(".", 1)[-1]
    rel = path_for(item["image_kind"], item["id"], extension)
    path = root / rel
    if rel.as_posix() != item["relative_path"] or path.resolve() != path:
        raise ValueError("无效的图片路径")
    return path


def installed(db):
    # Allow deployments still running the original six-table schema.
    return db.one("SELECT OBJECT_ID(N'dbo.research_user_images',N'U') AS oid")["oid"] is not None


def avatars_installed(db):
    return db.one("SELECT OBJECT_ID(N'dbo.research_user_avatars',N'U') AS oid")["oid"] is not None


def prepare_avatar(file):
    """Decode a single still image before acquiring the profile write lock."""
    from PIL import Image, ImageOps

    blob = file.read(AVATAR_LIMIT + 1)
    if len(blob) > AVATAR_LIMIT:
        raise Problem("头像不能超过 5 MB", 413)
    try:
        with Image.open(BytesIO(blob), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 20_000_000:
                raise Problem("头像不能超过 2000 万像素")
            if getattr(image, "is_animated", False):
                raise Problem("请上传静态头像")
            image.thumbnail((640, 640))
            rgba = ImageOps.exif_transpose(image).convert("RGBA")
            clean = Image.new("RGB", rgba.size, "white")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise Problem("无法读取头像，请上传有效的 JPG、PNG 或 WebP 图片") from None


def save_avatar(db, who, uid, action, jpeg):
    # Called under the same profiles lock and transaction as the revision change.
    if not avatars_installed(db):
        db.run(AVATAR_SCHEMA.read_text(encoding="utf-8"))
    db.run("DELETE FROM dbo.research_user_avatars WHERE user_id=%s", uid)
    if action != "default":
        db.run(
            """INSERT dbo.research_user_avatars(user_id,image_id,image_cipher,updated_by)
               VALUES(%s,%s,%s,%s)""",
            uid, secrets.token_hex(32) if jpeg else None, db.seal(jpeg) if jpeg else None, who.uid,
        )


def current_avatar(db, uid, photos):
    if avatars_installed(db):
        row = db.one("SELECT image_id FROM dbo.research_user_avatars WHERE user_id=%s", uid)
        if row:
            return row["image_id"]
    return next((item["id"] for item in photos if item["kind"] == "portrait"), None)


def profile_images(db, who, uid):
    if not who.can_view_portraits or not installed(db):
        return []
    return db.all(
        """SELECT MIN(id) AS id, image_kind AS kind FROM dbo.research_user_images
           WHERE user_id=%s AND match_status='linked'
           AND (image_kind='portrait' OR %s=1)
           GROUP BY image_kind,file_sha256 ORDER BY image_kind DESC,MIN(id)""",
        uid,
        int(who.can_read_private),
    )


def _display_copy(path, edge, quality):
    from PIL import Image, ImageOps

    buffer = BytesIO()
    try:
        with Image.open(path, formats=["JPEG", "PNG"]) as image:
            image.thumbnail((edge, edge))
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.info.clear()
            clean.save(buffer, format="JPEG", quality=quality)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise Problem("图片文件不可用", 404) from None
    return buffer.getvalue()


@lru_cache(maxsize=256)
def _thumbnail(path, mtime_ns, size):
    # Only reuse the stripped display bytes, after checking the live grant and link.
    return _display_copy(path, 160, 85)


def serve(db, who, image_id, *, thumbnail=False):
    if not who.can_view_portraits:
        raise Problem("无权查看用户图片", 403)
    if not re.fullmatch(r"[a-f0-9]{64}", image_id):
        raise Problem("图片不存在", 404)
    if avatars_installed(db):
        avatar = db.one(
            """SELECT a.image_cipher FROM dbo.research_user_avatars a
               JOIN dbo.research_users u ON u.id=a.user_id
               WHERE a.image_id=%s AND u.merged_into IS NULL""",
            image_id,
        )
        if avatar:
            data = db.open(avatar["image_cipher"], raw=True)
            return _response(_display_copy(BytesIO(data), 160, 85) if thumbnail else data)
    if not installed(db):
        raise Problem("图片不存在", 404)
    item = db.one(
        """SELECT i.id,i.relative_path,i.image_kind FROM dbo.research_user_images i
           JOIN dbo.research_users u ON u.id=i.user_id WHERE i.id=%s
           AND i.match_status='linked' AND u.merged_into IS NULL
           AND (i.image_kind='portrait' OR %s=1)""",
        image_id,
        int(who.can_read_private),
    )
    if not item:
        raise Problem("图片不存在", 404)
    try:
        path = indexed_path(storage_root(), item)
    except (ValueError, OSError, RuntimeError):
        raise Problem("图片文件不可用", 404) from None
    if path.suffix not in (".jpg", ".png") or not path.is_file():
        raise Problem("图片文件不可用", 404)
    if thumbnail:
        try:
            stat = path.stat()
        except OSError:
            raise Problem("图片文件不可用", 404) from None
        data = _thumbnail(path, stat.st_mtime_ns, stat.st_size)
    else:
        data = _display_copy(path, 1400, 90)
    return _response(data)


def _response(data):
    response = send_file(BytesIO(data), mimetype="image/jpeg", conditional=False, etag=False)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response
