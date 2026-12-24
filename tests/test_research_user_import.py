"""Import previews and confirmed uploads use synthetic data and connection-local tables."""

import os
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook
from test_research_workbench import isolated, people, wb
from werkzeug.datastructures import FileStorage


def upload(db, who, content, confirm="", ignore=""):
    csv = isinstance(content, str)
    file = FileStorage(BytesIO(content.encode() if csv else content), filename="test.csv" if csv else "test.xlsx")
    return people.import_users(db, who, file, {"confirm": confirm, "ignore_unmapped": ignore})


def xlsx(book):
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def test_import_authority_is_separate_from_photo_access(monkeypatch):
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_ACCESS", raising=False)
    admin = wb.Actor("dev_admin_user_001", {}, admin=True)
    monkeypatch.setenv("TC_CONTAINER_MODE", "0")
    monkeypatch.setenv("RESEARCH_LOCAL_PORTRAIT_PREVIEW", "1")
    monkeypatch.delenv("RESEARCH_LOCAL_USER_IMPORT", raising=False)
    assert admin.can_view_portraits and not admin.can_import_users
    monkeypatch.setenv("RESEARCH_LOCAL_USER_IMPORT", "1")
    assert admin.can_import_users and not admin.operator
    assert wb.Actor("member", {wb.AI: "qa"}).can_import_users
    assert not wb.Actor("member", {"品牌中心": "qa"}).can_import_users
    monkeypatch.setenv("TC_CONTAINER_MODE", "1")
    with pytest.raises(wb.Problem) as error:
        upload(None, admin, "")
    assert error.value.status == 403


@pytest.fixture
def database(monkeypatch):
    if os.getenv("RESEARCH_TEST_SQL") != "1":
        pytest.skip("SQL temp tables opt-in")
    monkeypatch.delenv("RESEARCH_OPERATOR_IDS", raising=False)
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_ACCESS", raising=False)
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_READ", raising=False)
    monkeypatch.setenv("TC_CONTAINER_MODE", "0")
    monkeypatch.setenv("RESEARCH_LOCAL_USER_IMPORT", "1")
    with isolated() as factory, factory() as db:
        yield db, wb.Actor("dev_admin_user_001", {}, admin=True)


def test_xlsx_template_and_original_two_header_format(database):
    db, who = database
    book = load_workbook(people.user_template(db))
    assert {"年龄段", "族裔", "肤色", "职业与用户角色", "国家/地区"} <= {c.value for c in book.active[1]}
    assert book.sheetnames == ["用户信息", "填写说明"] and book.active.max_row == 1
    book.active.append([None, "仅测试", "@qa_template_1", None, None, None, "测试地区"])
    content = xlsx(book)
    plan = upload(db, who, content)
    assert plan["counts"] == {"created": 1} and not plan["saved"]
    assert not people.index(db)
    assert upload(db, who, content, plan["digest"])["saved"]
    assert upload(db, who, content)["counts"] == {"skipped": 1}
    listed = people.people(db, who, {})["rows"]
    assert len(listed) == 1 and listed[0]["fields"] == {"H": "测试地区"}
    assert "accounts" not in people.detail(db, who, listed[0]["id"])
    old = Workbook()
    old.active.append(["基础信息", None])
    old.active.append(["用户记录ID（2条）", "【保密】Instagram账号"])
    old.active.append(["001", "qa_legacy"])
    old.active.append(["002", "@qa_template_1"])
    old_plan = upload(db, who, xlsx(old))
    assert old_plan["counts"] == {"created": 1, "conflict": 1}
    assert old_plan["issues"] == [4] and not old_plan["ignored"]


