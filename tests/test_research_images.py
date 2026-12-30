"""Private image matching, permissions, repeat imports and profile merges."""

import os
import re
from io import BytesIO
from pathlib import Path
from shutil import copytree
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from flask import Flask, session
from PIL import Image
from test_research_workbench import isolated, people, wb
from test_research_agent import web_client  # noqa: F401

from Department.流程与AI部 import research_images as media
from docker.check_research_images import verify
from scripts import import_research_images as importer


@pytest.fixture(autouse=True)
def private_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "ROOT", tmp_path)
    monkeypatch.setattr(media, "TUCHUANGAI_STORAGE_ROOT", tmp_path / "data")
    monkeypatch.setenv("TC_CONTAINER_MODE", "0")
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_ACCESS", raising=False)
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_READ", raising=False)
    monkeypatch.delenv("DOCKER_STORAGE_PATH", raising=False)


def sample_archive(tmp_path):
    path = tmp_path / "images.zip"
    data = BytesIO()
    Image.new("RGB", (640, 320), "white").save(data, "PNG")
    with ZipFile(path, "w") as archive:
        archive.writestr("公域客户登记&画像/照片/sample_one.jpg", data.getvalue())
        archive.writestr("公域客户登记&画像/产品图片/other.png", b"broken")
    return path, {("portrait", importer.group_name("sample.one.jpg")): [2], ("product", "other.png"): [3]}


def test_archive_names_and_paths(tmp_path):
    path, refs = sample_archive(tmp_path)
    assert importer.group_name("sample_one(2).jpg", True) == importer.group_name("sample.one.jpg")
    with pytest.raises(ValueError):
        importer.extract(path, {}, True)
    records = importer.extract(path, refs, False)
    assert not (tmp_path / media.DIRECTORY).exists()
    assert importer.extract(path, refs, True) == records
    assert records[0]["relative_path"].endswith(".png")
    assert records[1]["match_status"] == "invalid_image"
    assert "sample" not in records[0]["relative_path"]
    target = tmp_path / records[0]["relative_path"]
    target.write_bytes(b"already here")
    with pytest.raises(ValueError):
        importer.extract(path, refs, True)
    assert target.read_bytes() == b"already here"


def test_host_and_container_use_the_same_relative_paths(tmp_path, monkeypatch):
    path, refs = sample_archive(tmp_path)
    records = importer.extract(path, refs, True)
    host = tmp_path / "tuchuangai"
    monkeypatch.setenv("DOCKER_STORAGE_PATH", str(host))
    assert media.storage_root() == tmp_path
    (host / media.DIRECTORY).mkdir(parents=True)
    assert media.storage_root() == host
    assert importer.extract(path, refs, True) == records
    relative = records[0]["relative_path"]
    assert (host / relative).read_bytes() == (tmp_path / relative).read_bytes()

    monkeypatch.setenv("TC_CONTAINER_MODE", "1")
    assert media.storage_root() == tmp_path / "data"
    assert not (media.storage_root() / relative).exists()
    assert importer.extract(path, refs, True) == records
    assert (media.storage_root() / relative).read_bytes() == (host / relative).read_bytes()


def test_storage_verification_is_read_only(tmp_path):
    path, refs = sample_archive(tmp_path)
    records = importer.extract(path, refs, True)
    assert verify(records) == {"ok": 2}
    target = tmp_path / records[0]["relative_path"]
    target.write_bytes(b"changed during copy")
    (tmp_path / records[1]["relative_path"]).unlink()
    invalid = dict(records[0], relative_path="../unrelated.jpg")
    assert verify([*records, invalid]) == {"mismatch": 1, "missing": 1, "unavailable": 1}
    assert target.read_bytes() == b"changed during copy"


def test_ambiguous_names_and_cross_platform_conflicts(monkeypatch):
    class Fixture:
        @staticmethod
        def token(value):
            return value

    known = {"instagram:sample": "a", "tiktok:sample": "b", "email:sample@example.org": "c"}
    monkeypatch.setattr(importer, "index", lambda _: known)
    contacts = {
        2: {"C": "sample"},
        3: {"D": "sample"},
        4: {"C": "sample", "D": "sample"},
        5: {"F": "sample@example.org"},
    }
    records = [
        {
            "source_rows": rows,
            "image_kind": "portrait",
            "match_status": "unmatched",
            "file_sha256": digest,
            "user_id": None,
        }
        for rows, digest in (("[2,3]", "x"), ("[4]", "y"), ("[5]", "z"), ("[2]", "a"), ("[3]", "a"))
    ]
    importer.link(Fixture(), records, contacts)
    assert [r["match_status"] for r in records] == [
        "duplicate_name",
        "account_conflict",
        "unmatched",
        "shared_photo",
        "shared_photo",
    ]
    assert all(r["user_id"] is None for r in records)


