"""Opt-in SQL integration uses connection-local #tables; no business rows are touched."""

import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytds
import pytest
from cryptography.fernet import Fernet
from test_research_agent import web_client  # noqa: F401

from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部 import research_people as people
from Department.流程与AI部 import research_workbench as wb
from Department.流程与AI部.research_workbench_jobs import sync
from secret_settings import sql_server_config

SQL = (Path(__file__).resolve().parents[1] / "migrations/20261219_research_workbench.sql").read_text(
    encoding="utf-8"
)
TABLES = re.findall(r"CREATE TABLE dbo\.(research_\w+) \(\n(.*?)\n  \);", SQL, re.DOTALL)


def test_schema_documented():
    assert len(TABLES) == 6
    total = 0
    for name, body in TABLES:
        fields = re.findall(r"^    (\w+) ", body, re.MULTILINE)
        descriptions = re.findall(r"\(N'" + name + r"',N'([^']*)',N'([^']+)'\)", SQL)
        assert {k for k, v in descriptions if len(v) >= 8} == set(fields) | {""}
        total += len(fields)
    assert total == 73


def test_source_and_field_scope():
    f = {
        "B": [{"v": "private", "d": ""}],
        "V": [{"v": "old", "d": "品牌中心"}, {"v": "new", "d": "彩妆品类事业部"}],
    }
    tags = {"B": {"is_private": True}, "V": {"is_private": False}}
    assert people.visible(f, wb.Actor("a", {"流程与AI部": 1}), tags) == {"V": "new"}
    assert people.visible(f, wb.Actor("u", {"睫毛品类事业部": 1}), tags) == {"V": "old"}
    assert people.account("D", "https://www.tiktok.com/@Sample") == "sample"
    assert people.account("C", "https://www.tiktok.com/@Sample") == ""
    assert people.account("F", "not an email") == ""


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
    result = people.people(db, who, {"filters": {"BQ": "甲", "BT": "潜在用户", "H": "地区一"}})
    assert result["total"] == 1 and result["rows"][0]["id"] == "0"
    assert "private" not in str(result) and "受限风格" not in str(result)
    assert people.people(db, who, {"coverage": "preference", "filters": {"V": "自然"}})["total"] == 1
    assert people.people(db, who, {"code": "BQ", "value": "甲", "q": "地区一"})["total"] == 2
    for invalid in ({"filters": {"B": "private"}}, {"filters": []}, {"size": 61}, {"coverage": "other"}):
        with pytest.raises(wb.Problem):
            people.people(db, who, invalid)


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
    def run(self, sql, *args):
        return super().run(sql.replace("dbo.research_", "#research_"), *args)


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
def test_end_to_end(web_client, monkeypatch):  # noqa: F811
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
        names[:] = [wb.TEAM]
        assert client.get(prefix + "file", query_string={"id": pid}).data == b"qa"
        call("progress", id=pid, event="start", source_url="https://test.feishu.cn/base/Test?table=tblTest")
        with app.app_context():
            from unittest.mock import Mock

            reader = Mock()
            reader.resolve.return_value = ("base", "Test", "")
            reader.get.return_value = {"total": 12}
            sync({"id": pid, "source_url": "https://test.feishu.cn/base/Test?table=tblTest"}, reader)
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
        call("progress", 409, id=pid, event="manual")
        answer = client.post(
            "/api/ai/user-research/analyze", json={"question": "自然睫毛测试"}, headers=headers
        ).get_json()
        assert any(x["title"] == "自然睫毛测试" for x in answer["sources"])
        names[:] = [wb.AI]
        assert "demo-private" not in str(get("person", id=uid))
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
