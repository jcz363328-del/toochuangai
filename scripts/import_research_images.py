"""Reconcile an exported Feishu workbook and its ZIP. Default is a read-only preview."""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from flask import Flask
from PIL import Image
from werkzeug.datastructures import FileStorage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Department.流程与AI部 import research_images as media
from Department.流程与AI部.research_people import identities, index, read_rows
from Department.流程与AI部.research_workbench import transaction

CONTACTS = {"C": "Ins账号", "D": "TK账号", "E": "WhatsApp账号", "F": "客户邮箱"}


def group_name(filename, exported=False):
    # Feishu changes periods inside the stem to underscores, then numbers colliding ZIP names.
    base, extension = filename.rsplit(".", 1)
    if exported:
        base = re.sub(r"\([0-9]+\)$", "", base)
    return base.replace(".", "_") + "." + extension


def source_table(path):
    with path.open("rb") as book:
        _, headers, rows = read_rows(FileStorage(book, filename=path.name))
    if not {*CONTACTS.values(), *media.KINDS.values()} <= set(headers):
        raise ValueError("缺少图片或账号列")
    refs = defaultdict(list)
    contacts = {}
    for line, data in rows:
        contacts[line] = {k: data.get(title, "") for k, title in CONTACTS.items()}
        for kind, title in media.KINDS.items():
            for name in data.get(title, "").split(","):
                if name.strip():
                    refs[kind, group_name(name.strip())].append(line)
    return refs, contacts


def image_extension(data):
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as im:
            if im.width * im.height > 50000000:
                return "bin"
            im.load()
            return "png" if im.format == "PNG" else "jpg"
    except (OSError, ValueError, Image.DecompressionBombError):
        return "bin"


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(path, refs, write):
    source = file_digest(path)
    root = media.storage_root()
    by_title = {v: k for k, v in media.KINDS.items()}
    with ZipFile(path) as archive:
        plan = {}
        for pos, entry in enumerate(archive.infolist(), 1):
            if entry.is_dir():
                continue
            parts = PurePosixPath(entry.filename).parts
            if (
                len(parts) != 3
                or parts[0] != "公域客户登记&画像"
                or parts[1] not in by_title
                or entry.file_size > 32 * 1024**2
                or entry.flag_bits & 1
            ):
                raise ValueError(f"附件包第 {pos} 项不符合预期")
            plan[pos] = (entry, (by_title[parts[1]], group_name(parts[2], exported=True)))
        if Counter(k for _, k in plan.values()) != Counter({k: len(v) for k, v in refs.items()}):
            raise ValueError("压缩包与表格中的附件名称或数量不一致")
        if sum(item.file_size for item, _ in plan.values()) > 4 * 1024**3:
            raise ValueError("附件总量超过限制")
        records = []
        for pos, (entry, key) in plan.items():
            data = archive.read(entry)
            digest = hashlib.sha256(data).hexdigest()
            image_id = hashlib.sha256(f"{source}:{pos}".encode()).hexdigest()
            ext = image_extension(data)
            rel = media.path_for(key[0], image_id, ext)
            target = root / rel
            if write:
                if target.resolve() != target:
                    raise ValueError("图片目录不可使用软链接或目录联接")
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    with target.open("xb") as output:
                        output.write(data)
                if file_digest(target) != digest:
                    raise ValueError(f"第 {pos} 个文件校验未通过，不覆盖已有内容")
            records.append(
                {
                    "id": image_id,
                    "image_kind": key[0],
                    "relative_path": rel.as_posix(),
                    "file_sha256": digest,
                    "source_sha256": source,
                    "archive_entry": pos,
                    "source_rows": json.dumps(sorted(set(refs[key]))),
                    "user_id": None,
                    "match_status": "invalid_image" if ext == "bin" else "unmatched",
                }
            )
    return records


def match_row(db, accounts, known):
    keys, _ = identities(db, accounts)
    hits = {known[k] for k in keys if k in known}
    if len(hits) > 1:
        return None, "account_conflict"
    # Additional contact methods can veto a match, never establish a portrait by themselves.
    if not any(k in known and platform in ("instagram", "tiktok") for k, (platform, _) in keys.items()):
        return None, "unmatched"
    return hits.pop(), "linked"


def link(db, records, contacts):
    known = index(db)
    matches = {n: match_row(db, contact, known) for n, contact in contacts.items()}
    if not any(uid for uid, _ in matches.values()):
        raise ValueError("没有可匹配的档案，请核对目标库与用研密钥")
    owners = defaultdict(set)
    for item in records:
        if item["match_status"] == "invalid_image":
            continue
        candidates = {matches[n] for n in json.loads(item["source_rows"])}
        if len(candidates) != 1:
            item["match_status"] = "duplicate_name"
            continue
        uid, status = candidates.pop()
        item.update(user_id=uid, match_status=status)
        if uid and item["image_kind"] == "portrait":
            owners[item["file_sha256"]].add(uid)
    for item in records:
        if item["user_id"] and item["image_kind"] == "portrait" and len(owners[item["file_sha256"]]) > 1:
            item.update(user_id=None, match_status="shared_photo")


def insert(db, records):
    if not media.installed(db):
        raise ValueError("请先执行迁移 20261222_research_user_images.sql")
    existing = {
        r["id"]: r
        for r in db.all(
            "SELECT id,file_sha256,relative_path,source_rows FROM dbo.research_user_images WHERE source_sha256=%s",
            records[0]["source_sha256"],
        )
    }
    for item in records:
        old = existing.get(item["id"])
        if old and any(old[k] != item[k] for k in old):
            raise ValueError("当前工作表或文件与已登记的批次不一致")
    fresh = [r for r in records if r["id"] not in existing]
    columns = (
        "id",
        "image_kind",
        "relative_path",
        "file_sha256",
        "source_sha256",
        "archive_entry",
        "source_rows",
        "user_id",
        "match_status",
    )
    for start in range(0, len(fresh), 80):
        batch = fresh[start : start + 80]
        values = ",".join(["(" + ",".join(["%s"] * len(columns)) + ")"] * len(batch))
        db.run(
            "INSERT dbo.research_user_images (" + ",".join(columns) + ") VALUES " + values,
            *(item[k] for item in batch for k in columns),
        )
    return len(fresh)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    refs, contacts = source_table(args.workbook)
    records = extract(args.archive, refs, args.apply)
    with Flask(__name__).app_context(), transaction() as db:
        if args.apply:
            db.lock("profiles")
        link(db, records, contacts)
        if args.apply:
            print("新增图片记录", insert(db, records))
    for kind, title in media.KINDS.items():
        group = [r for r in records if r["image_kind"] == kind]
        print(
            title,
            len(group),
            "关联档案",
            len({r["user_id"] for r in group if r["user_id"]}),
            dict(Counter(r["match_status"] for r in group)),
        )


if __name__ == "__main__":
    main()
