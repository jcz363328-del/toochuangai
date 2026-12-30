"""Opt-in SQL integration uses connection-local #tables; no business rows are touched."""

import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import pytds
import pytest
from cryptography.fernet import Fernet
from test_research_agent import web_client  # noqa: F401

from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部 import research_people as people
from Department.流程与AI部 import research_workbench as wb
from Department.流程与AI部.research_studies import change_project
from secret_settings import sql_server_config

SQL = (Path(__file__).resolve().parents[1] / "migrations/20261219_research_workbench.sql").read_text(
    encoding="utf-8"
)
NOTICE_SQL = (Path(__file__).resolve().parents[1] / "migrations/20261229_research_notice_receipts.sql").read_text(encoding="utf8")
TABLES = re.findall(r"CREATE TABLE dbo\.(research_\w+) \(\n(.*?)\n  \);", SQL + NOTICE_SQL, re.DOTALL)


def test_schema_documented():
    assert len(TABLES) == 7
    total = 0
    for name, body in TABLES:
        if name == "research_notice_receipts":
            assert NOTICE_SQL.count("N'MS_Description'") == 4
            continue
        fields = re.findall(r"^    (\w+) ", body, re.MULTILINE)
        descriptions = re.findall(r"\(N'" + name + r"',N'([^']*)',N'([^']+)'\)", SQL)
        assert {k for k, v in descriptions if len(v) >= 8} == set(fields) | {""}
        total += len(fields)
    assert total == 73


@pytest.mark.parametrize("mode,code", [
    ("empty", "RESEARCH_KEY_MISSING"), ("format", "RESEARCH_KEY_INVALID"),
    ("quoted", "RESEARCH_KEY_INVALID"), ("mismatch", "RESEARCH_DECRYPT_FAILED"),
])
def test_people_reports_deployment_error_without_data(web_client, monkeypatch, caplog, mode, code):
    key = Fernet.generate_key()
    active = {"empty": b"", "format": b"malformed", "quoted": b'"' + key + b'"',
              "mismatch": Fernet.generate_key()}[mode]
    payload = Fernet(key).encrypt(b'{"value":"private-example"}')
    db = wb.DB(None, active)
    db.all = lambda *args: [{"profile_cipher": payload}]
    db.one = lambda *args: {"stamp": b"1"}
    monkeypatch.setattr(people, "dictionary", lambda _: {})
    monkeypatch.setattr(people.research_images, "installed", lambda _: False)
    monkeypatch.setattr(people.research_images, "avatars_installed", lambda _: False)

    @contextmanager
    def factory():
        yield db

    web_client.application.extensions["research_workbench_db"] = factory
    with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")):
        response = web_client.post("/api/ai/user-research/workbench/people", json={},
                                   headers={"X-Research-CSRF": web_client.csrf_token})
    assert response.status_code == 503 and response.json["code"] == code
    assert f"Workbench people unavailable ({code})" in caplog.text
    output = response.get_data(as_text=True) + caplog.text
    assert not any(s in output for s in [key.decode(), payload.decode(), "private-example", "文件格式"])
    assert not active or active.decode() not in output


def test_read_only_deployment_check(capsys):
    from docker.check_research_users import check

    key = Fernet.generate_key()
    row = {"profile_cipher": Fernet(key).encrypt(b'{"value":"private-example"}')}
    other = {"profile_cipher": Fernet(Fernet.generate_key()).encrypt(b'{}')}
    for rows, status in (([row], 0), ([], 3), ([other], 4), ([row, other], 5)):
        cursor = Mock()
        cursor.fetchmany.side_effect = [rows, []]
        assert check(wb.DB(cursor, key)) == status
        assert cursor.execute.call_count == 1
        assert cursor.execute.call_args.args[0].startswith("SELECT profile_cipher")
    for invalid in (b"", b"bad", b'"' + key + b'"'):
        assert check(wb.DB(None, invalid)) == 2
    output = capsys.readouterr().out
    assert not any(s in output for s in [key.decode(), row["profile_cipher"].decode(), "private-example"])


