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
from test_research_workbench import isolated, people, routes, wb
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
                expect(panel.locator(".wb-charts")).to_be_visible()
                expect(panel.locator(".wb-board .wb-report")).to_have_count(1)
                tab("调研台账")
                expect(panel.get_by_label("状态", exact=True)).to_have_value("done")
                expect(page.locator(".ant-table").get_by_text("新手偏好测试")).to_be_visible()

                # Saved sources have their own access scope, stages and counts. Never turn them
                # into editable projects or count other materials and unavailable records.
                with app.app_context():
                    store = routes.store()
                    policy = routes.ResearchAccess(store)
                    for key, kind, stage in [
                        ("complete", "调研", "已完成（本次导出 3 条）"),
                        ("collecting", "调研", "进行中"),
                        ("paused", "调研", "已暂停"),
                        ("interview", "深访", ""),
                        ("other", "搜集", "已完成"),
                        ("empty", "调研", "排队中"),
                    ]:
                        source_id = store.save(
                            title=f"资料样例-{key}", url=f"https://example.org/{key}", kind=kind,
                            stage=stage, content="测试正文" if key != "empty" else "",
                            topic={"collecting": "簇毛", "complete": "簇毛", "paused": "授权主题",
                                   "interview": "用户画像"}.get(key, ""),
                            subtopic={"collecting": "棕毛", "complete": "套装", "interview": "私域用户"}.get(key, ""),
                            metadata={"format": "bitable", "tables": [{"name": "问卷结果", "records": 3}]},
                        )
                        policy.override_source(source_id, "LKK" if key == "paused" else "COMMON", "qa")
                panel.get_by_role("button", name="刷新").click()
                table = panel.locator(".ant-table")
                expect(table.locator("tbody a")).to_have_count(1)
                expect(table.locator("tbody a")).to_contain_text("资料样例-complete")
                expect(table.get_by_text("新手偏好测试")).to_be_visible()
                sidebar.get_by_text("全部调研", exact=True).click()
                expect(table.locator("tbody a")).to_have_count(4)
                table.get_by_role("button", name="子主题 棕毛").click()
                expect(table.locator("tbody a")).to_have_count(1)
                expect(table.locator("tbody a")).to_contain_text("资料样例-collecting")
                panel.get_by_role("button", name="清空").click()
                panel.get_by_label("全部部门").select_option(wb.TEAM)
                expect(table.locator("tbody a")).to_have_count(0)
                expect(table.get_by_text("新手偏好测试")).to_be_visible()
                panel.get_by_role("button", name="清空").click()
                tab("调研看板")
                board = panel.locator(".wb-board")
                charts = panel.locator(".wb-charts")
                expect(charts).to_be_visible()
                assert charts.bounding_box()["y"] < panel.locator(".wb-filters").bounding_box()["y"] < board.bounding_box()["y"]
                expect(board.locator(".wb-report")).to_have_count(5)
                expect(board.locator('[data-stage="done"]')).to_have_count(2)
                active_card = board.locator('[data-stage="active"]')
                expect(active_card).to_contain_text("已提交 3 条")
                expect(board.locator('[data-stage="paused"]')).to_contain_text("资料样例-paused")
                expect(board.locator('[data-stage="unknown"]')).to_contain_text("资料样例-interview")
                expect(charts.locator(".wb-donut strong")).to_have_text("5")
                charts.get_by_role("button", name="筛选状态 已完成").click()
                expect(board.locator(".wb-report")).to_have_count(2)
                expect(charts.locator(".wb-bars b")).to_have_text("1")
                charts.get_by_role("button", name="筛选主主题 簇毛").click()
                expect(board.locator(".wb-report")).to_have_count(1)
                expect(board.locator(".wb-report")).to_contain_text("资料样例-complete")
                charts.get_by_role("button", name="全部状态").click()
                expect(board.locator(".wb-report")).to_have_count(2)
                charts.get_by_role("button", name="子主题", exact=True).click()
                charts.get_by_role("button", name="筛选子主题 棕毛").click()
                expect(board.locator(".wb-report")).to_have_count(1)
                expect(active_card).to_be_visible()
                panel.get_by_role("button", name="清空").click()
                expect(board.locator(".wb-source .wb-meter")).to_have_count(0)
                active_card.get_by_role("button", name="主主题 簇毛").click()
                main_topic = panel.get_by_label("全部主主题")
                subtopic = panel.get_by_label("全部子主题")
                expect(main_topic).to_have_value("簇毛")
                expect(board.locator(".wb-report")).to_have_count(2)
                assert set(subtopic.locator("option").all_text_contents()) == {"全部子主题", "棕毛", "套装"}
                subtopic.select_option("棕毛")
                expect(board.locator(".wb-report")).to_have_count(1)
                board.get_by_role("button", name="子主题 棕毛", exact=True).click()
                expect(board.locator(".wb-report")).to_have_count(2)
                subtopic.select_option("套装")
                main_topic.select_option("用户画像")
                expect(subtopic).to_have_value("")
                expect(board.locator(".wb-report")).to_contain_text("资料样例-interview")
                main_topic.select_option("")
                subtopic.select_option(label="未填子主题")
                expect(board.locator(".wb-report")).to_contain_text("资料样例-paused")
                panel.get_by_role("button", name="清空").click()
                panel.get_by_placeholder("搜索主题、需求或结论").fill("棕毛")
                expect(board.locator(".wb-report")).to_have_count(1)
                with page.expect_popup() as popup:
                    board.locator(".wb-source a").click()
                expect(popup.value.locator("body")).to_contain_text("测试正文")
                popup.value.close()
                panel.get_by_role("button", name="清空").click()
                panel.get_by_label("全部形式").select_option("深访")
                expect(board.locator(".wb-report")).to_have_count(1)
                expect(board.locator(".wb-report")).to_contain_text("资料样例-interview")
                panel.get_by_role("button", name="清空").click()
                expect(board.locator(".wb-source")).to_have_count(4)

                # A library failure should preserve real projects and explain the incomplete count.
                page.route("**/library?compact=1", lambda route: route.fulfill(status=403, json={}), times=1)
                panel.get_by_role("button", name="刷新").click()
                expect(panel.get_by_text("研究资料加载失败", exact=False)).to_be_visible()
                expect(board.locator(".wb-report")).to_have_count(1)
                expect(board.get_by_text("新手偏好测试")).to_be_visible()
                panel.get_by_role("button", name="刷新").click()
                expect(board.locator(".wb-source")).to_have_count(4)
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
                dashboard = directory.locator(".ud-dashboard")
                expect(dashboard.locator(".wb-donut strong")).to_have_text("2")
                expect(directory.locator(".ant-pagination")).to_have_count(0)
                assert dashboard.bounding_box()["y"] < directory.locator(".ud-tools").bounding_box()["y"]
                dashboard.get_by_role("button", name="筛选年龄段 25–34").click()
                expect(users).to_have_count(1)
                expect(dashboard.locator(".metric-all strong")).to_have_text("1")
                expect(dashboard.locator(".metric-preference strong")).to_have_text("0")
                expect(directory.locator(".ud-count")).to_contain_text("年龄段 · 25–34")
                dashboard.get_by_role("button", name="按族裔查看").click()
                expect(dashboard.locator('[data-group="profile"]')).to_contain_text("自报样例")
                directory.get_by_role("button", name="清除年龄段").click()
                expect(users).to_have_count(2)
                dashboard.get_by_role("button", name="按睫毛风格查看").click()
                dashboard.get_by_role("button", name="筛选未记录睫毛风格").click()
                expect(users).to_have_count(1)
                expect(directory.locator(".ud-table")).to_contain_text("测试地区")
                expect(dashboard.locator(".wb-donut strong")).to_have_text("1")
                directory.get_by_role("button", name="重置筛选").click()
                expect(users).to_have_count(2)
                dashboard.get_by_role("button", name="筛选用户阶段 潜在用户").click()
                expect(users).to_have_count(1)
                dashboard.get_by_role("button", name="全部阶段").click()
                expect(users).to_have_count(2)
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
                dashboard.get_by_role("button", name="基础画像", exact=True).click()
                expect(dashboard.locator('[data-group="profile"]')).to_be_visible()
                expect(dashboard.locator(".wb-status-chart")).not_to_be_visible()
                dashboard.get_by_role("button", name="品牌与偏好", exact=True).click()
                expect(dashboard.locator('[data-group="preference"]')).to_be_visible()
                assert panel.locator(".wb-scroll").evaluate("x=>x.scrollWidth<=x.clientWidth+1")
                button("打开导航").click()
                expect(page.locator(".wb-menu .wb-status")).to_be_visible()
                expect(panel.locator(".wb-layout")).to_have_css("width", "375px")
                expect(page.locator(".wb-menu .wb-scope")).to_contain_text("用户部经办人")
                tab("调研看板")
                expect(board.locator(".wb-report")).to_have_count(5)
                expect(board.locator(".wb-source").first).to_be_visible()
                charts.locator(".wb-chart-picker").get_by_text("主题分布").click()
                expect(charts.locator(".wb-topic-chart")).to_be_visible()
                expect(charts.locator(".wb-status-chart")).not_to_be_visible()
                expect(main_topic).not_to_be_visible()
                panel.get_by_role("button", name="展开筛选", exact=True).click()
                expect(main_topic).to_be_visible()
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
                modal.locator(".ant-btn-primary:not(.ant-btn-loading)").click()
                expect(modal).not_to_be_visible()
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
                expect(dashboard.get_by_role("button", name="按族裔查看")).to_have_count(0)
                expect(dashboard).not_to_contain_text("自报样例")
                expect(directory.locator(".ud-restricted").first).to_be_visible()
                expect(directory.get_by_text("新增标签", exact=True)).not_to_be_visible()
                tab("调研看板")
                expect(board.locator(".wb-source")).to_have_count(3)
                expect(board).not_to_contain_text("资料样例-paused")
                expect(main_topic).not_to_contain_text("授权主题")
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

                # Statistics include matches beyond the first batch. Scrolling appends
                # rows, and changing filters discards every row of the old query.
                with factory() as db:
                    owner = wb.Actor("qa", {wb.TEAM: "qa"})
                    for index in range(32):
                        people.save_user(db, owner, {"fields": {"C": f"scroll_{index}", "BQ": "连续加载品牌"}})
                panel.get_by_role("button", name="刷新").click()
                expect(users).to_have_count(30)
                expect(dashboard.locator(".wb-donut strong")).to_have_text("35")
                directory.locator(".ud-tail").scroll_into_view_if_needed()
                expect(users).to_have_count(35)
                expect(directory.locator(".ud-tools")).to_be_in_viewport()
                directory.get_by_role("button", name="回到看板").click()
                dashboard.get_by_role("button", name="按来源品牌查看").click()
                dashboard.get_by_role("button", name="筛选来源品牌 测试品牌").click()
                expect(users).to_have_count(1)
                expect(directory.locator(".ud-table")).to_contain_text("自报样例")

                # All matches remain in one grid, even beyond the former desktop and mobile page sizes.
                for index in range(16):
                    store.save(title=f"连续展示-{index:02d}", url=f"https://example.org/grid{index}",
                               kind="深访", topic="连续展示", stage="已完成", content="测试正文")
                tab("调研看板")
                reports = board.locator(".wb-report")
                expect(reports).to_have_count(21)
                expect(board.locator(".ant-pagination")).to_have_count(0)
                main_topic.select_option("连续展示")
                expect(reports).to_have_count(16)
                expect(board.locator(".wb-board-heading")).to_contain_text("匹配 16 项 · 共 21 项")
                page.set_viewport_size({"width": 375, "height": 800})
                expect(panel.get_by_role("button", name="展开筛选")).to_be_visible()
                expect(reports).to_have_count(16)
                reports.last.scroll_into_view_if_needed()
                expect(panel.locator(".wb-filters")).to_be_in_viewport()
                panel.get_by_placeholder("搜索主题、需求或结论").fill("连续展示-15")
                expect(reports).to_have_count(1)
                expect(reports.first).to_be_in_viewport()
                panel.get_by_placeholder("搜索主题、需求或结论").fill("")
                board.get_by_role("button", name="取消筛选 主主题 · 连续展示").click()
                expect(reports).to_have_count(21)
                expect(board.locator(".ant-pagination")).to_have_count(0)
                assert not errors, errors
                browser.close()
                print("Workbench browser QA passed")
        finally:
            server.shutdown()


if __name__ == "__main__":
    run()