def test_directory_demographics_follow_existing_field_permissions(database, monkeypatch):
    db, local = database
    data = "IG,年龄,种族,肤色,职业,国家\nqa_person,25–34,自报样例,测试色号,测试职业,测试国家"
    plan = upload(db, local, data)
    assert not plan["ignored"] and upload(db, local, data, plan["digest"])["saved"]
    expected = {"M": "25–34", "O": "测试色号", "G": "测试职业", "H": "测试国家"}
    assert people.people(db, local, {})["rows"][0]["fields"] == expected
    assert people.people(db, local, {"q": "自报样例"})["total"] == 0
    owner = wb.Actor("researcher", {wb.TEAM: "qa"})
    assert people.people(db, owner, {})["rows"][0]["fields"] == {**expected, "N": "自报样例"}
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_READ", "1")
    assert people.people(db, local, {"q": "自报样例"})["rows"][0]["fields"] == {**expected, "N": "自报样例"}
    assert people.people(db, local, {"q": "@qa_person"})["total"] == 1


def test_directory_cache_validates_access_revisions_and_imports(database, monkeypatch):
    db, local = database
    owner = wb.Actor("owner", {wb.TEAM: "qa"})
    cache = people.DirectoryCache()
    uid = people.save_user(db, owner, {"fields": {"C": "qa_a", "N": "保密样例", "H": "甲", "J": "城一"}})["id"]

    def directory(who, **query):
        return people.people(db, who, query, cache=cache)

    initial = directory(owner)
    assert initial["rows"][0]["fields"]["N"] == "保密样例"
    assert "城一" not in str(cache.entries) and "qa_a" not in str(cache.entries)
    with monkeypatch.context() as warm:
        # Changing page or filter must not load the encrypted profiles again.
        warm.setattr(db, "open", lambda _: pytest.fail("unexpected profile decryption"))
        assert directory(owner, filters={"H": "甲"}) == initial
        assert directory(owner, offset=1)["rows"] == []
    assert directory(owner, q="城一")["total"] == 1
    assert directory(owner, q="@qa_a")["total"] == 1
    assert directory(owner, code="J", value="城一")["total"] == 1
    assert directory(wb.Actor("other", {wb.TEAM: "qa"}))["directory_scope"] != initial["directory_scope"]
    assert "保密样例" not in str(directory(local))
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_READ", "1")
    assert directory(local)["rows"][0]["fields"]["N"] == "保密样例"
    monkeypatch.delenv("RESEARCH_LOCAL_FULL_READ")
    assert "保密样例" not in str(directory(local))
    people.save_user(db, owner, {"id": uid, "revision": 1, "fields": {"H": "乙"}})
    assert directory(owner)["facets"]["H"] == [("乙", 1)]
    data = "IG,国家\nqa_b,丙"
    assert upload(db, local, data, upload(db, local, data)["digest"])["saved"]
    assert directory(owner)["total"] == 2
    db.run("UPDATE dbo.research_tags SET is_private=1 WHERE code='H'")
    assert directory(local)["facets"]["H"] == []