def test_source_and_field_scope():
    f = {
        "B": [{"v": "private", "d": ""}],
        "V": [{"v": "old", "d": "品牌中心"}, {"v": "new", "d": "彩妆品类事业部"}],
    }
    tags = {"B": {"is_private": True}, "V": {"is_private": False}}
    assert people.visible(f, wb.Actor("a", {wb.AI: 1}), tags) == {"V": "new", "B": "private"}
    assert people.visible(f, wb.Actor("b", {"品牌中心": 1}), tags) == {"V": "new"}
    assert people.visible(f, wb.Actor("u", {"睫毛品类事业部": 1}), tags) == {"V": "old"}
    assert people.account("D", "https://www.tiktok.com/@Sample") == "sample"
    assert people.account("C", "https://www.tiktok.com/@Sample") == ""
    assert people.account("F", "not an email") == ""


def test_private_columns_are_personal_and_read_only(web_client, monkeypatch):
    from flask import session

    app = web_client.application
    app.extensions["research_access_identity"] = lambda uid: {"department_names": ["睫毛品类事业部"]}
    key = wb.PRIVATE_COLUMNS_PERMISSION
    grants = {"ou_reader": {key: {"is_allowed": True}}}
    manager = wb.permission_manager
    monkeypatch.setattr(manager, "is_permission_enabled", lambda k: k == key)
    monkeypatch.setattr(manager, "get_user_permission_overrides", lambda uid: grants.get(uid, {}))
    tags = {"B": {"is_private": True}, "H": {"is_private": False}}
    data = {"B": [{"v": "demo", "d": ""}, {"v": "restricted", "d": "彩妆品类事业部"}],
            "H": [{"v": "demo@example.com", "d": ""}]}
    db = wb.DB(None, Fernet.generate_key())
    with app.test_request_context("/"):
        session.update(feishu_user_id="ou_reader", feishu_user_name="同名")
        reader = wb.actor()
        assert reader.can_read_private_columns and not reader.can_read_private
        assert people.visible(data, reader, tags) == {"B": "demo"}
        assert not reader.can_manage_library and not reader.can_view_portraits
        assert not reader.can_add_tags and not reader.can_import_users and not reader.operator
        assert not reader.full and not reader.sees("彩妆品类事业部")
        scope = people.directory_scope(db, reader, tags)
        session["permission_debug_user_open_id"] = "ou_reader"
        assert not wb.actor().can_read_private_columns
        session.pop("permission_debug_user_open_id")
        session["feishu_user_id"] = "ou_peer"
        assert not wb.actor().can_read_private_columns
        session["feishu_user_id"] = "ou_reader"
        grants["ou_reader"][key]["is_allowed"] = False
        revoked = wb.actor()
        assert not revoked.can_read_private_columns and people.visible(data, revoked, tags) == {}
        assert people.directory_scope(db, revoked, tags) != scope
        grants["ou_reader"][key]["is_allowed"] = True
        monkeypatch.setattr(manager, "is_permission_enabled", lambda k: False)
        assert not wb.actor().can_read_private_columns


@pytest.mark.parametrize("name", [wb.AI, "AI部"])
def test_workbench_admin_uses_verified_department_not_preview_or_session(web_client, monkeypatch, name):
    from flask import session

    monkeypatch.setenv("RESEARCH_OPERATOR_IDS", "permitted-user-team-member")
    app = web_client.application
    app.extensions.pop("research_access_identity", None)
    row = {"name": name, "department_id": "test", "status": "active"}
    monkeypatch.setattr(wb.permission_manager, "_permission_context", lambda uid: {"user_departments": [row]})
    with app.test_request_context("/"):
        session["feishu_user_id"] = "member"
        admin = wb.actor()
        assert admin.workbench_admin and admin.full and admin.operator
        assert admin.can_add_tags and admin.can_import_users and admin.can_view_portraits and admin.can_read_private
        assert not wb.Actor("member", {wb.TEAM: "qa"}).operator
        assert wb.Actor("permitted-user-team-member", {wb.TEAM: "qa"}).operator
        for key, value in (("permission_debug_user_open_id", "another"), ("permission_debug_departments", [wb.AI])):
            session[key] = value
            assert not wb.actor().operator and not wb.actor().can_read_private
            session.pop(key)
        for source in ("session_fallback", "local_dev_session"):
            row["source"] = source
            assert not wb.actor().operator
        row.update(status="unmapped", source="api")
        assert not wb.actor().operator


