"""Read-only check of the mounted research library. Print counts only."""

import hashlib
import sys
from collections import Counter
from pathlib import Path

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Department.流程与AI部 import research_images as media
from Department.流程与AI部.research_workbench import transaction


def verify(rows):
    root = media.storage_root()
    counts = Counter()
    for row in rows:
        try:
            path = media.indexed_path(root, row)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            counts["ok" if digest == row["file_sha256"] else "mismatch"] += 1
        except FileNotFoundError:
            counts["missing"] += 1
        except (ValueError, OSError, RuntimeError):
            counts["unavailable"] += 1
    return counts


def main():
    with Flask(__name__).app_context(), transaction() as db:
        if not media.installed(db):
            print("未找到用户图片索引表")
            return 1
        rows = db.all("SELECT id,image_kind,relative_path,file_sha256 FROM dbo.research_user_images")
    counts = verify(rows)
    print(
        f"索引 {len(rows)}，一致 {counts['ok']}，缺失 {counts['missing']}，"
        f"内容不符 {counts['mismatch']}，路径异常或不可读 {counts['unavailable']}"
    )
    return 0 if rows and counts["ok"] == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
