"""Isolated Chromium smoke test for the production staged answer protocol."""
from browser_qa import (Flask, ROOT, QuietHandler, routes, KnowledgeStore, ResearchAccess,
                        redirect, session, make_server, threading, json, tempfile, sync_playwright,
                        patch, expect, Path, time)
from Department.流程与AI部.research_feishu import FeishuResearchReader
from unittest.mock import Mock


def run():
    with tempfile.TemporaryDirectory() as tmp:
        app = Flask(__name__, template_folder=str(ROOT / "templates"), static_folder=str(ROOT / "static"))
        app.secret_key = "qa"
        app.config["RESEARCH_KNOWLEDGE_PATH"] = str(Path(tmp) / "test.sqlite")
        app.extensions["research_access_identity"] = lambda owner: {"user_id": owner, "department_names": ["流程与AI部"]}
        app.register_blueprint(routes.research_agent_bp)
        app.add_url_rule("/ai_modules", "ai_modules", lambda: "AI")
        app.add_url_rule("/login", "feishu_auth", lambda: "login")
        store = KnowledgeStore(app.config["RESEARCH_KNOWLEDGE_PATH"])
        reader = FeishuResearchReader(lambda: "qa")
        reader.pages = Mock(side_effect=[
            [{"table_id": "t1", "name": "问卷"}],
            [{"field_name": "最在意的妆效", "type": 3}, {"field_name": "使用场景", "type": 4}],
            [{"fields": {"最在意的妆效": "自然", "使用场景": ["日常", "通勤"]}}] * 6
            + [{"fields": {"最在意的妆效": "遮瑕"}}] * 4])
        content, metadata = reader.read_base("test", "https://a.feishu.cn/base/test")
        store.save(title="粉底液选购测试", url="https://a.feishu.cn/base/test", kind="调研",
                   content=content, metadata=metadata, stage="已完成")
        store.save(title="假睫毛新手研究", url="https://a.feishu.cn/docx/other", kind="深访", content="轻松上手")
        ResearchAccess(store).sync_groups([{"source_id": row["id"], "project_group": "COMMON"} for row in store.sources()])
        release, detail = threading.Event(), threading.Event()

        @app.get("/qa")
        def login():
            session["feishu_user_id"] = "qa"
            return redirect("/ai/user-research?view=assistant")

        def provider(messages, progress, *, budget):
            data = json.loads(messages[1]["content"])
            if "无关话题" in data["question"]:
                if "titles" in data:
                    return '{"findings":[{"select":[],"intent":"research"}]}'
                return '{"findings":[{"overview":"暂无直接研究。"}]}'
            if "titles" in data:
                selected = next(int(i) for i, row in data["titles"].items() if "粉底液" in row[0])
                out = {"findings": [{"select": [selected], "focus": "核对新手选择粉底时关注的妆效"}]}
                time.sleep(.65)
            elif "studies" in data:
                study = data["studies"][0]
                out = {"findings": [{"overview": "问卷可以回答妆效偏好，还需核对各选项占比。"},
                                    {"id": study["id"], "fit": "direct", "summary": "比较自然和遮瑕两种妆效。", "note": "不能据此推断购买率。"}],
                       "read": [{"id": study["id"], "fields": ["2", "1"]}]}
                # Publish the direct study alongside the overview before the reading plan arrives.
                progress('{"findings":' + json.dumps(out["findings"], ensure_ascii=False))
                assert release.wait(25)
            else:
                out = {"findings": [{"e": ["E2"], "f": "自然妆效占 60.0%（6/10 条）。", "a": "对照两种妆效开展试用。"}],
                       "audience": "本题实际作答者", "questions": ["试用后会改变选择吗？"]}
                assert detail.wait(25)
            raw = json.dumps(out, ensure_ascii=False)
            progress(raw)
            return raw

        app.extensions["research_chat_staged"] = provider
        server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=QuietHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with patch.object(routes.permission_manager, "check_user_permission", return_value=(True, "qa")), sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page(viewport={"width": 1320, "height": 920})
                # Exercise the real copy buttons without overwriting the desktop clipboard.
                page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
                    value: { writeText: async text => { window.copied = text } }
                })""")
                errors = []
                submitted = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: submitted.append(r.post_data_json["question"])
                        if r.url.endswith("/api/ai/user-research/analyze") else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/qa")
                expect(page.get_by_role("button", name="详细模式", exact=True)).to_have_attribute("aria-pressed", "true")
                sender = page.locator(".ant-sender textarea")
                sender.fill("   ")
                sender.press("Enter")
                sender.fill("新手怎么选择粉底液？")
                sender.dispatch_event("compositionstart")
                sender.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
                sender.dispatch_event("compositionend")
                sender.dispatch_event("keydown", {"key": "Enter", "keyCode": 229})
                sender.dispatch_event("keydown", {"key": "Enter", "repeat": True})
                sender.press("Shift+Enter")
                page.keyboard.insert_text("哪种妆效更受欢迎？")
                question = "新手怎么选择粉底液？\n哪种妆效更受欢迎？"
                expect(sender).to_have_value(question)
                assert not submitted
                sender.press("Enter")
                expect(page.locator(".stage-track")).to_contain_text("筛选标题")
                expect(sender).to_be_disabled()
                assert submitted == [question]
                page.get_by_role("button", name="复制问题").click()
                expect(page.get_by_text("问题已复制", exact=True)).to_be_visible()
                assert page.evaluate("window.copied") == question
                expect(page.locator(".stage-overview")).to_contain_text("还需核对")
                expect(page.locator(".answer-lead")).to_have_count(0)
                page.reload()
                expect(page.locator(".stage-overview")).to_contain_text("还需核对")
                release.set()
                expect(page.locator(".stage-activity")).to_contain_text("正在精读")
                expect(page.locator(".stage-studies")).to_contain_text("比较自然和遮瑕")
                cards = page.locator(".statistics-grid .statistics-card")
                expect(cards).to_have_count(2)
                expect(cards.first).to_contain_text("多选题")
                expect(cards.first).to_contain_text("本题未回答 4 条")
                expect(cards.last).to_contain_text("自然")
                assert cards.first.bounding_box()["y"] == cards.last.bounding_box()["y"]
                expect(page.locator(".statistics-grid")).to_contain_text("60.0%")
                detail.set()
                expect(page.locator(".stage-track")).to_contain_text("已核对 2 个标题")
                expect(page.locator(".answer-lead")).to_contain_text("60.0%")
                expect(page.locator(".answer-lead")).to_contain_text("10 条有效回答")
                expect(page.locator(".answer-lead")).to_contain_text("查看统计 2")
                expect(page.locator(".stage-track")).to_contain_text("逐份核对 1 / 1 份摘要")
                expect(page.locator(".answer-content")).not_to_contain_text("假睫毛")
                page.get_by_role("button", name="复制回答").click()
                expect(page.get_by_text("回答已复制", exact=True)).to_be_visible()
                copied = page.evaluate("window.copied")
                assert all(t in copied for t in ["还需核对", "60.0%", "10 条有效回答", "粉底液选购测试", "本题实际作答者", "试用后会改变选择吗？"])
                assert all(t not in copied for t in ["转为调研需求", "查看统计", "复制回答", "假睫毛", question])
                assert submitted == [question]
                (ROOT / "outputs").mkdir(exist_ok=True)
                page.locator(".statistics-grid").screenshot(path=str(ROOT / "outputs/research-inline-stats.png"), animations="disabled")
                page.locator(".statistics-jump").first.click()
                expect(page.get_by_role("dialog", name="数据支撑").locator(".statistics-card")).to_contain_text("自然")
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 390, "height": 844})
                expect(page.locator(".stage-studies")).to_be_visible()
                assert cards.first.bounding_box()["y"] < cards.last.bounding_box()["y"]
                page.get_by_role("button", name="复制问题").click()
                assert page.evaluate("window.copied") == question
                assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
                sender.fill("无关话题有研究吗")
                sender.press("Enter")
                no_match = page.locator(".research-turn").last
                expect(no_match).to_contain_text("暂无直接证据")
                expect(no_match).to_contain_text("需要补充与问题直接相关的调研结果")
                expect(no_match.locator(".statistics-card")).to_have_count(0)
                expect(cards).to_have_count(2)
                page.reload()
                expect(cards).to_have_count(2)
                expect(no_match).to_contain_text("暂无直接证据")
                expect(no_match.locator(".statistics-card")).to_have_count(0)
                assert not errors, errors
                browser.close()
                print("Staged browser QA passed: Enter, IME, multiline, copy, progress, reload, selective reading, citations, mobile")
        finally:
            release.set()
            detail.set()
            server.shutdown()


if __name__ == "__main__":
    run()