def test_directory_filters_visible_profiles_before_pagination(monkeypatch):
    tags = {k: {"is_private": k == "B"} for k in ("B", "H", "V", "BQ", "BT")}
    who = wb.Actor("viewer", {"睫毛品类事业部": 1})
    hidden = "彩妆品类事业部"
    source = [
        {"B": "private", "H": "地区一", "V": "自然；浓密；自然", "BQ": "甲；乙", "BT": "潜在用户"},
        {"H": "地区一", "BQ": "甲乙", "BT": "潜在用户"},
        {"H": "地区二", "BQ": "甲", "BT": "待确认"},
        {"B": "private"},
    ]

    class Fixture:
        def all(self, _):
            return [{"id": str(i), "profile_cipher": i} for i in range(len(source))]

        def open(self, i):
            profile = {k: [{"d": "", "v": v}] for k, v in source[i].items()}
            profile.setdefault("V", []).append({"d": hidden, "v": "受限风格"})
            return profile

    db = Fixture()
    monkeypatch.setattr(people, "dictionary", lambda _: tags)
    result = people.people(db, who, {"size": 1, "offset": 1})
    assert result["summary"] == {"all": 3, "brand": 3, "region": 3, "preference": 1}
    assert result["total"] == 3 and [r["id"] for r in result["rows"]] == ["1"]
    assert result["facets"]["BT"] == [("潜在用户", 2), ("待确认", 1)]
    assert dict(result["facets"]["V"]) == {"自然": 1, "浓密": 1}
    dashboard = result["dashboard"]
    assert dashboard["summary"] == result["summary"]
    assert dashboard["dimensions"]["BT"]["values"] == result["facets"]["BT"]
    assert dashboard["dimensions"]["V"]["recorded"] == 1
    assert dashboard["dimensions"]["V"]["multiple"] and not dashboard["dimensions"]["H"]["multiple"]
    assert dashboard["dimensions"]["V"]["values"] == result["facets"]["V"]
    assert "B" not in dashboard["dimensions"]
    result = people.people(db, who, {"filters": {"BQ": "甲", "BT": "潜在用户", "H": "地区一"}})
    assert result["total"] == 1 and result["rows"][0]["id"] == "0"
    assert result["dashboard"]["summary"] == {"all": 1, "brand": 1, "region": 1, "preference": 1}
    assert result["dashboard"]["dimensions"]["BT"]["values"] == [("潜在用户", 1)]
    assert result["dashboard"]["dimensions"]["BQ"]["values"] == [("乙", 1), ("甲", 1)]
    assert result["facets"]["H"] == [("地区一", 2), ("地区二", 1)]
    assert "private" not in str(result) and "受限风格" not in str(result)
    missing = people.people(db, who, {"missing": ["V"], "q": "地区一", "columns": []})
    assert [row["id"] for row in missing["rows"]] == ["1"]
    assert missing["dashboard"]["dimensions"]["V"] == {
        "recorded": 0, "distinct": 0, "multiple": False, "values": [],
    }
    assert missing["dashboard"]["summary"]["preference"] == 0
    assert people.people(db, who, {"coverage": "preference", "filters": {"V": "自然"}})["total"] == 1
    assert people.people(db, who, {"code": "BQ", "value": "甲", "q": "地区一"})["total"] == 2
    for invalid in (
        {"filters": {"B": "private"}}, {"filters": []}, {"size": 61}, {"coverage": "other"},
        {"missing": ["B"]}, {"missing": "H"}, {"missing": ["H"], "filters": {"H": "地区一"}},
    ):
        with pytest.raises(wb.Problem):
            people.people(db, who, invalid)
    source.extend({"H": f"地区{i}", "V": "未填写"} for i in range(10))
    result = people.people(db, who, {"size": 1, "missing": ["V"]})
    region = result["dashboard"]["dimensions"]["H"]
    assert region["recorded"] == region["distinct"] == 12
    assert len(region["values"]) == 6 and len(result["facets"]["H"]) == 12
    last = result["facets"]["H"][-1][0]
    narrowed = people.people(db, who, {"filters": {"H": last}})
    assert narrowed["dashboard"]["dimensions"]["H"]["values"] == [(last, 1)]