def test_custom_tags_and_directory_columns(database, monkeypatch):
    db, local = database
    operator = wb.Actor("owner", {wb.TEAM: "qa"})
    reader = wb.Actor("other", {"品牌中心": "qa"})
    uid = people.save_user(db, operator, {"fields": {
        "B": "昵称", "C": "qa_person", "F": "test@example.org", "J": "城一",
        "M": "25", "N": "保密样例", "H": "甲", "BQ": "品牌甲",
    }})["id"]
    monkeypatch.setenv("RESEARCH_LOCAL_USER_TAGS", "1")
    assert not local.can_add_tags
    monkeypatch.setenv("RESEARCH_LOCAL_FULL_READ", "1")
    assert local.can_add_tags and not local.operator
    assert not reader.can_add_tags
    with pytest.raises(wb.Problem) as blocked:
        people.save_tag(db, reader, {"label": "不可创建"})
    assert blocked.value.status == 403
    tag = {"label": "试用意愿", "options": ["愿意", "暂不"], "aliases": ["想试用吗"]}
    code = people.save_tag(db, local, tag)["code"]
    with pytest.raises(wb.Problem):
        people.save_tag(db, local, tag)
    with pytest.raises(wb.Problem) as denied:
        people.save_tag(db, local, {**tag, "code": code, "label": "改名"})
    assert denied.value.status == 403
    for fields in ({"H": "越权"}, {code: "愿意", "C": "second"}, {code: "选项之外"}):
        with pytest.raises(wb.Problem):
            people.save_user(db, local, {"id": uid, "revision": 1, "fields": fields})
    with pytest.raises(wb.Problem):
        people.save_user(db, local, {"fields": {code: "愿意"}})
    cache = people.DirectoryCache()
    assert "H" in people.people(db, local, {}, cache=cache)["rows"][0]["fields"]
    people.save_user(db, local, {"id": uid, "revision": 1, "fields": {code: "愿意"}})
    columns = {"columns": ["BQ", code, "N", "C", "J", "F", "invalid"]}
    assert people.people(db, local, columns, cache=cache)["rows"][0]["fields"] == {
        "B": "昵称", "BQ": "品牌甲", code: "愿意", "N": "保密样例",
        "C": "qa_person", "F": "test@example.org", "J": "城一",
    }
    assert people.people(db, reader, columns, cache=cache)["rows"][0]["fields"] == {
        "BQ": "品牌甲", code: "愿意", "J": "城一",
    }
    assert people.people(db, local, {"columns": []}, cache=cache)["rows"][0]["fields"] == {"B": "昵称"}
    assert "test@example.org" not in str(cache.entries)
    for malformed in ("H", [None], [{"name": "H"}]):
        with pytest.raises(wb.Problem):
            people.people(db, local, {"columns": malformed})
    monkeypatch.setenv("TC_CONTAINER_MODE", "1")
    assert not local.can_add_tags


def test_csv_review_dedup_and_confirmation(database):
    db, who = database
    data = (
        "\ufeffIns账号,TK账号,客户邮箱,来源品牌,未知列,【保密】城市\n"
        "@qa_one,,,品牌甲,内容一,敏感字段\n"
        ",qa_one,,品牌乙,,\n"
        ",,first@example.org,品牌丙,,\n"
        "dup,,,品牌甲,,\n"
        "@DUP,,,品牌乙,,\n"
        ",,,缺失,,\n"
        ",,not-an-email,格式错误,,\n"
    )
    plan = upload(db, who, data)
    assert plan["total"] == 7 and plan["counts"] == {"created": 3, "conflict": 4}
    assert plan["issues"] == [5, 6, 7, 8] and plan["ignored"] == ["未知列", "【保密】城市"]
    assert "qa_one" not in str(plan) and "first@example.org" not in str(plan)
    with pytest.raises(wb.Problem, match="确认跳过"):
        upload(db, who, data, plan["digest"])
    with pytest.raises(wb.Problem, match="重新预览"):
        upload(db, who, data.replace("品牌甲", "新品牌"), plan["digest"], "1")
    with pytest.raises(wb.Problem, match="重新预览"):
        upload(db, wb.Actor("qa", {wb.TEAM: "qa"}), data, plan["digest"], "1")
    assert not people.index(db)
    assert upload(db, who, data, plan["digest"], "1")["saved"]
    assert upload(db, who, data, plan["digest"], "1")["counts"] == {"skipped": 3, "conflict": 4}
    assert len(people.index(db)) == 3
    rows = people.people(db, who, {})["rows"]
    assert len(rows) == 3 and all("J" not in row["fields"] for row in rows)
    assert upload(db, who, "IG,邮箱\nqa_one,first@example.org")["issues"] == [2]
    with pytest.raises(wb.Problem, match="表头"):
        upload(db, who, "昵称,品牌\n客户,品牌甲")
    aliases = upload(db, who, "IG,睫毛颜色偏好,睫毛颜色喜好\nqa_a,黑,黑\nqa_b,黑,棕\nqa_c,,黑")
    assert aliases["issues"] == [3] and aliases["counts"] == {"created": 2, "conflict": 1}
