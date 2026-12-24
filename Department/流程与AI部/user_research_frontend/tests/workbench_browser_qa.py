"""Exercise the actual workbench bundle with connection-local SQL Server temp tables."""

import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from flask import Flask, redirect, session
from playwright.sync_api import expect, sync_playwright
from test_research_workbench import isolated, routes, wb
from werkzeug.serving import WSGIRequestHandler, make_server


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


def run():
    with (
        tempfile.TemporaryDirectory() as directory,
        isolated() as factory,
        patch.dict(os.environ, RESEARCH_OPERATOR_IDS="qa"),
    ):
        app = Flask(__name__, template_folder=str(ROOT / "templates"), static_folder=str(ROOT / "static"))
        app.secret_key = "isolated-browser-only"
        app.config["RESEARCH_KNOWLEDGE_PATH"] = str(Path(directory) / "test.sqlite3")
        app.register_blueprint(routes.research_agent_bp)
        app.add_url_rule("/ai_modules", "ai_modules", lambda: "AI")
        app.add_url_rule("/login", "feishu_auth", lambda: "login")
        app.extensions["research_workbench_db"] = factory
        app.extensions["research_access_identity"] = lambda uid: {
            "user_id": uid,
            "department_names": [wb.TEAM],
        }

        @app.get("/login-qa")
        def login():
            session["feishu_user_id"] = "qa"
            return redirect("/ai/user-research")

        server = make_server("127.0.0.1", 0, app, request_handler=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with (
                patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "qa")),
                sync_playwright() as pw,
            ):
                browser = pw.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page(viewport={"width": 1360, "height": 870})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on(
                    "response",
                    lambda r: (
                        errors.append(str(r.status) + " " + r.url.split("?")[0]) if r.status >= 500 else None
                    ),
                )
                page.set_default_timeout(5500)
                page.goto(f"http://127.0.0.1:{server.server_port}/login-qa")

                def button(name):
                    return page.get_by_role("button", name=name, exact=True)

                def tab(name):
                    page.locator(".wb-nav").get_by_text(name, exact=True).click()

                def fill(name, value):
                    page.locator(f'.wb [name="{name}"]').fill(value)

                # The gateway may serve a newer bundle while Flask still lacks the workbench routes.
                page.route(
                    "**/workbench/overview*",
                    lambda route: route.fulfill(
                        status=404, content_type="text/html", body="<h1>Not Found</h1>"
                    ),
                    times=1,
                )
                button("用户洞察工作台").click()
                panel = page.locator(".wb-shell")
                expect(panel.get_by_text("未找到工作台接口", exact=False)).to_be_visible()
                expect(page.get_by_text("登录状态失效", exact=False)).to_have_count(0)
                panel.get_by_role("button", name="刷新").click()
                expect(panel.locator(".wb-board")).to_be_visible()
                expect(panel.locator(".ant-alert")).to_have_count(0)
                tab("提报需求")
                fill("title", "新手偏好测试")
                fill("details", "了解日常睫毛风格偏好")
                fill("budget", "100")
                fill("target_count", "10")
                page.locator('input[name="file"]').set_input_files(
                    {"name": "questions.txt", "mimeType": "text/plain", "buffer": b"demo"}
                )
                button("智能查重").click()
                expect(page.get_by_text("暂未找到相似调研，可以继续提报")).to_be_visible()
                button("提交需求").click()
                button("接单并开始").click()
                button("导入结果").click()
                page.locator('.ant-modal input[type="file"]').set_input_files(
                    {
                        "name": "sample.csv",
                        "mimeType": "text/csv",
                        "buffer": "IG,睫毛风格\nsample_demo,自然\n,浓密".encode(),
                    }
                )
                button("只读预检").click()
                button("确认导入").click()
                expect(page.get_by_text("处理完成 · 2 行")).to_be_visible()
                page.locator(".ant-modal-footer .ant-btn-primary:not(.ant-btn-loading)").click()
                expect(page.locator(".ant-modal-wrap")).not_to_be_visible()
                button("完成调研").click()
                fill("valid_count", "2")
                fill("conclusion", "两种风格均有反馈，后续需补充样本。")
                button("确认完成并归档").click()
                expect(page.get_by_text("归档结论", exact=True)).to_be_visible()
                page.keyboard.press("Escape")
                sidebar = panel.locator(".wb-side")
                assert sidebar.bounding_box()["x"] < 2
                button("收起导航").click()
                expect(sidebar).to_have_class("wb-side is-folded")
                button("展开导航").click()
                sidebar.get_by_text("已完成", exact=True).click()
                expect(panel.get_by_label("状态", exact=True)).to_have_value("done")
                expect(page.locator(".ant-table").get_by_text("新手偏好测试")).to_be_visible()
                tab("用户管理")
                page.get_by_text("登记用户", exact=True).click()
                page.get_by_placeholder("每行一项", exact=False).fill(
                    "IG：case_two\n国家：测试地区\n来源品牌：测试品牌\n用户生命周期阶段：潜在用户\n"
                    "年龄段：25–34\n族裔：自报样例\n肤色：测试色号\n职业与用户角色：测试职业"
                )
                button("识别并预填").click()
                button("保存资料").click()
                expect(page.get_by_text("instagram　case_two")).to_be_visible()
                page.keyboard.press("Escape")
                directory = panel.locator(".ud")
                users = directory.locator(".ud-person")
                expect(users).to_have_count(2)
                expect(directory.locator(".ud-table th")).to_have_text(
                    ["用户档案", "年龄", "种族", "肤色", "职业", "国家", "操作"]
                )
                sidebar.get_by_text("潜在用户", exact=True).click()
                expect(users).to_have_count(1)
                expect(directory.locator(".ud-table td.ud-field")).to_have_text(
                    ["25–34", "自报样例", "测试色号", "测试职业", "测试地区"]
                )
                directory.locator(".ud-search .ant-select").first.click()
                page.locator(".ud-option").get_by_text("测试品牌", exact=True).click()
                expect(directory.locator(".ud-results")).to_have_attribute("aria-busy", "false")
                expect(directory.locator(".ud-table")).to_contain_text("测试地区")
                directory.get_by_text("更多筛选", exact=True).click()
                directory.get_by_placeholder("输入字段关键词").fill("无匹配品牌")
                expect(directory.get_by_text("没有符合条件的用户")).to_be_visible()

                # A cached page must be usable before the revalidation response arrives.
                def check_cached_page(route):
                    assert users.count() == 2
                    assert "正在更新" in directory.locator(".ud-count").inner_text()
                    assert directory.locator(".ud-results").get_attribute("aria-busy") == "false"
                    route.continue_()

                page.route("**/workbench/people", check_cached_page, times=1)
                with page.expect_response("**/workbench/people"):
                    directory.get_by_text("重置筛选").click()
                expect(directory.locator(".ud-count")).not_to_contain_text("正在更新")
                expect(users).to_have_count(2)
                expect(directory.locator(".ud-identity .ud-avatar")).to_have_count(2)

                # Keep UI tests isolated from real customer photographs.
                def directory_with_photo(route):
                    response = route.fetch()
                    payload = response.json()
                    payload["rows"][0]["portrait_id"] = "a" * 64
                    route.fulfill(response=response, json=payload)

                def profile_with_images(route):
                    response = route.fetch()
                    payload = response.json()
                    payload["images"] = [
                        {"id": "a" * 64, "kind": "portrait"},
                        {"id": "b" * 64, "kind": "product"},
                    ]
                    route.fulfill(response=response, json=payload)

                page.route("**/workbench/person?*", profile_with_images, times=1)
                page.route("**/workbench/people", directory_with_photo, times=1)
                page.route(
                    "**/workbench/image?*",
                    lambda route: route.fulfill(path=str(ROOT / "static/branding/research-owl.png")),
                )
                directory.locator(".metric-region").click()
                expect(users).to_have_count(1)
                thumb = directory.locator("td:first-child .ud-portrait img")
                expect(thumb).to_be_visible()
                thumb.evaluate("img => img.decode()")
                assert "size=thumb" in thumb.get_attribute("src")
                assert thumb.bounding_box()["height"] >= 48
                thumb.click()
                preview = page.locator(".ant-image-preview-img")
                expect(preview).to_be_visible()
                assert "size=thumb" not in preview.get_attribute("src")
                expect(page.locator(".wb-profile-head")).not_to_be_visible()
                page.keyboard.press("Escape")
                expect(preview).not_to_be_visible()
                users.first.press("Enter")
                expect(page.locator(".wb-profile-head")).to_contain_text("潜在用户")
                expect(page.locator(".wb-photos img")).to_have_count(2)
                expect(page.get_by_alt_text("客户照片 1")).to_be_visible()
                expect(page.get_by_alt_text("产品图片 1")).to_be_visible()
                page.locator(".wb-photos img").first.evaluate("img => img.decode()")
                expect(page.locator(".wb-profile-group").get_by_text("测试品牌", exact=True)).to_be_visible()
                page.keyboard.press("Escape")
                page.locator(".wb-title").get_by_text("登记用户", exact=True).click()
                page.get_by_placeholder("每行一项", exact=False).fill("IG：case_two")
                button("识别并预填").click()
                button("保存资料").click()
                expect(page.get_by_text("账号已登记，请打开已有档案")).to_be_visible()
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 375, "height": 800})
                expect(button("打开导航")).to_be_visible()
                expect(panel.locator(".ant-alert-error")).to_have_count(0)
                expect(directory.locator("thead")).not_to_be_visible()
                assert panel.locator(".wb-scroll").evaluate("x=>x.scrollWidth<=x.clientWidth+1")
                button("打开导航").click()
                expect(page.locator(".wb-menu .wb-status")).to_be_visible()
                expect(panel.locator(".wb-layout")).to_have_css("width", "375px")
                expect(page.locator(".wb-menu .wb-scope")).to_contain_text("用户部经办人")
                tab("调研看板")
                expect(page.locator(".wb-report")).to_be_visible()
                assert page.locator(".wb-shell .ant-drawer-body").first.evaluate(
                    "x=>x.scrollWidth<=x.clientWidth+1"
                )
                button("关闭工作台").click()
                expect(panel).not_to_be_visible()
                page.set_viewport_size({"width": 1360, "height": 870})
                page.locator(".research-shortcuts").get_by_text("用户管理").click()
                expect(users).to_have_count(2)
                page.locator(".wb-title").get_by_text("上传用户信息", exact=True).click()
                modal = page.locator(".ant-modal").filter(has=page.locator(".ud-import"))
                with page.expect_download() as download:
                    modal.get_by_text("下载 Excel 模板").click()
                assert download.value.suggested_filename.endswith(".xlsx")
                modal.locator('input[type="file"]').set_input_files({
                    "name": "qa.csv",
                    "mimeType": "text/csv",
                    "buffer": "IG,国家,多余列\nqa_new,测试地区,测试\n,测试地区,".encode(),
                })
                modal.get_by_text("预览并查重", exact=True).click()
                expect(modal.locator(".ud-import-summary b")).to_have_text(["1", "0", "1"])
                expect(modal.locator(".ud-import-issues")).to_contain_text("原表第 3 行")
                expect(users).to_have_count(2)
                with page.expect_download() as review:
                    modal.get_by_text("下载核对清单").click()
                assert "缺少用户记录ID" in review.value.path().read_text(encoding="utf-8-sig")
                submit = modal.get_by_role("button", name="确认导入 1 条")
                expect(submit).to_be_disabled()
                modal.get_by_text("仅导入已识别的列").click()
                expect(submit).to_be_enabled()
                page.set_viewport_size({"width": 375, "height": 800})
                assert modal.locator(".ud-import").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                submit.click()
                expect(modal.get_by_text("导入完成", exact=True)).to_be_visible()
                modal.locator(".ant-btn-primary").click()
                expect(users).to_have_count(3)
                button("列设置").click()
                settings = page.locator(".ud-columns")
                expect(settings).to_be_visible()
                assert settings.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                page.get_by_placeholder("搜索字段或标签").fill("来源品牌")
                settings.get_by_text("来源品牌", exact=True).click()
                button("移除职业").click()
                button("上移来源品牌").click()
                button("保存为默认").click()
                labels = ["用户档案", "年龄", "种族", "肤色", "来源品牌", "国家", "操作"]
                page.set_viewport_size({"width": 1360, "height": 870})
                expect(directory.locator(".ud-table th")).to_have_text(labels)
                expect(directory.locator(".ud-table")).to_contain_text("测试品牌")
                button("新增标签").click()
                page.get_by_placeholder("例如，试用意愿").fill("体验意愿")
                page.get_by_placeholder("每行一个选项，留空可自由填写").fill("愿意\n暂不")
                button("创建标签").click()
                expect(directory.locator(".ud-table th")).to_have_text(labels[:-1] + ["体验意愿", "操作"])
                users.first.click()
                button("添加标签").click()
                page.locator(".ud-tag-choice .ant-select").click()
                page.locator(".ant-select-item-option-content").get_by_text("体验意愿", exact=True).or_(
                    page.locator('.ant-select-item-option[title="体验意愿"]')
                ).first.click()
                page.locator(".ud-tag-form > .ant-select").click()
                page.locator('.ant-select-item-option[title="愿意"]').click()
                button("保存标签").click()
                expect(page.locator(".wb-profile")).to_contain_text("体验意愿 · 愿意")
                page.keyboard.press("Escape")
                expect(directory.locator(".ud-tag-value")).to_have_text("愿意")
                page.goto(f"http://127.0.0.1:{server.server_port}/ai/user-research?study=people")
                expect(directory.locator(".ud-table th")).to_have_text(labels[:-1] + ["体验意愿", "操作"])
                expect(directory.locator(".ud-tag-value")).to_have_text("愿意")
                button("列设置").click()
                button("恢复默认").click()
                button("保存为默认").click()
                expect(directory.locator(".ud-table th")).to_have_text(
                    ["用户档案", "年龄", "种族", "肤色", "职业", "国家", "操作"]
                )
                # Changing the effective department must not replay the operator's page.
                button("关闭工作台").click()
                expect(panel).not_to_be_visible()
                page.set_viewport_size({"width": 1360, "height": 870})
                app.extensions["research_access_identity"] = lambda uid: {
                    "user_id": uid, "department_names": ["品牌中心"],
                }

                def check_new_scope(route):
                    assert users.count() == 0
                    route.continue_()

                page.route("**/workbench/people", check_new_scope, times=1)
                with page.expect_response("**/workbench/people"):
                    page.locator(".research-shortcuts").get_by_text("用户管理").click()
                expect(directory.locator(".ud-table")).to_be_visible()
                expect(directory.locator(".ud-table")).not_to_contain_text("自报样例")
                expect(directory.locator(".ud-restricted").first).to_be_visible()
                expect(directory.get_by_text("新增标签", exact=True)).not_to_be_visible()
                button("关闭工作台").click()
                expect(panel).not_to_be_visible()
                app.extensions["research_access_identity"] = lambda uid: {
                    "user_id": uid, "department_names": [wb.AI],
                }
                with page.expect_response("**/workbench/people"):
                    page.locator(".research-shortcuts").get_by_text("用户管理").click()
                expect(panel.locator(".wb-toolbar .wb-scope")).to_contain_text("用研管理员")
                expect(directory.locator(".ud-table")).to_contain_text("自报样例")
                expect(directory.get_by_text("新增标签", exact=True)).to_be_visible()
                assert not errors, errors
                browser.close()
                print("Workbench browser QA passed")
        finally:
            server.shutdown()


if __name__ == "__main__":
    run()