def test_directory_prioritizes_portraits_and_complete_visible_fields_before_paging(monkeypatch):
    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    monkeypatch.setattr(people.research_images, "installed", lambda _: True)
    monkeypatch.setattr(people.research_images, "avatars_installed", lambda _: False)
    tags = {k: {"is_private": k in ("B", "N")} for k in ("B", "M", "N", "O", "G", "H", "BQ")}
    monkeypatch.setattr(people, "dictionary", lambda _: tags)
    full = {"M": "25–34", "N": "自报样例", "O": "测试色号", "G": "测试职业", "H": "测试地区", "BQ": "甲"}
    # Simulate SQL's most-recent-first order. One group spans multiple pages.
    source = [
        ("no-photo", False, full),
        ("sparse", True, {"H": "测试地区", "B": "昵称", "BQ": "甲"}),
        ("placeholder", True, {**full, "G": " 待确认 "}),
        ("four", True, {**full, "N": ""}),
        ("complete", True, full),
        ("other-brand", True, {**full, "BQ": "乙"}),
        ("older", True, full),
        ("empty", False, {"H": "测试地区", "BQ": "甲"}),
    ]

    class Fixture:
        def all(self, sql):
            if "research_user_accounts" in sql:
                return []
            return [
                {"id": uid, "profile_cipher": fields, "portrait_id": uid if image and "portrait_id" in sql else None}
                for uid, image, fields in source
            ]

        def token(self, value):
            return value

        def open(self, fields):
            return {k: [{"v": v, "d": ""}] for k, v in fields.items()}

    db = Fixture()
    owner = wb.Actor("owner", {wb.TEAM: "qa"})
    expected = ["complete", "other-brand", "older", "placeholder", "four", "sparse", "no-photo", "empty"]
    for offset in range(0, len(source) + 1, 2):
        page = people.people(db, owner, {"size": 2, "offset": offset})
        assert [r["id"] for r in page["rows"]] == expected[offset : offset + 2]
        assert page["total"] == page["summary"]["all"] == len(source)
    filtered = people.people(db, owner, {"filters": {"BQ": "甲"}, "q": "测试地区", "size": 2})
    assert [r["id"] for r in filtered["rows"]] == ["complete", "older"]
    assert filtered["total"] == len(source) - 1
    dims = filtered["dashboard"]["dimensions"]
    assert dims["N"]["recorded"] == 4 and dims["G"]["recorded"] == 4
    assert dims["G"]["values"] == [("测试职业", 4)]
    assert people.people(db, owner, {"filters": {"N": "自报样例"}, "missing": ["G"]})["total"] == 1
    reader = wb.Actor("reader", {"品牌中心": "qa"})
    result = people.people(db, reader, {})
    assert "N" not in result["dashboard"]["dimensions"] and "自报样例" not in str(result)
    for query in ({"filters": {"N": "自报样例"}}, {"missing": ["N"]}):
        with pytest.raises(wb.Problem):
            people.people(db, reader, query)
    rows = result["rows"]
    assert [r["id"] for r in rows[:3]] == ["no-photo", "four", "complete"]
    assert all("N" not in r["fields"] and "portrait_id" not in r for r in rows)


def test_directory_cache_is_bounded_and_expires(monkeypatch):
    monkeypatch.setattr(people, "monotonic", lambda: 100)
    cache = people.DirectoryCache()
    for i in range(7):
        cache.put(str(i), "v1", [i])
    assert cache.get("0", "v1") is None
    assert cache.get("6", "v1") == [6]
    assert cache.get("6", "v2") is None
    monkeypatch.setattr(people, "monotonic", lambda: 281)
    assert cache.get("6", "v1") is None and not cache.entries