def test_local_portrait_preview_is_opt_in_and_loopback_only(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "unit-test"
    app.config["LOCAL_SUPERADMIN_LOOPBACK_BOUND"] = True
    monkeypatch.setenv("TC_LOCAL_SUPERADMIN", "1")
    monkeypatch.delenv("RESEARCH_LOCAL_PORTRAIT_PREVIEW", raising=False)
    monkeypatch.setattr(wb.permission_manager, "_permission_context", lambda _: {"user_departments": []})
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        session["feishu_user_id"] = "dev_admin_user_001"
        assert not wb.actor().can_view_portraits
        monkeypatch.setenv("RESEARCH_LOCAL_PORTRAIT_PREVIEW", "1")
        assert wb.actor().can_view_portraits and not wb.actor().operator
        monkeypatch.setenv("TC_CONTAINER_MODE", "1")
        assert not wb.actor().can_view_portraits
        monkeypatch.setenv("TC_CONTAINER_MODE", "0")
        session["permission_debug_user_open_id"] = "qa"
        assert not wb.actor().can_view_portraits
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "192.0.2.1"}):
        session["feishu_user_id"] = "dev_admin_user_001"
        assert not wb.actor().can_view_portraits


@pytest.mark.parametrize("variant", ["local", "disabled", "container", "remote", "forwarded", "debug", "member"])
def test_private_read_never_follows_a_preview_or_forwarded_request(monkeypatch, variant):
    app = Flask(__name__)
    app.secret_key = "unit-test"
    app.config["LOCAL_SUPERADMIN_LOOPBACK_BOUND"] = True
    monkeypatch.setenv("TC_LOCAL_SUPERADMIN", "1")
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_READ", "0" if variant == "disabled" else "1")
    monkeypatch.setenv("TC_CONTAINER_MODE", "1" if variant == "container" else "0")
    monkeypatch.delenv("RESEARCH_LOCAL_PORTRAIT_PREVIEW", raising=False)
    monkeypatch.setattr(wb.permission_manager, "_permission_context", lambda _: {"user_departments": []})
    with app.test_request_context(
        "/",
        environ_base={"REMOTE_ADDR": "192.0.2.1" if variant == "remote" else "127.0.0.1"},
        headers={"X-Forwarded-For": "192.0.2.1"} if variant == "forwarded" else {},
    ):
        session["feishu_user_id"] = "member" if variant == "member" else "dev_admin_user_001"
        if variant == "debug":
            session["permission_debug_user_open_id"] = "other"
        who = wb.actor()
        assert who.can_read_private == (variant == "local")
        assert who.can_view_portraits == (variant == "local")
        assert not who.operator
        assert not wb.Actor("member", {"品牌中心": "qa"}).can_read_private
        monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "1")
        assert wb.actor().operator == (variant in ("local", "disabled"))
        assert bool(wb.actor().submit_departments) == (variant in ("local", "disabled"))
        assert wb.actor().can_read_private == (variant in ("local", "disabled"))


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
def test_private_image_sql_and_merge(tmp_path, monkeypatch):
    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    path, refs = sample_archive(tmp_path)
    images = importer.extract(path, refs, True)
    owner = wb.Actor("operator", {wb.TEAM: "qa"})
    reader = wb.Actor("viewer", {"品牌中心": "qa"})
    sql = (Path(__file__).resolve().parents[1] / "migrations/20261222_research_user_images.sql").read_text(
        encoding="utf-8"
    )
    ddl = sql[sql.index("CREATE TABLE") : sql.index("CREATE INDEX")]
    with isolated() as factory, factory() as db, patch.object(media, "installed", return_value=True):
        db.run(re.sub(r" REFERENCES dbo\.research_users\(id\)", "", ddl))
        source = people.save_user(db, owner, {"fields": {"C": "sample", "H": "测试地区"}})["id"]
        target = people.save_user(db, owner, {"fields": {"D": "sample", "H": "测试地区"}})["id"]
        db.run("UPDATE dbo.research_users SET updated_at=DATEADD(day,-1,SYSUTCDATETIME()) WHERE id=%s", source)
        importer.link(db, images, {2: {"C": "sample"}, 3: {"D": "sample"}})
        assert importer.insert(db, images) == 2
        assert importer.insert(db, images) == 0
        assert "images" not in people.detail(db, reader, source)
        assert people.detail(db, wb.Actor("ai", {wb.AI: "qa"}), source) == people.detail(db, owner, source)
        assert people.detail(db, owner, source)["images"] == [{"id": images[0]["id"], "kind": "portrait"}]
        monkeypatch.setenv("RESEARCH_LOCAL_PORTRAIT_PREVIEW", "1")
        local = wb.Actor("dev_admin_user_001", {}, admin=True)
        detail = people.detail(db, local, source)
        assert detail["images"] == [{"id": images[0]["id"], "kind": "portrait"}]
        assert "C" not in detail["fields"] and not {"history", "accounts", "revision"}.intersection(detail)
        assert all(
            "has_portrait" not in r and "portrait_id" not in r for r in people.people(db, reader, {})["rows"]
        )
        cache = people.DirectoryCache()
        rows = people.people(db, local, {}, cache=cache)["rows"]
        assert [r["id"] for r in rows] == [source, target]
        assert [r["id"] for r in people.people(db, reader, {})["rows"]] == [target, source]
        for offset, expected in enumerate([source, target]):
            page = people.people(db, local, {"filters": {"H": "测试地区"}, "size": 1, "offset": offset})
            assert page["total"] == 2 and page["rows"][0]["id"] == expected
        assert [(r["id"], r["portrait_id"]) for r in rows if r.get("has_portrait")] == [
            (source, detail["images"][0]["id"])
        ]
        db.run("UPDATE dbo.research_user_images SET user_id=%s WHERE id=%s", target, images[0]["id"])
        reassigned = people.people(db, local, {}, cache=cache)["rows"]
        assert reassigned[0]["id"] == target and "portrait_id" not in reassigned[1]
        db.run("UPDATE dbo.research_user_images SET user_id=%s WHERE id=%s", source, images[0]["id"])
        with Flask(__name__).test_request_context("/"):
            assert media.serve(db, local, images[0]["id"]).mimetype == "image/jpeg"
            thumb = media.serve(db, local, images[0]["id"], thumbnail=True)
            assert Image.open(BytesIO(b"".join(thumb.response))).size == (160, 80)
            with patch.object(media, "_display_copy", side_effect=AssertionError("should reuse thumbnail")):
                assert media.serve(db, local, images[0]["id"], thumbnail=True).mimetype == "image/jpeg"
            with pytest.raises(wb.Problem) as locked:
                media.serve(db, reader, images[0]["id"], thumbnail=True)
            assert locked.value.status == 403
            with pytest.raises(wb.Problem) as forbidden:
                media.serve(db, reader, images[0]["id"])
            assert forbidden.value.status == 403
            with pytest.raises(wb.Problem):
                media.serve(db, owner, images[1]["id"])
            # Copying the indexed folder to the mount requires no DB updates.
            monkeypatch.setenv("TC_CONTAINER_MODE", "1")
            with pytest.raises(wb.Problem) as denied:
                media.serve(db, local, images[0]["id"])
            assert denied.value.status == 403
            with pytest.raises(wb.Problem) as missing:
                media.serve(db, owner, images[0]["id"])
            assert missing.value.status == 404
            copytree(tmp_path / media.DIRECTORY, media.storage_root() / media.DIRECTORY)
            data = b"".join(media.serve(db, owner, images[0]["id"]).response)
            assert Image.open(BytesIO(data)).size == (640, 320)
        people.merge(db, owner, {"id": target, "source": source, "revision": 1, "other_revision": 1})
        assert people.people(db, local, {}, cache=cache)["total"] == 1
        assert len(media.profile_images(db, owner, target)) == 1
        assert not media.profile_images(db, owner, source)
        monkeypatch.setenv("TC_CONTAINER_MODE", "0")
        product_path = media.path_for("product", "a" * 64, "png")
        root = media.storage_root()
        (root / product_path).write_bytes((root / images[0]["relative_path"]).read_bytes())
        product = dict(
            images[0],
            id="a" * 64,
            image_kind="product",
            relative_path=product_path.as_posix(),
            user_id=target,
            archive_entry=3,
        )
        assert importer.insert(db, [product]) == 1
        assert len(media.profile_images(db, owner, target)) == 2
        assert media.profile_images(db, local, target) == detail["images"]
        assert people.people(db, owner, {})["rows"][0]["portrait_id"] == images[0]["id"]
        with Flask(__name__).test_request_context("/"):
            with pytest.raises(wb.Problem) as hidden:
                media.serve(db, local, product["id"])
            assert hidden.value.status == 404
            assert media.serve(db, owner, product["id"]).mimetype == "image/jpeg"
            monkeypatch.setenv("RESEARCH_LOCAL_FULL_READ", "1")
            assert media.serve(db, local, product["id"]).mimetype == "image/jpeg"
            assert people.detail(db, local, target) == people.detail(db, owner, target)
        # Manual choices override the imported portrait, without changing the gallery.
        original = people.detail(db, owner, target)
        revision = original["revision"]
        manual = media.prepare_avatar(photo())
        for action in ("upload", "remove", "default"):
            people.save_user(db, owner, {"id": target, "fields": {}, "revision": revision, "avatar_action": action},
                             avatar=manual if action == "upload" else None)
            revision += 1
            detail = people.detail(db, owner, target)
            listed = people.people(db, owner, {}, cache=cache)["rows"][0]
            assert listed.get("portrait_id") == detail["portrait_id"]
            assert detail["images"] == original["images"]
            if action == "upload":
                assert detail["portrait_id"] and detail["portrait_id"] != images[0]["id"]
            elif action == "remove":
                assert detail["portrait_id"] is None
            else:
                assert detail["portrait_id"] == images[0]["id"]


