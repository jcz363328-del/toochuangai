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
            "department_names": [wb.TEAM, "品牌中心"],
        }
        with app.app_context():
            history = routes.ResearchHistory(routes.store())
            for title in [f"用户反馈第 {i} 期" for i in range(10)] + ["新手佩戴痛点", "弯弧梗睫毛的佩戴体验和用户偏好"]:
                turn, _ = history.begin("qa", title, {"kind": "", "source_ids": []})
                history.finish("qa", turn["id"], answer={
                    "mode": "no_evidence", "findings": [], "actions": [], "gaps": [], "sources": [],
                })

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
                people_url = f"http://127.0.0.1:{server.server_port}/ai/user-research?study=people"

                def button(name):
                    return page.get_by_role("button", name=name, exact=True)

                def tab(name):
                    page.locator(".wb-nav").get_by_text(name, exact=True).click()

                def check_history_scroll(side):
                    history_list = side.locator(".history-scroll")
                    expect(history_list.locator(".history-label").last).not_to_be_in_viewport()
                    history_list.hover()
                    fixed = side.locator(".wb-logo, .wb-nav, .sidebar-new, .history-search, .history-caption, .wb-return")
                    bounds = [item.bounding_box() for item in fixed.all()]
                    page.mouse.wheel(0, 2000)
                    expect(history_list.locator(".history-label").last).to_be_in_viewport()
                    expect(history_list.locator(".history-label").first).not_to_be_in_viewport()
                    assert history_list.evaluate("el => el.scrollTop > 0 && el.clientHeight >= 56")
                    assert side.locator(".wb-side-scroll").evaluate("el => el.scrollTop === 0 && el.scrollHeight <= el.clientHeight + 1")
                    assert bounds == [item.bounding_box() for item in fixed.all()]
                    history_list.evaluate("el => el.scrollTop = 0")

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
                page.goto(f"http://127.0.0.1:{server.server_port}/login-qa")
                panel = page.locator(".wb-shell")
                intro = page.locator(".research-intro")
                expect(intro).to_contain_text("用户档案暂时不可用")
                expect(panel).to_have_count(0)
                button("进入工作台").press("Enter")
                expect(panel.get_by_text("未找到工作台接口", exact=False)).to_be_visible()
                expect(page.get_by_text("登录状态失效", exact=False)).to_have_count(0)
                panel.get_by_role("button", name="刷新").click()
                expect(panel.get_by_role("heading", name="用户看板")).to_be_visible()
                nav = panel.locator(".wb-nav button")
                expect(nav.first).to_have_attribute("aria-label", "用户管理")
                expect(nav.first).to_have_attribute("aria-current", "page")
                expect(nav.nth(1)).to_have_attribute("aria-label", "用研助手")
                expect(page.locator(".ant-sender")).to_have_count(0)
                sidebar = panel.locator(".wb-side")
                status = sidebar.locator(".wb-status")
                expect(status.get_by_text("全部阶段", exact=True)).to_be_visible()
                expect(status.locator("b").first).not_to_have_text("—")
                original_side = sidebar.element_handle()
                initial_bounds = sidebar.bounding_box()
                menu_bounds = [item.bounding_box() for item in nav.all()]
                initial_status = status.inner_text()
                tab("用研助手")
                sender = page.locator(".ant-sender textarea")
                expect(sender).to_be_visible()
                expect(nav.nth(1)).to_have_attribute("aria-current", "page")
                assert original_side.evaluate("s => s === document.querySelector('.wb-side')")
                assert sidebar.bounding_box() == initial_bounds
                assert [item.bounding_box() for item in nav.all()] == menu_bounds
                expect(status).to_have_count(0)
                expect(page.locator(".history-sidebar")).to_have_count(0)
                conversations = sidebar.locator(".wb-history")
                expect(conversations.get_by_text("历史会话", exact=True)).to_be_visible()
                expect(conversations.locator(".history-label")).to_have_count(12)
                expect(panel.locator(".wb-toolbar")).not_to_contain_text("新会话")
                assert conversations.bounding_box()["y"] >= menu_bounds[-1]["y"] + menu_bounds[-1]["height"]
                check_history_scroll(sidebar)
                page.set_viewport_size({"width": 1360, "height": 568})
                check_history_scroll(sidebar)
                page.set_viewport_size({"width": 1360, "height": 870})
                output = ROOT / "outputs" / "research-board-upload-qa"
                output.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(output / "assistant-sidebar.png"), animations="disabled")
                search = conversations.get_by_role("textbox", name="搜索历史会话")
                search.fill("新手佩戴")
                expect(conversations.locator(".history-label")).to_have_count(1)
                conversations.locator(".history-label").click()
                expect(panel.locator(".question-bubble")).to_contain_text("新手佩戴痛点")
                search.fill("")
                expect(conversations.locator(".history-label")).to_have_count(12)
                conversations.get_by_role("button", name="新会话").click()
                expect(panel.locator(".question-bubble")).to_have_count(0)
                expect(conversations.locator(".ant-conversations-item-active")).to_have_count(0)
                sender.fill("未发送的助手草稿")
                tab("用户管理")
                expect(sender).not_to_be_visible()
                expect(nav.first).to_have_attribute("aria-current", "page")
                assert status.inner_text() == initial_status
                expect(conversations).to_have_count(0)
                button("收起导航").click()
                panel.locator('.wb-nav [aria-label="用研助手"]').click()
                expect(sender).to_have_value("未发送的助手草稿")
                expect(sidebar).to_have_class("wb-side is-folded")
                expect(conversations).not_to_be_visible()
                button("展开导航").click()
                expect(conversations).to_be_visible()
                page.reload()
                expect(sender).to_be_visible()
                expect(nav.nth(1)).to_have_attribute("aria-current", "page")
                expect(button("用户调研工作台")).to_have_count(0)
                expect(page.locator(".research-shortcuts")).to_have_count(0)
                page.goto(people_url)
                expect(panel.get_by_role("heading", name="用户看板")).to_be_visible()
                tab("调研看板")
                expect(panel.locator(".wb-board")).to_be_visible()
                expect(panel.locator(".wb-nav")).not_to_contain_text("调研台账")
                expect(panel.locator(".wb-nav")).not_to_contain_text("标签库")
                expect(panel.locator(".wb-nav")).not_to_contain_text("决策报告")
                cards_view = button("卡片视图")
                table_view = button("表格视图")
                expect(cards_view).to_have_attribute("aria-pressed", "true")
                expect(panel.locator(".ant-alert")).to_have_count(0)
                tab("提报需求")
                expect(panel.locator("select[name=department] option")).to_have_text(["品牌中心"])
                fill("title", "新手偏好测试")
                fill("details", "了解日常睫毛风格偏好")
                fill("budget", "100")
                fill("target_count", "10")
                page.locator('input[name="file"]').set_input_files(
                    {"name": "questions.txt", "mimeType": "text/plain", "buffer": "睫毛风格？\n是否愿意尝试新款？".encode()}
                )
                expect(panel.locator(".decision-check")).to_have_attribute("data-status", "insufficient")
                button("补问写入提纲").click()
                expect(panel.get_by_text("补充提纲（可编辑或清空）", exact=True)).to_be_visible()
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
                expect(page.locator(".wb-memo")).to_contain_text("有效样本较少")
                page.keyboard.press("Escape")
                tab("调研看板")
                sidebar = panel.locator(".wb-side")
                assert sidebar.bounding_box()["x"] < 2
                button("收起导航").click()
                expect(sidebar).to_have_class("wb-side is-folded")
                button("展开导航").click()
                sidebar.get_by_text("已完成", exact=True).click()
                tab("用研助手")
                expect(sender).to_be_visible()
                expect(sidebar.get_by_text("调研状态", exact=True)).not_to_be_visible()
                expect(conversations).to_be_visible()
                tab("调研看板")
                expect(sidebar.locator(".wb-status [aria-pressed=true]")).to_contain_text("已完成")
                expect(panel.locator(".wb-charts")).to_be_visible()
                expect(panel.locator(".wb-board .wb-report")).to_have_count(1)
                panel.locator(".wb-board .wb-report").click()
                expect(page.locator(".wb-memo")).to_contain_text("两种风格均有反馈")
                expect(page.locator(".wb-memo")).to_contain_text("【适用人群】")
                page.keyboard.press("Escape")
                table_view.click()
                expect(table_view).to_have_attribute("aria-pressed", "true")
                expect(panel.locator(".wb-charts")).to_be_visible()
                expect(panel.locator(".wb-current")).to_have_text("调研看板")
                expect(panel.get_by_label("状态", exact=True)).to_have_value("done")
                expect(page.locator(".ant-table").get_by_text("新手偏好测试")).to_be_visible()

                # Include historical studies without a readable snapshot, but not other material.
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
                        policy.assign(source_id, "彩妆品类事业部" if key == "paused" else "TK运营部", "qa")
                panel.get_by_role("button", name="刷新").click()
                table = panel.locator(".ant-table")
                expect(table.locator("tbody a")).to_have_count(1)
                expect(table.locator("tbody a")).to_contain_text("资料样例-complete")
                expect(table.get_by_text("新手偏好测试")).to_be_visible()
                sidebar.get_by_text("全部调研", exact=True).click()
                expect(table.locator("tbody a")).to_have_count(5)
                table.get_by_role("button", name="子主题 棕毛").click()
                expect(table.locator("tbody a")).to_have_count(1)
                expect(table.locator("tbody a")).to_contain_text("资料样例-collecting")
                panel.get_by_role("button", name="清空").click()
                panel.get_by_label("全部部门").select_option("品牌中心")
                expect(table.locator("tbody a")).to_have_count(0)
                expect(table.get_by_text("新手偏好测试")).to_be_visible()
                cards_view.click()
                expect(panel.get_by_label("全部部门")).to_have_value("品牌中心")
                expect(panel.locator(".wb-board .wb-report")).to_have_count(1)
                panel.get_by_role("button", name="清空").click()
                board = panel.locator(".wb-board")
                charts = panel.locator(".wb-charts")
                expect(charts).to_be_visible()
                assert charts.bounding_box()["y"] < panel.locator(".wb-filters").bounding_box()["y"] < board.bounding_box()["y"]
                expect(board.locator(".wb-report")).to_have_count(6)
                expect(board.locator('[data-stage="done"]')).to_have_count(2)
                active_card = board.locator('[data-stage="active"]')
                expect(active_card).to_contain_text("已提交 3 条")
                active_card.get_by_role("button", name="管理调研").click()
                button("设为已完成").click()
                page.locator(".ant-popconfirm .ant-btn-primary").click()
                expect(button("重新开启")).to_be_visible()
                expect(board.locator('[data-stage="done"]')).to_have_count(3)
                button("重新开启").click()
                page.locator(".ant-popconfirm .ant-btn-primary").click()
                expect(button("设为已完成")).to_be_visible()
                expect(active_card).to_be_visible()
                page.keyboard.press("Escape")
                expect(board.locator('[data-stage="paused"]')).to_contain_text("资料样例-paused")
                expect(board.locator('[data-stage="unknown"]')).to_contain_text("资料样例-interview")
                expect(charts.locator(".wb-donut strong")).to_have_text("6")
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
                search = panel.get_by_placeholder("搜索主题、需求或结论")
                search.fill("资料样例")
                panel.get_by_label("全部形式").select_option("问卷")
                panel.get_by_label("状态", exact=True).select_option("active")
                dates = panel.locator(".wb-dates input")
                dates.first.fill("2020-01-01")
                dates.last.fill("2099-12-31")
                table_view.click()
                expect(table.locator("tbody a")).to_contain_text("资料样例-collecting")
                expect(panel.locator(".wb-board-heading")).to_contain_text("匹配 1 项 · 共 6 项")
                expect(main_topic).to_have_value("簇毛")
                expect(subtopic).to_have_value("棕毛")
                expect(search).to_have_value("资料样例")
                expect(dates.first).to_have_value("2020-01-01")
                expect(dates.last).to_have_value("2099-12-31")
                expect(panel.get_by_label("全部形式")).to_have_value("问卷")
                expect(panel.get_by_label("状态", exact=True)).to_have_value("active")
                alerts = panel.get_by_role("checkbox", name="仅异常", exact=True)
                alerts.check()
                expect(board).to_contain_text("没有符合筛选条件的调研")
                cards_view.click()
                expect(alerts).to_be_checked()
                expect(board).to_contain_text("没有符合筛选条件的调研")
                alerts.uncheck()
                expect(active_card).to_be_visible()
                button("清空").click()
                main_topic.select_option("簇毛")
                subtopic.select_option("棕毛")
                board.get_by_role("button", name="子主题 棕毛", exact=True).click()
                expect(board.locator(".wb-report")).to_have_count(2)
                subtopic.select_option("套装")
                main_topic.select_option("用户画像")
                expect(subtopic).to_have_value("")
                expect(board.locator(".wb-report")).to_contain_text("资料样例-interview")
                main_topic.select_option("")
                subtopic.select_option(label="未填子主题")
                expect(board.locator(".wb-report")).to_have_count(2)
                expect(board.locator('[data-stage="paused"]')).to_contain_text("资料样例-paused")
                expect(board.locator('[data-stage="queued"]')).to_contain_text("资料样例-empty")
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
                expect(board.locator(".wb-source")).to_have_count(5)

                # A library failure should preserve real projects and explain the incomplete count.
                page.route("**/library?compact=1", lambda route: route.fulfill(status=403, json={}), times=1)
                panel.get_by_role("button", name="刷新").click()
                expect(panel.get_by_text("研究资料加载失败", exact=False)).to_be_visible()
                expect(board.locator(".wb-report")).to_have_count(1)
                expect(board.get_by_text("新手偏好测试")).to_be_visible()
                panel.get_by_role("button", name="刷新").click()
                expect(board.locator(".wb-source")).to_have_count(5)
                tab("用户管理")
                page.get_by_text("登记用户", exact=True).click()
                portrait_input = page.get_by_label("选择头像图片")
                avatar = page.get_by_alt_text("用户头像", exact=True)
                expect(portrait_input).to_be_hidden()
                with page.expect_file_chooser() as chooser:
                    page.get_by_text("上传头像", exact=True).click()
                chooser.value.set_files(ROOT / "static/branding/research-owl.png")
                expect(avatar).to_be_visible()
                expect(button("保存资料")).to_be_disabled()
                page.get_by_placeholder("每行一项", exact=False).fill(
                    "IG：case_two\n国家：测试地区\n来源品牌：测试品牌\n用户生命周期阶段：潜在用户\n"
                    "年龄段：25–34\n族裔：自报样例\n肤色：测试色号\n职业与用户角色：测试职业"
                )
                button("识别并预填").click()
                button("保存资料").click()
                expect(page.get_by_text("instagram　case_two")).to_be_visible()
                avatar.evaluate("img => img.decode()")
                first_url = avatar.get_attribute("src")
                assert "/workbench/image?id=" in first_url
                button("补充 / 修改").click()
                portrait_input.set_input_files({"name": "test.txt", "mimeType": "text/plain", "buffer": b"data"})
                expect(page.get_by_text("请选择 JPG、PNG 或 WebP 图片")).to_be_visible()
                portrait_input.set_input_files(ROOT / "static/branding/research-owl.png")
                button("保存资料").click()
                expect(button("补充 / 修改")).to_be_visible()
                avatar.evaluate("img => img.decode()")
                second_url = avatar.get_attribute("src")
                assert first_url != second_url and "/workbench/image?id=" in second_url
                button("补充 / 修改").click()
                button("移除头像").click()
                expect(avatar).to_have_count(0)
                button("撤销更改").click()
                expect(avatar).to_be_visible()
                button("移除头像").click()
                button("保存资料").click()
                expect(button("补充 / 修改")).to_be_visible()
                expect(avatar).to_have_count(0)
                page.keyboard.press("Escape")
                # The whole welcome scene enters the directory, with no profile or mode controls.
                page.goto(f"http://127.0.0.1:{server.server_port}/ai/user-research")
                expect(intro.locator(".vl-room")).to_have_attribute("data-ready", "true")
                expect(intro.locator(".vl-total strong")).to_have_text("2")
                expect(intro.locator(".vl-room")).to_have_css("height", "870px")
                expect(intro.locator(".vl-foot, .vl-links")).to_have_count(0)
                expect(intro.get_by_role("button")).to_have_count(1)
                expect(panel).to_have_count(0)
                page.mouse.click(680, 435)
                expect(intro).to_have_count(0)
                expect(panel.get_by_role("heading", name="用户看板")).to_be_visible()
                expect(page.locator(".wb-profile-head")).to_have_count(0)
                directory = panel.locator(".ud")
                users = directory.locator(".ud-person")
                expect(users).to_have_count(2)
                expect(directory.locator(".ud-table th")).to_have_text(
                    ["用户档案", "年龄", "种族", "肤色", "职业", "国家", "操作"]
                )
                dashboard = directory.locator(".ud-dashboard")
                expect(dashboard.locator(".wb-donut strong")).to_have_text("2")
                sky = dashboard.locator(".ud-sky")
                expect(sky.locator(".vl-total strong")).to_have_text("2")
                expect(sky.locator(".vl-member")).to_have_count(2)
                expect(sky).not_to_contain_text("case_two")
                expect(sky).not_to_contain_text("自报样例")
                sky.get_by_role("button", name="暂停动效").click()
                page.set_viewport_size({"width": 2376, "height": 1139})
                expect(panel.locator(".wb-layout")).to_have_css("width", "2376px")
                for toggle in ("收起导航", "展开导航"):
                    assert directory.evaluate("""el => {
                        const area = el.closest('.wb-scroll');
                        const gap = el.getBoundingClientRect().left - area.getBoundingClientRect().left;
                        return gap > 0 && gap <= 32 && Math.abs(area.clientWidth - el.clientWidth - 2 * gap) <= 1
                            && area.scrollWidth <= area.clientWidth + 1;
                    }""")
                    button(toggle).click()
                page.set_viewport_size({"width": 1360, "height": 870})
                expect(panel.locator(".wb-layout")).to_have_css("width", "1360px")
                sky.get_by_role("button", name="散开", exact=True).click()
                expect(sky.locator(".vl-room")).to_have_attribute("data-mode", "scatter")
                sky.get_by_role("button", name="词云", exact=True).click()
                word = sky.locator(".vl-word").first
                expected_count = word.locator("small").inner_text()
                word.click()
                expect(sky.locator('.vl-word[aria-pressed="true"]')).to_have_count(1)
                expect(sky.locator(".vl-total strong")).to_have_text(expected_count)
                word.click()
                expect(sky.locator(".vl-total strong")).to_have_text("2")
                sky.get_by_role("button", name="人像", exact=True).click()
                sky.locator(".vl-member").first.click()
                expect(page.locator(".wb-profile-head")).to_be_visible()
                page.keyboard.press("Escape")
                sky.get_by_role("button", name="收起用户沉淀").click()
                expect(sky.locator(".vl-field")).to_have_count(0)
                # Missing visual assets must not prevent searching or opening profiles.
                page.route("**/assets/portrait-points-*.bin", lambda route: route.abort(), times=1)
                sky.get_by_role("button", name="展开用户沉淀").click()
                expect(sky.get_by_text("重试动效")).to_be_visible()
                expect(users).to_have_count(2)
                sky.get_by_text("重试动效").click()
                expect(sky.locator(".vl-member")).to_have_count(2)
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
                expect(board.locator(".wb-report")).to_have_count(6)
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
                page.goto(people_url)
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
                # The tag dictionary is independent of the directory's selected columns.
                expect(directory.get_by_text("新增标签", exact=True)).not_to_be_visible()
                button("标签管理").click()
                manager = page.locator(".ud-tag-manager")
                search = manager.get_by_label("搜索标签")
                expect(search).to_be_visible()
                search.fill("睫风")
                button("睫毛风格偏好").click()
                expect(manager.locator(".ud-tag-details")).to_contain_text("Which lash style do you prefer")
                search.fill("ＬＡＳＨ-style")
                expect(button("睫毛风格偏好")).to_be_visible()
                button("编辑睫毛风格偏好").click()
                name = page.get_by_placeholder("例如，试用意愿")
                aliases = page.get_by_placeholder("每行一条，导入问卷时用于匹配")
                expect(name).to_have_attribute("readonly", "")
                expect(aliases).to_be_editable()
                page.locator(".ant-modal-close").click()
                search.fill("种族")
                expect(button("族裔")).to_contain_text("保密")
                expect(button("编辑族裔")).to_have_count(0)
                search.fill("不存在的测试标签")
                button("查看全部标签").click()
                expect(search).to_have_value("")
                page.set_viewport_size({"width": 375, "height": 800})
                expect(button("新增标签")).to_be_visible()
                expect(manager.locator(".ant-drawer-section")).to_be_in_viewport(ratio=1)
                assert manager.locator(".ant-drawer-body").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                button("新增标签").click()
                name.fill("睫 毛 风格-偏好")
                expect(button("创建标签")).to_be_disabled()
                expect(page.locator(".ud-tag-matches")).to_contain_text("睫毛风格偏好")
                name.fill("睫风")
                expect(page.locator(".ud-tag-matches")).to_contain_text("相似标签")
                expect(button("创建标签")).to_be_enabled()
                name.fill("试用体验意愿")
                aliases.fill("WHICH Lash-Style do you prefer?")
                expect(button("创建标签")).to_be_disabled()
                aliases.fill("愿意体验吗")
                page.set_viewport_size({"width": 1360, "height": 870})
                page.get_by_placeholder("每行一个选项，留空可自由填写").fill("愿意\n暂不")
                button("创建标签").click()
                expect(manager.locator(".ud-tag-details")).to_contain_text("愿意体验吗")
                search.fill("暂不")
                expect(button("试用体验意愿")).to_contain_text("标签选项")
                button("编辑试用体验意愿").click()
                name.fill("所在国家")
                expect(button("保存修改")).to_be_disabled()
                name.fill("体验意愿")
                aliases.fill("是否想要体验")
                button("保存修改").click()
                expect(manager.locator(".ud-tag-details")).to_contain_text("是否想要体验")
                search.fill("自定义 想体")
                expect(button("体验意愿")).to_be_visible()
                search.fill("")
                manager.get_by_text("自定义 1", exact=True).click()
                expect(manager.locator(".ud-tag-item")).to_have_count(1)
                expect(button("体验意愿")).to_be_visible()
                manager.get_by_text("内置 ", exact=False).first.click()
                expect(button("体验意愿")).not_to_be_visible()
                expect(button("睫毛风格偏好")).to_be_visible()
                manager.locator(".ant-drawer-close").click()
                expect(manager).not_to_be_visible()
                expect(directory.locator(".ud-table th")).to_have_text(labels[:-1] + ["体验意愿", "操作"])
                users.first.click()
                button("添加标签").click()
                button("新增标签").click()
                name.fill("是否想要体验")
                expect(button("创建标签")).to_be_disabled()
                page.locator(".ud-tag-matches summary").click()
                button("使用已有标签").click()
                expect(page.locator(".ud-tag-choice")).to_contain_text("体验意愿")
                page.locator(".ud-tag-choice .ant-select").click()
                page.locator(".ud-tag-choice input").fill("想体")
                page.locator(".ant-select-item-option-content").get_by_text("体验意愿", exact=True).or_(
                    page.locator('.ant-select-item-option[title="体验意愿"]')
                ).first.click()
                page.locator(".ud-tag-form > .ant-select").click()
                page.locator('.ant-select-item-option[title="愿意"]').click()
                button("保存标签").click()
                expect(page.locator(".wb-profile")).to_contain_text("体验意愿 · 愿意")
                page.keyboard.press("Escape")
                expect(directory.locator(".ud-tag-value")).to_have_text("愿意")
                page.goto(people_url)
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
                    "user_id": uid, "department_names": ["TK运营部"],
                }

                def check_new_scope(route):
                    assert users.count() == 0
                    route.continue_()

                page.route("**/workbench/people", check_new_scope, times=1)
                with page.expect_response("**/workbench/people"):
                    page.goto(people_url)
                expect(directory.locator(".ud-table")).to_be_visible()
                expect(directory.locator(".ud-table")).not_to_contain_text("自报样例")
                expect(dashboard.get_by_role("button", name="按族裔查看")).to_have_count(0)
                expect(dashboard).not_to_contain_text("自报样例")
                expect(directory.locator(".ud-restricted").first).to_be_visible()
                expect(directory.get_by_text("标签管理", exact=True)).not_to_be_visible()
                tab("调研看板")
                expect(board.locator(".wb-source")).to_have_count(4)
                expect(board.get_by_role("button", name="管理调研")).to_have_count(0)
                expect(board).not_to_contain_text("资料样例-paused")
                expect(main_topic).not_to_contain_text("授权主题")
                button("关闭工作台").click()
                expect(panel).not_to_be_visible()
                with patch.object(wb.Actor, "_personal_column_grant", True):
                    page.goto(people_url)
                    expect(panel.locator(".wb-scope")).to_contain_text("用户保密列只读")
                    expect(directory.locator(".ud-table")).to_contain_text("自报样例")
                    expect(button("标签管理")).to_have_count(0)
                    expect(button("登记用户")).to_have_count(0)
                    expect(button("权限管理")).to_have_count(0)
                    button("关闭工作台").click()
                    expect(panel).not_to_be_visible()
                app.extensions["research_access_identity"] = lambda uid: {
                    "user_id": uid, "department_names": [wb.AI],
                }
                with page.expect_response("**/workbench/people"):
                    page.goto(people_url)
                expect(panel.locator(".wb-toolbar .wb-scope")).to_contain_text("用研管理员")
                expect(directory.locator(".ud-table")).to_contain_text("自报样例")
                expect(directory.get_by_text("标签管理", exact=True)).to_be_visible()

                # Statistics include matches beyond the first batch. Scrolling appends
                # rows, and changing filters discards every row of the old query.
                with factory() as db:
                    owner = wb.Actor("qa", {wb.TEAM: "qa"})
                    for index in range(32):
                        people.save_user(db, owner, {"fields": {"C": f"scroll_{index}", "BQ": "连续加载品牌"}})
                panel.get_by_role("button", name="刷新").click()
                expect(users).to_have_count(30)
                expect(dashboard.locator(".wb-donut strong")).to_have_text("35")
                expect(sky.locator(".vl-total strong")).to_have_text("35")
                # The background must resolve real records outside the first
                # table page, without appending pages or treating drags as clicks.
                sky.get_by_role("button", name="暂停动效").click()
                sky.get_by_role("button", name="散开", exact=True).click()
                field = sky.locator(".vl-field")
                field.focus()
                field.press("ArrowLeft")
                hint = sky.locator(".vl-card-hint")
                expect(hint).to_be_visible()
                with page.expect_response("**/workbench/people") as lookup:
                    field.press("Enter")
                request_body = lookup.value.request.post_data_json
                assert request_body["size"] == 1 and request_body["offset"] >= 30
                expected_id = lookup.value.json()["rows"][0]["id"]
                expect(page.locator(".wb-profile-head")).to_contain_text(expected_id)
                page.keyboard.press("Escape")
                expect(page.locator(".wb-profile-head")).not_to_be_visible()
                expect(users).to_have_count(30)
                sky.get_by_role("button", name="人像", exact=True).click()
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
                expect(reports).to_have_count(22)
                expect(board.locator(".ant-pagination")).to_have_count(0)
                main_topic.select_option("连续展示")
                expect(reports).to_have_count(16)
                expect(board.locator(".wb-board-heading")).to_contain_text("匹配 16 项 · 共 22 项")
                page.set_viewport_size({"width": 375, "height": 800})
                expect(panel.get_by_role("button", name="展开筛选")).to_be_visible()
                expect(reports).to_have_count(16)
                table_view.click()
                expect(table.locator("tbody a")).to_have_count(10)
                expect(board.locator(".ant-pagination")).to_be_visible()
                expect(board.locator(".wb-board-heading")).to_contain_text("匹配 16 项 · 共 22 项")
                assert panel.locator(".wb-scroll").evaluate("x=>x.scrollWidth<=x.clientWidth+1")
                cards_view.click()
                expect(reports).to_have_count(16)
                expect(main_topic).to_have_value("连续展示")
                reports.last.scroll_into_view_if_needed()
                expect(panel.locator(".wb-filters")).to_be_in_viewport()
                panel.get_by_placeholder("搜索主题、需求或结论").fill("连续展示-15")
                expect(reports).to_have_count(1)
                expect(reports.first).to_be_in_viewport()
                panel.get_by_placeholder("搜索主题、需求或结论").fill("")
                board.get_by_role("button", name="取消筛选 主主题 · 连续展示").click()
                expect(reports).to_have_count(22)
                expect(board.locator(".ant-pagination")).to_have_count(0)
                # A private read grant on its own allows lookup, never creation or editing.
                def readonly_tags(route):
                    response = route.fetch()
                    overview = response.json()
                    overview.update(operator=False, workbench_admin=False, can_add_tags=False)
                    route.fulfill(response=response, json=overview)

                page.route("**/workbench/overview*", readonly_tags)
                page.goto(people_url)
                button("标签管理").click()
                search.fill("体验意愿")
                button("体验意愿").click()
                expect(manager.locator(".ud-tag-details")).to_contain_text("是否想要体验")
                expect(button("新增标签")).to_have_count(0)
                expect(button("编辑体验意愿")).to_have_count(0)
                page.unroute("**/workbench/overview*")
                for dept in ("董事会", wb.TEAM):
                    app.extensions["research_access_identity"] = lambda uid, dept=dept: {
                        "user_id": uid, "department_names": [dept],
                    }
                    page.goto(f"http://127.0.0.1:{server.server_port}/ai/user-research")
                    expect(intro.locator(".vl-links, .vl-foot")).to_have_count(0)
                    button("进入工作台").locator("span").first.click()
                    expect(panel.get_by_role("heading", name="用户看板")).to_be_visible()
                    button("打开导航").click()
                    expect(button("关闭导航")).to_be_visible()
                    expect(button("决策报告")).to_have_count(0)
                    expect(button("提报需求")).to_have_count(1 if dept == "董事会" else 0)
                    expect(button("权限管理")).to_have_count(1 if dept == wb.TEAM else 0)
                    if dept == wb.TEAM:
                        tab("权限管理")
                        expect(panel.locator(".managed-library")).to_be_visible()
                        expect(panel.get_by_role("tab", name="权限控制台")).to_be_visible()
                        button("打开导航").click()
                    tab("用研助手")
                    expect(sender).to_be_visible()
                    expect(button("关闭导航")).not_to_be_visible()
                    expect(button("打开导航")).to_be_visible()
                    assert panel.locator(".wb-toolbar").evaluate("t => t.scrollWidth <= t.clientWidth + 1")
                    expect(button("用户调研工作台")).to_have_count(0)
                    button("打开导航").click()
                    history_menu = page.locator(".wb-menu .wb-history")
                    expect(history_menu.get_by_text("历史会话", exact=True)).to_be_visible()
                    check_history_scroll(page.locator(".wb-menu .wb-side"))
                    history_menu.locator(".history-label").first.click()
                    expect(button("关闭导航")).not_to_be_visible()
                    expect(panel.locator(".question-bubble")).to_contain_text("弯弧梗睫毛")
                    button("打开导航").click()
                    history_menu.get_by_role("button", name="新会话").click()
                    expect(button("关闭导航")).not_to_be_visible()
                    expect(panel.locator(".question-bubble")).to_have_count(0)
                    button("打开导航").click()
                    tab("调研看板")
                    expect(button("关闭导航")).not_to_be_visible()
                    expect(panel.locator(".wb-board")).to_be_visible()
                    if dept == "董事会":
                        panel.get_by_text("提报调研", exact=True).click()
                        expect(panel.locator("select[name=department] option")).to_have_text(["董事会"])
                        expect(button("智能查重")).to_be_visible()
                    else:
                        expect(panel.get_by_text("提报调研", exact=True)).to_have_count(0)
                app.extensions["research_access_identity"] = lambda uid: {
                    "user_id": uid, "department_names": ["总经办"],
                }
                page.goto(people_url)
                expect(page.locator("select[name=department] option")).to_have_text(["总经办"])
                expect(button("智能查重")).to_have_count(0)
                expect(page.locator(".wb-nav, .ud-table, .wb-board, .research-shortcuts")).to_have_count(0)
                fill("title", "总经办提报测试")
                fill("details", "仅验证表单")
                page.locator("select[name=kind]").select_option("深访")
                fill("budget", "0")
                fill("target_count", "2")
                button("提交需求").click()
                expect(page.get_by_text("提报成功", exact=False)).to_be_visible()
                button("继续提报").click()
                expect(page.locator("input[name=title]")).to_have_value("")
                assert not errors, errors
                browser.close()
                print("Workbench browser QA passed")
        finally:
            server.shutdown()


if __name__ == "__main__":
    run()