def test_sync_outage_not_reported_as_slow_collection():
    t = datetime(2026, 12, 19)
    p = {
        "status": "active",
        "kind": "问卷",
        "due_date": None,
        "valid_count": 1,
        "target_count": 100,
        "received_count": 50,
    }
    rows = [
        {"event_type": "sync", "received_count": n, "recorded_at": t - timedelta(days=i)}
        for i, n in [(0, 50), (1, 49), (4, 10)]
    ]
    assert wb.warnings(p, rows, t) == ["收集速度下降"]
    rows[1]["received_count"] = 50
    assert wb.warnings(p, rows, t) == ["24 小时无新增"]
    rows[0]["event_type"] = "sync_error"
    assert wb.warnings(p, rows, t) == ["同步异常"]


class LocalDB(wb.DB):
    def lock(self, resource):
        # Connection-local test tables must never lock production jobs or other suites.
        return super().lock(f"qa:{os.getpid()}:{id(self.cursor)}:{resource}")

    def run(self, sql, *args):
        sql = sql.replace("dbo.research_", "#research_")
        sql = sql.replace("OBJECT_ID(N'#research_", "OBJECT_ID(N'tempdb..#research_")
        return super().run(sql.replace(" REFERENCES #research_users(id)", ""), *args)


@contextmanager
def isolated():
    config = sql_server_config()
    config["dsn"] = config.pop("server")
    with pytds.connect(**config, as_dict=True, timeout=40) as cn:
        cursor = cn.cursor()
        for name, body in TABLES:
            body = re.sub(r" REFERENCES dbo\.research_\w+\(id\)", "", body)
            cursor.execute(f"CREATE TABLE #{name} ({body})")
        seed = SQL[SQL.index("INSERT dbo.research_tags") : SQL.index(" -- 表级注释")]
        cursor.execute(seed.replace("dbo.research_", "#research_"))
        key = Fernet.generate_key()

        @contextmanager
        def factory():
            cursor.execute("SAVE TRANSACTION qa")
            try:
                yield LocalDB(cursor, key)
            except Exception:
                cursor.execute("ROLLBACK TRANSACTION qa")
                raise

        try:
            yield factory
        finally:
            cn.rollback()


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
@pytest.mark.parametrize("handling_department", [wb.TEAM, wb.AI])
def test_end_to_end(web_client, monkeypatch, handling_department):  # noqa: F811
    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    client = web_client
    app = client.application
    prefix = "/api/ai/user-research/workbench/"
    headers = {"X-Research-CSRF": client.csrf_token}
    names = ["彩妆品类事业部"]
    app.extensions["research_access_identity"] = lambda uid: {"user_id": uid, "department_names": names}

    def call(action, status=200, files=None, method="post", **params):
        if method == "get":
            resp = client.get(prefix + action, query_string=params)
        elif files:
            resp = client.post(prefix + action, data={**params, **files}, headers=headers)
        else:
            resp = client.post(prefix + action, json=params, headers=headers)
        assert resp.status_code == status, (action, resp.status_code, resp.get_json())
        return resp.get_json()

    def get(action, **kw):
        return call(action, method="get", **kw)

    with (
        isolated() as factory,
        patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "test")),
    ):
        app.extensions["research_workbench_db"] = factory
        assert client.post(prefix + "save", json={}).status_code == 403
        assert len(get("overview")["tags"]) == 84
        assert get("overview")["can_import_users"] is False
        get("user-template", status=403)
        call("import-users", 403, files={"file": (BytesIO(b"IG\nqa_user"), "users.csv")})
        params = {
            "department": names[0],
            "title": "自然睫毛测试",
            "details": "测试使用场景",
            "kind": "问卷",
            "target_count": 5,
            "budget": "20",
            "request_id": "t1",
        }
        call("submit", 400, **params)
        call("submit", 403, **{**params, "department": "品牌中心"})
        pid = call("submit", files={"file": (BytesIO(b"qa"), "questions.txt")}, **params)["id"]
        assert call("submit", **params)["duplicate"]
        call("progress", 403, id=pid, event="start")
        names[:] = [handling_department]
        assert get("overview")["workbench_admin"] is (handling_department == wb.AI)
        assert get("overview")["can_import_users"] is True
        template = client.get(prefix + "user-template")
        assert template.status_code == 200 and template.data.startswith(b"PK")
        assert template.headers["Cache-Control"] == "private, no-store"
        assert client.get(prefix + "file", query_string={"id": pid}).data == b"qa"
        call("progress", id=pid, event="start", source_url="https://test.feishu.cn/base/Test?table=tblTest")
        with app.app_context():
            from unittest.mock import Mock

            reader = Mock()
            reader.read_survey.return_value = ("匿名答卷测试", {"format": "bitable",
                "tables": [{"name": "问卷", "records": 12}]})
            monkeypatch.setattr(routes, "reader", lambda: reader)
            change_project(routes.store(), reader, pid, {"event": "sync"}, day="2026-12-30")
            change_project(routes.store(), reader, pid, {"event": "sync"}, day="2026-12-30")
            assert reader.read_survey.call_count == 1
        assert get("project", id=pid)["project"]["received_count"] == 12
        uid = call("save", fields={"B": "demo-private", "C": "@qa_fake", "H": "测试地区"})["id"]
        assert call("save", 409, fields={"C": "QA_FAKE"})["matches"] == [uid]
        other = call("save", fields={"D": "@qa_second"})["id"]
        assert get("candidates", id=pid, code="H", value="测试地区")["rows"][0]["id"] == uid
        call("invited", id=pid, user_id=uid)
        call("invited", 409, id=pid, user_id=uid)
        assert get("candidates", id=pid)["total"] == 1
        csv = "答卷编号,IG,TikTok,睫毛风格,待确认问题\n1,qa_fake,,自然,样例\n2,,,自然,\n3,qa_fake,qa_second,自然,\n4,qa_4,,自然,\n5,qa_5,,自然,"

        def upload(confirm="", content=csv, path="import-results"):
            return call(
                path, id=pid, confirm=confirm, files={"file": (BytesIO(content.encode()), "test.csv")}
            )

        preview = upload()
        assert preview["counts"] == {"created": 2, "matched": 1, "anonymous": 1, "conflict": 1}
        assert upload(preview["digest"])["saved"]
        assert upload(preview["digest"])["counts"] == {"skipped": 5}
        assert get("project", id=pid)["stats"]["睫毛风格偏好"]["values"]["自然"] == 5
        rows = get("pending", id=pid)["rows"]
        rid = next(x["id"] for x in rows if x["match_status"] == "matched")
        from Department.流程与AI部 import research_workbench_api as workbench_api

        admin = wb.Actor("dev_admin_user_001", {}, admin=True)
        with patch.dict(os.environ, RESEARCH_LOCAL_FULL_ACCESS="0", RESEARCH_LOCAL_FULL_READ="1", RESEARCH_LOCAL_USER_TAGS="0", TC_CONTAINER_MODE="0"), patch.object(
            workbench_api, "actor", return_value=admin
        ):
            overview = get("overview")
            assert overview["can_read_private"] and not overview["operator"]
            assert any(tag["code"] == "N" for tag in overview["tags"])
            record = get("person", id=uid)
            assert record["fields"]["B"] == "demo-private" and record["accounts"] and record["history"]
            assert get("project", id=pid)["project"]["file_name"] == "questions.txt"
            assert client.get(prefix + "file", query_string={"id": pid}).data == b"qa"
            assert get("pending", id=pid)["rows"] == rows
            assert "rows" in get("candidates", id=pid)
            for action in ("save", "merge", "tag", "progress", "confirm", "invited", "import-results"):
                call(action, 403, id=pid)
            monkeypatch.setenv("RESEARCH_LOCAL_FULL_ACCESS", "1")
            assert get("overview")["workbench_admin"] and get("overview")["operator"]
            assert call("tag", label="本地管理测试")["code"]
        code = call("tag", label="本次体验")["code"]
        call("confirm", id=pid, response_id=rid, question="待确认问题", code=code)
        record = get("person", id=uid)
        assert record["fields"][code] == "样例" and record["fields"]["V"] == "自然"
        call("merge", id=uid, source=other, revision=record["revision"], other_revision=1)
        assert len(get("person", id=uid)["accounts"]) == 2
        legacy = "用户记录ID,Instagram账号,来源品牌\nsource-1,qa_fake,测试\nsource-2,qa_new,测试"
        dr = upload(content=legacy, path="import-users")
        assert dr["counts"] == {"created": 1, "conflict": 1}
        assert upload(dr["digest"], legacy, "import-users")["saved"]
        call("progress", id=pid, event="finish", valid_count=5, conclusion="自然款测试结果")
        assert get("project", id=pid)["project"]["status"] == "done"
        call("progress", 409, id=pid, event="sync")
        call("progress", id=pid, event="reopen")
        assert get("project", id=pid)["project"]["completed_at"] is None
        call("progress", id=pid, event="pause")
        assert get("project", id=pid)["project"]["status"] == "paused"
        call("progress", id=pid, event="resume")
        call("progress", id=pid, event="finish", valid_count=5, conclusion="自然款测试结果")
        call("progress", 409, id=pid, event="manual")
        answer = client.post(
            "/api/ai/user-research/analyze", json={"question": "自然睫毛测试"}, headers=headers
        ).get_json()
        assert any(x["title"] == "自然睫毛测试" for x in answer["sources"])
        names[:] = [wb.AI]
        assert get("person", id=uid)["fields"]["B"] == "demo-private"
        assert client.get(prefix + "file", query_string={"id": pid}).data == b"qa"
        names[:] = ["品牌中心"]
        assert "demo-private" not in str(get("person", id=uid))
        with patch.object(wb.Actor, "_personal_column_grant", True):
            view = get("overview")
            assert view["can_read_private_columns"] and not view["can_read_private"]
            assert any(t["code"] == "N" for t in view["tags"])
            result = call("people", columns=["B", "C"], q="qa_fake")
            assert result["rows"][0]["fields"]["B"] == "demo-private"
            assert "qa_fake" in result["rows"][0]["fields"]["C"]
            record = get("person", id=uid)
            assert record["fields"]["B"] == "demo-private" and record["accounts"]
            assert not {"history", "revision", "images"}.intersection(record)
            for action in ("file", "pending", "candidates"):
                get(action, status=403, id=pid)
            for action in ("tag", "save", "merge", "invited", "confirm"):
                call(action, 403, id=pid)
        assert "demo-private" not in str(call("people", columns=["B", "C"]))
        get("file", status=403, id=pid)
        assert len(get("overview")["projects"]) == 1
        names[:] = ["睫毛品类事业部"]
        assert get("overview")["projects"] == []
        assert call("similar", question="自然睫毛")["rows"] == []
        get("project", status=404, id=pid)
        assert get("person", id=uid)["fields"] == {"H": "测试地区"}
        history = client.get("/api/ai/user-research/conversations/" + answer["conversation_id"]).get_json()
        assert history["turns"][0]["answer"]["mode"] == "access_changed"