def photo(color="red"):
    buffer = BytesIO()
    Image.new("RGB", (800, 400), color).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def test_avatar_decode_and_limits():
    image = Image.open(BytesIO(media.prepare_avatar(photo())))
    assert image.format == "JPEG" and image.size == (640, 320) and not image.getexif()
    for data in (b"", b"<svg />", b"a" * (media.AVATAR_LIMIT + 1)):
        with pytest.raises(wb.Problem):
            media.prepare_avatar(BytesIO(data))


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
def test_avatar_save_and_permissions(web_client, monkeypatch):
    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    app = web_client.application
    prefix = "/api/ai/user-research/workbench/"
    headers = {"X-Research-CSRF": web_client.csrf_token}
    names = [wb.TEAM]
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": names}

    def upload(blob, **data):
        return web_client.post(prefix + "save", headers=headers, data={
            "avatar_action": "upload", "avatar": (blob, "picture.png"), "fields": "{}", **data,
        })

    def detail():
        return web_client.get(prefix + "person", query_string={"id": uid}).get_json()

    def directory():
        return web_client.post(prefix + "people", headers=headers, json={}).get_json()["rows"][0]

    with isolated() as factory, patch.object(wb.permission_manager, "check_user_permission", return_value=(True, "qa")):
        app.extensions["research_workbench_db"] = factory
        assert upload(photo()).status_code == 400
        created = upload(photo(), fields='{"H":"测试地区"}')
        assert created.status_code == 200, created.get_json()
        uid = created.get_json()["id"]
        first = detail()["portrait_id"]
        assert directory()["portrait_id"] == first
        image_url = prefix + "image?id=" + first
        thumb = web_client.get(image_url + "&size=thumb")
        assert "no-store" in thumb.headers["Cache-Control"]
        assert Image.open(BytesIO(thumb.data)).size == (160, 80)
        with factory() as db:
            row = db.one("SELECT image_cipher FROM dbo.research_user_avatars WHERE user_id=%s", uid)
            assert bytes(row["image_cipher"]) != web_client.get(image_url).data
        assert upload(BytesIO(b"bad"), id=uid, revision=1, fields='{"H":"未保存"}').status_code == 400
        assert upload(photo(), id=uid, revision=0).status_code == 409
        assert detail()["revision"] == 1 and detail()["fields"]["H"] == "测试地区"
        names[:] = ["品牌中心"]
        assert upload(photo(), id=uid, revision=1).status_code == 403
        assert web_client.get(image_url).status_code == 403
        assert "portrait_id" not in directory()
        names[:] = [wb.TEAM]
        assert upload(photo("blue"), id=uid, revision=1).status_code == 200
        second = detail()["portrait_id"]
        assert first != second == directory()["portrait_id"]
        assert web_client.get(image_url).status_code == 404
        assert web_client.post(prefix + "save", headers=headers, json={
            "id": uid, "revision": 2, "fields": {}, "avatar_action": "remove",
        }).status_code == 200
        assert detail()["portrait_id"] is None and "portrait_id" not in directory()
        assert web_client.get(prefix + "image?id=" + second).status_code == 404