@pytest.mark.skipif(os.getenv("RESEARCH_TEST_SQL") != "1", reason="SQL temp tables opt-in")
def test_historical_import_batches(monkeypatch):
    from werkzeug.datastructures import FileStorage

    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    who = wb.Actor("operator", {wb.TEAM: "qa"})
    content = (
        "用户记录ID,Instagram账号,客户名称/昵称,备注,睫毛风格偏好\n"
        + "\n".join(f"demo-{i},example_{i},演示{i},{'甲' * 3500 if i == 1 else ''},自然" for i in range(165))
        + "\nextra1,overlap,demo,,\nextra2,OVERLAP,demo,,"
    )
    with isolated() as factory, factory() as db:

        def upload(token=""):
            file = FileStorage(BytesIO(content.encode()), filename="profiles.csv")
            return people.ingest(db, who, file, {"confirm": token}, True)

        plan = upload()
        assert plan["issues"] == [167, 168]
        assert upload(plan["digest"])["counts"] == {"created": 165, "conflict": 2}
        assert upload(plan["digest"])["counts"] == {"skipped": 165, "conflict": 2}
        assert db.one("SELECT COUNT(*) n FROM dbo.research_user_accounts")["n"] == 330
        assert db.one("SELECT COUNT(*) n FROM dbo.research_users")["n"] == 165
        users = list(people.profiles(db, who, people.dictionary(db)))
        assert max(len(u.get("T", "")) for _, u in users) == 3500
        assert all(u["V"] == "自然" for _, u in users)
