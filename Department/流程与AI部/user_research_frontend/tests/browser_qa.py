"""Run with the repository Python environment after npm run build. Uses an isolated SQLite database."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from flask import Flask, redirect, request, session
from werkzeug.serving import make_server, WSGIRequestHandler
from playwright.sync_api import sync_playwright, expect
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_feishu import FeishuResearchReader
from Department.流程与AI部.research_knowledge import KnowledgeStore
from Department.流程与AI部.research_access import ResearchAccess


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


def run():
    with tempfile.TemporaryDirectory(prefix='research-antx-qa-') as directory:
        app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
        app.secret_key = 'isolated-antx-test-only'
        app.config['RESEARCH_KNOWLEDGE_PATH'] = str(Path(directory) / 'test.sqlite3')
        app.register_blueprint(routes.research_agent_bp)
        app.add_url_rule('/ai_modules', 'ai_modules', lambda: 'AI')
        app.add_url_rule('/login', 'feishu_auth', lambda: 'login')

        @app.get('/_test_login')
        def login():
            session['feishu_user_id'] = request.args.get('user', 'qa-research-user')
            return redirect('/ai/user-research?view=assistant')

        gate, started = threading.Event(), threading.Event()
        gate.set()
        finish = threading.Event()
        finish.set()

        def complete(messages, progress=None, *, budget=None):
            started.set()
            assert gate.wait(30)
            payload = json.loads(messages[1]['content'])
            if budget is not None and progress is None:
                assert 0 < budget <= 4.2 and payload['evidence']
                assert finish.wait(20)
                return json.dumps({'e': [1], 'f': '测试问卷提到自然感与佩戴方便。',
                                   'i': '使用场景可能影响偏好。', 'a': '对照不同场景，记录选择差异。'})
            if budget is not None:
                assert 0 < budget <= 3.7 and '详细模式' in messages[0]['content']
                interview = next(e for e in payload['evidence'] if e['type'] == '深访')
                refs = [interview['evidence_id']]
                findings = [{'text': '访谈中，用户既喜欢棕毛自然的外观，也关注佩戴时的舒适度。', 'kind': 'fact', 'evidence_ids': refs},
                            {'text': '自然感可能影响初次选择，舒适度可能影响持续佩戴的意愿。', 'kind': 'inference', 'evidence_ids': refs}]
                progress('{"findings":[' + json.dumps(findings[0]))
                assert finish.wait(20)
                return json.dumps({'findings': findings, 'actions': [
                    {'text': '让试用者在相同光线下盲选不同色号，记录自然感评分。', 'evidence_ids': refs},
                    {'text': '固定色号和长度，记录试戴过程中出现不适的位置和时间。', 'evidence_ids': refs}],
                    'gaps': ['这段反馈没有描述佩戴时长。', '需要补问不同场景下的选择理由。']})
            findings = [{'text': '测试问卷提到自然感与佩戴方便。', 'kind': 'fact', 'evidence_ids': ['E1']}]
            if payload.get('statistics'):
                stat = payload['statistics'][0]
                findings.append({'text': '自然选项为3/4条回答记录，占75.0%，本题为多选。', 'kind': 'fact',
                                 'evidence_ids': [stat['evidence_id']], 'statistic_ids': [stat['statistic_id']]})
            if progress:
                progress('{"findings":[' + json.dumps(findings[0]))
                assert finish.wait(20)
            return json.dumps({'findings': findings,
                               'actions': [{'text': '可以验证新手佩戴的操作步骤。', 'evidence_ids': ['E1']}],
                               'gaps': ['仅用于前端联调。']}, ensure_ascii=False)

        app.extensions['research_chat_complete'] = complete
        app.extensions['research_chat_stream'] = complete
        app.extensions['research_chat_deep'] = complete
        app.extensions['research_access_identity'] = lambda owner: {'user_id': owner, 'name': owner,
            'department_names': ['流程与AI部'] if owner == 'qa-research-user' else ['供应链中心']}
        knowledge = KnowledgeStore(app.config['RESEARCH_KNOWLEDGE_PATH'])
        reader = FeishuResearchReader(lambda: 'test')
        reader.pages = Mock(side_effect=[
            [{'table_id': 't1', 'name': '问卷'}],
            [{'field_name': '棕毛特点重要性', 'type': 4}, {'field_name': '用户原话', 'type': 1},
             {'field_name': '其他说明', 'type': 1}],
            [{'fields': {'棕毛特点重要性': ['自然', '柔软'], '用户原话': '希望自然，佩戴方便'}},
             {'fields': {'棕毛特点重要性': ['自然', '持久']}}, {'fields': {'棕毛特点重要性': ['自然', '佩戴方便']}},
             {'fields': {'棕毛特点重要性': ['柔软']}}, {'fields': {}}],
        ])
        content, metadata = reader.read_base('test', 'https://a.feishu.cn/base/test')
        sid = knowledge.save(title='棕毛用户调研（测试）', url='https://a.feishu.cn/docx/historyqa', kind='调研', content=content, metadata=metadata)
        knowledge.save(title='棕毛用户访谈（测试）', url='https://a.feishu.cn/docx/historyqa2', kind='深访',
                       content='棕毛用户访谈：喜欢自然的外观，关注佩戴的舒适度。')
        ResearchAccess(knowledge).sync_groups([{'source_id': row['id'], 'department': 'TK运营部'} for row in knowledge.sources()])
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        output = ROOT / 'outputs'
        output.mkdir(exist_ok=True)
        try:
            with (
                patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key != 'user_research_manage' or uid == 'qa-research-user', 'test')),
                patch.object(routes.research_departments, 'directory_choices', return_value=[]),
                patch.object(routes.research_spark, 'configured', return_value=True),
                patch.object(routes.research_spark, 'complete', side_effect=complete) as spark,
                sync_playwright() as p,
            ):
                browser = p.chromium.launch(headless=True, channel='chrome')
                page = browser.new_page(viewport={'width':1536, 'height':1000})
                page.set_default_timeout(10000)
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))

                def check_chat_navigation():
                    expect(page.get_by_role('textbox', name='搜索历史会话')).to_be_visible()
                    for name in ('用户管理', '调研看板', '用户调研工作台'):
                        expect(page.get_by_role('button', name=name, exact=True)).to_have_count(0)

                page.goto(base + '/_test_login')
                expect(page.locator('.ant-sender')).to_be_visible()
                expect(page.locator('.research-conversations')).to_have_count(1)
                check_chat_navigation()
                expect(page.get_by_text('还没有历史会话', exact=False)).to_be_visible()
                page.screenshot(animations='disabled', path=str(output / 'research-antx-welcome.png'))
                page.locator('.ant-prompts-item').first.click()
                expect(page.locator('.ant-sender textarea')).to_have_value('根据已有问卷和深访，棕毛用户最关注哪些产品特点？有哪些证据和待验证的问题？')
                page.locator('.knowledge-button').click()
                drawer = page.locator('.knowledge-drawer')
                expect(drawer.locator('.source-card')).to_have_count(2)
                expect(drawer.locator('.source-submissions')).to_have_count(1)
                expect(drawer.locator('.submission-heading')).to_contain_text('已提交问卷')
                expect(drawer.locator('.submission-heading strong')).to_have_text('5 条')
                expect(drawer.locator('.submission-method')).to_contain_text('未去重或筛除测试、无效记录')
                expect(drawer.locator('.submission-time')).to_contain_text('数量同步于')
                expect(drawer).to_be_in_viewport(ratio=1)
                drawer.screenshot(animations='disabled', path=str(output / 'research-submission-counts.png'))
                drawer.get_by_text('问卷', exact=True).first.click()
                drawer.get_by_role('checkbox').check()
                drawer.locator('.ant-drawer-close').click()
                model = page.get_by_role('button', name='切换分析模型')
                quick = page.get_by_role('button', name='快速回答', exact=True)
                deep = page.get_by_role('button', name='深入分析', exact=True)
                detailed = page.get_by_role('button', name='详细模式', exact=True)
                expect(detailed).to_have_attribute('aria-pressed', 'true')
                deep.click()
                expect(model).to_contain_text('系统默认模型')
                model.click()
                page.locator('.model-option').filter(has_text='DGX Spark').click()
                expect(model).to_contain_text('GPT-OSS 120B')
                page.locator('.ant-sender textarea').fill('棕毛用户最关注什么？')
                page.get_by_role('button', name='开始分析', exact=True).click()
                expect(page.locator('.history-label')).to_have_count(1)
                expect(page.locator('.answer-content')).to_have_count(1)
                expect(page.locator('.ant-bubble')).to_have_count(2)
                spark.assert_called_once()
                expect(page.locator('.answer-author')).to_contain_text('DGX Spark')
                expect(page.locator('.answer-lead')).to_contain_text('自然感与佩戴方便')
                expect(page.locator('.decision-check')).to_be_visible()
                expect(page.locator('.decision-check')).to_contain_text('还缺什么')
                inline_stats = page.locator('.statistics-grid .statistics-card')
                expect(inline_stats).to_have_count(1)
                expect(inline_stats).to_contain_text('本题有效回答')
                page.locator('.statistics-jump').first.click()
                stat_drawer = page.get_by_role('dialog', name='数据支撑')
                expect(stat_drawer.locator('.statistics-card')).to_have_count(1)
                stat_drawer.locator('.ant-drawer-close').click()
                expect(inline_stats.locator('.statistics-sample')).to_contain_text('全表 5 条记录')
                expect(inline_stats.locator('.statistics-sample')).to_contain_text('本题未回答 1 条')
                expect(inline_stats.locator('.option-heading strong').first).to_have_text('75.0%')
                expect(inline_stats.locator('.option-count').first).to_have_text('3 / 4 条回答记录')
                inline_stats.get_by_role('button', name='查看全部 4 个选项').click()
                expect(inline_stats.locator('.statistics-option')).to_have_count(4)
                inline_stats.screenshot(path=str(output / 'research-statistics-card.png'), animations='disabled')
                citation = page.locator('.citation').first.get_attribute('href')
                assert page.locator('.citation').first.evaluate('(a)=>getComputedStyle(a).color') == 'rgb(36, 91, 219)'
                page.locator('.citation').first.hover()
                expect(page.locator('.source-popover').first).to_be_visible()
                page.mouse.move(5, 5)
                page.reload()
                expect(page.locator('.answer-content')).to_have_count(1)
                expect(model).to_contain_text('GPT-OSS 120B')
                model.click()
                page.locator('.model-option').filter(has_text='系统默认模型').click()
                expect(model).to_contain_text('系统默认模型')
                expect(page.locator('.answer-author')).to_contain_text('DGX Spark')
                assert page.locator('.citation').first.get_attribute('href') == citation
                page.get_by_role('button', name='会话操作：棕毛用户最关注什么？').click()
                page.get_by_role('menuitem', name='重命名').click()
                page.locator('#conversation-name').fill('棕毛需求研究')
                page.get_by_role('button', name='保存名称').click()
                expect(page.locator('.workspace-heading h1')).to_have_text('棕毛需求研究')
                page.get_by_role('button', name='新会话', exact=False).click()
                page.locator('.ant-sender textarea').fill('棕毛新手如何佩戴？')
                deep.click()
                finish.clear()
                page.get_by_role('button', name='开始分析', exact=True).click()
                expect(page.locator('.research-preview')).to_contain_text('已找到资料')
                expect(page.locator('.research-preview a').first).to_be_visible()
                expect(page.locator('.request-from-answer')).to_have_count(0)
                finish.set()
                expect(page.locator('.answer-content .request-from-answer')).to_be_visible()
                # The answer action still opens the workbench without losing the chat draft.
                page.route('**/workbench/overview*', lambda route: route.fulfill(json={
                    'projects': [], 'tags': [], 'submit_departments': ['品牌中心'], 'can_view': True, 'departments': [],
                }))
                page.route('**/workbench/assess', lambda route: route.fulfill(json={
                    'status': 'insufficient', 'scope': '全部资料', 'conclusion': '需要补充调研',
                    'basis': [], 'segments': [], 'gaps': [], 'questions': [],
                }))
                sender = page.locator('.ant-sender textarea')
                sender.fill('待继续的用研问题')
                page.locator('.answer-content .request-from-answer').click()
                expect(page.locator('.wb [name="details"]')).to_have_value('棕毛新手如何佩戴？')
                expect(page.locator('.wb .decision-check')).to_contain_text('需要补充调研')
                page.get_by_role('button', name='关闭工作台').click()
                expect(sender).to_have_value('待继续的用研问题')
                expect(page.locator('.history-label')).to_have_count(2)
                page.get_by_role('textbox', name='搜索历史会话').fill('需求研究')
                expect(page.locator('.history-label')).to_have_count(1)
                page.locator('.history-label').click()
                expect(page.locator('.workspace-heading h1')).to_have_text('棕毛需求研究')
                page.locator('.ant-sender textarea').fill('棕毛自然感有哪些反馈？')
                page.get_by_role('button', name='开始分析', exact=True).click()
                expect(page.locator('.answer-content')).to_have_count(2)
                expect(page.locator('.answer-tools').get_by_text('数据支撑', exact=False)).to_have_count(2)
                expect(inline_stats).to_have_count(2)
                expect(page.locator('.history-label')).to_have_count(2)
                knowledge.save(source_id=sid, title='棕毛新版本', url='https://a.feishu.cn/docx/historyqa', kind='调研', content='棕毛新版本反馈：新的款式。')
                page.reload()
                expect(page.locator('.answer-content')).to_have_count(2)
                with page.expect_popup() as popup:
                    page.locator('.citation').first.click()
                source_page = popup.value
                expect(source_page.locator('body')).to_contain_text('希望自然，佩戴方便')
                # Read a historical questionnaire from its citation, including columns outside the mobile viewport.
                expect(source_page.locator('.archive-passage:target')).to_be_in_viewport()
                source_page.set_viewport_size({'width': 320, 'height': 640})
                sheet = source_page.locator('.record-sheet')
                expect(sheet.get_by_text('其他说明')).to_be_hidden()
                sheet.get_by_role('checkbox').check()
                expect(sheet.get_by_text('其他说明')).to_be_visible()
                sheet.get_by_role('button', name='向右查看其他列').click()
                expect(sheet.get_by_text('其他说明')).to_be_in_viewport()
                sheet.get_by_role('button', name='查看记录 1 明细').click()
                record = source_page.get_by_role('dialog')
                expect(record.locator('dd')).to_have_text(['自然；柔软', '希望自然，佩戴方便'])
                expect(record.get_by_text('上一条')).to_be_disabled()
                record.get_by_text('下一条').click()
                expect(record.locator('dd')).to_have_text(['自然；持久'])
                record.get_by_role('checkbox').check()
                expect(record.locator('dd')).to_have_text(['自然；持久', '未填写', '未填写'])
                assert not source_page.evaluate('document.documentElement.scrollWidth > innerWidth')
                source_page.keyboard.press('Escape')
                expect(record).not_to_be_visible()
                source_page.close()
                page.screenshot(animations='disabled', path=str(output / 'research-antx-answer.png'))
                page.locator('.evidence-trigger').first.click()
                expect(page.locator('.evidence-card').first).to_be_visible()
                page.locator('.ant-drawer:visible .ant-drawer-close').click()
                page.locator('.knowledge-button').click()
                expect(drawer.get_by_role('checkbox').first).to_be_checked()
                expect(drawer.get_by_role('checkbox').first).to_be_enabled()
                expect(drawer.locator('.submission-heading')).to_have_text('已提交数量待补充')
                page.screenshot(animations='disabled', path=str(output / 'research-antx-library.png'))
                drawer.locator('.ant-drawer-close').click()
                # Upload through the real Attachments component and authenticated import endpoint.
                page.get_by_role('button', name='添加研究资料').click()
                expect(page.get_by_label('提报部门', exact=True)).to_have_value('流程与AI部')
                expect(page.get_by_label('提报部门', exact=True)).not_to_be_editable()
                page.get_by_label('资料名称', exact=True).fill('上传的研究（测试）')
                page.get_by_label('添加方式').click()
                page.get_by_text('上传文件', exact=True).click()
                page.get_by_label('原文链接', exact=True).fill('https://a.feishu.cn/docx/uploadqa')
                with page.expect_file_chooser() as chooser:
                    page.get_by_role('button', name='点击选择研究文件', exact=False).click()
                chooser.value.set_files({'name': 'interview.txt', 'mimeType': 'text/plain', 'buffer': '棕毛上传资料：用户喜欢自然感。'.encode()})
                page.get_by_role('button', name='导入资料', exact=True).click()
                expect(page.get_by_text('资料已加入研究库，可以开始分析。')).to_be_visible()
                assert len(knowledge.sources()) == 3
                # Mid-analysis reload retrieves the persisted pending record and polls until complete.
                page.get_by_role('button', name='新会话', exact=False).click()
                gate.clear(); started.clear()
                page.locator('.ant-sender textarea').fill('棕毛分析中刷新测试')
                deep.click()
                page.get_by_role('button', name='开始分析', exact=True).click()
                assert started.wait(5)
                expect(model).to_be_disabled()
                spark.assert_called_once()
                expect(page.locator('.research-preview')).to_be_visible()
                expect(page.locator('.research-preview')).to_contain_text('查看参考原文')
                expect(page.locator('.answer-content')).to_have_count(0)
                page.reload()
                pending = page.locator('.history-label').filter(has_text='棕毛分析中刷新测试')
                expect(pending).to_contain_text('分析中')
                pending.click()
                expect(page.locator('.analysis-loading')).to_be_visible()
                expect(page.locator('.research-preview')).to_be_visible()
                gate.set()
                expect(page.locator('.answer-content')).to_have_count(1, timeout=10000)
                page.get_by_role('button', name='会话操作：棕毛分析中刷新测试').click()
                page.get_by_role('menuitem', name='删除会话').click()
                page.get_by_role('button', name='删除会话', exact=True).click()
                expect(page.locator('.history-label')).to_have_count(2)
                expect(page.locator('.welcome-panel')).to_be_visible()
                expect(page.get_by_role('dialog')).not_to_be_visible()
                # A blocked provider must not keep the UI waiting or write a late response.
                quick.click()
                gate.clear(); started.clear()
                page.locator('.ant-sender textarea').fill('棕毛有什么用户反馈？')
                before = time.monotonic()
                page.get_by_role('button', name='开始分析', exact=True).click()
                assert started.wait(2)
                expect(page.locator('.answer-content .answer-lead .citation').first).to_be_in_viewport(timeout=5000)
                quick_elapsed = time.monotonic() - before
                assert quick_elapsed < 5, quick_elapsed
                expect(page.locator('.answer-author')).to_contain_text('原文与统计速答')
                expect(page.locator('.answer-lead .citation').first).to_be_visible()
                gate.set()
                page.locator('.ant-sender textarea').fill('未发送的草稿')
                gate.clear(); started.clear()
                before = time.monotonic()
                page.get_by_role('button', name='深入分析此问题').click()
                assert started.wait(2)
                deeper = page.locator('.research-turn').nth(1)
                expect(deeper.locator('.answer-content .answer-lead .citation').first).to_be_in_viewport(timeout=5000)
                deep_elapsed = time.monotonic() - before
                gate.set()
                assert deep_elapsed < 5, deep_elapsed
                expect(deeper.locator('.answer-author')).to_contain_text('本地整理')
                for section in ('分析推断', '验证建议', '证据局限'):
                    expect(deeper.locator('.answer-content')).to_contain_text(section)
                expect(page.locator('.ant-sender textarea')).to_have_value('未发送的草稿')
                expect(page.locator('.answer-author').first).to_contain_text('原文与统计速答')
                # A fast cache hit must scroll the new answer into view on a phone.
                def quick_response(messages, budget):
                    ref = json.loads(messages[1]['content'])['evidence'][0]['id']
                    return json.dumps({'text': '用户提到喜欢自然的外观。', 'kind': 'fact', 'evidence_ids': [ref]})

                app.extensions['research_chat_quick'] = quick_response
                page.set_viewport_size({'width':375, 'height':844})
                for index in (2, 3):
                    page.locator('.ant-sender textarea').fill('棕毛有什么用户反馈？')
                    page.get_by_role('button', name='开始分析', exact=True).click()
                    reply = page.locator('.research-turn').nth(index)
                    expect(reply.locator('.answer-lead .citation').first).to_be_in_viewport()
                expect(reply.locator('.answer-author')).to_contain_text('已复用近期分析')
                app.extensions.pop('research_chat_quick')
                # Measure a complete detailed fallback with the model deliberately stalled.
                page.locator('.ant-sender textarea').fill('继续保留这份草稿')
                gate.clear(); started.clear()
                before = time.monotonic()
                reply.get_by_role('button', name='详细回答此问题').click()
                assert started.wait(2)
                fallback = page.locator('.research-turn').nth(4)
                expect(fallback.locator('.research-preview')).to_contain_text('已找到资料')
                preview_elapsed = time.monotonic() - before
                expect(fallback.locator('.answer-content .answer-lead .citation').first).to_be_in_viewport(timeout=5000)
                detail_elapsed = time.monotonic() - before
                assert detail_elapsed < 5, detail_elapsed
                expect(fallback.locator('.answer-author')).to_contain_text('详细模式 · 本地整理')
                expect(fallback.locator('.answer-content')).to_contain_text('验证建议')
                expect(fallback.locator('.decision-check')).to_be_visible()
                expect(fallback.get_by_text('正在补充完整分析，可继续提问')).to_be_visible()
                expect(page.locator('.ant-sender textarea')).to_have_value('继续保留这份草稿')
                expect(page.locator('.ant-sender textarea')).to_be_enabled()
                expect(quick).to_have_attribute('aria-pressed', 'true')
                gate.set()
                version = fallback.get_by_role('button', name='完整分析', exact=True)
                expect(version).to_have_attribute('aria-pressed', 'true')
                expect(fallback.locator('.answer-content')).to_contain_text('不同色号')
                fallback.get_by_role('button', name='首版回答').click()
                expect(fallback.locator('.detail-status')).to_contain_text('本地整理')
                version.click()
                expect(fallback.locator('.answer-content')).to_contain_text('不同色号')
                detailed.click()
                expect(detailed).to_have_attribute('aria-pressed', 'true')
                finish.clear()
                question = '棕毛访谈中提到了什么？'
                page.locator('.ant-sender textarea').fill(question)
                before = time.monotonic()
                page.get_by_role('button', name='开始分析', exact=True).click()
                full = page.locator('.research-turn').nth(5)
                expect(full.locator('.research-preview .citation').first).to_be_visible()
                finding_elapsed = time.monotonic() - before
                expect(detailed).to_be_disabled()
                finish.set()
                expect(full.locator('.answer-content .answer-lead .citation').first).to_be_in_viewport()
                expect(full.locator('.answer-author')).to_contain_text('详细模式 · 系统默认模型')
                expect(full.locator('.answer-content .answer-point')).to_have_count(5)
                expect(full.locator('.evidence-boundary p')).to_have_count(2)
                expect(full.get_by_role('button', name='详细回答此问题')).to_have_count(0)
                page.screenshot(animations='disabled', path=str(output / 'research-detailed-mobile.png'))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                page.set_viewport_size({'width':1536, 'height':1000})
                page.locator('.ant-sender textarea').fill(question)
                before = time.monotonic()
                page.get_by_role('button', name='开始分析', exact=True).click()
                cached = page.locator('.research-turn').nth(6)
                expect(cached.locator('.answer-author')).to_contain_text('已复用近期分析')
                cache_elapsed = time.monotonic() - before
                expect(cached.locator('.answer-lead .citation').first).to_be_in_viewport()
                page.screenshot(animations='disabled', path=str(output / 'research-detailed-desktop.png'))
                page.reload()
                expect(cached.locator('.answer-author')).to_contain_text('详细模式')
                expect(version).to_have_attribute('aria-pressed', 'true')
                page.get_by_role('button', name='会话操作：棕毛有什么用户反馈？').click()
                page.get_by_role('menuitem', name='删除会话').click()
                page.get_by_role('button', name='删除会话', exact=True).click()
                expect(page.locator('.history-label')).to_have_count(2)
                expect(page.locator('.welcome-panel')).to_be_visible()
                page.set_viewport_size({'width':390, 'height':844})
                expect(page.get_by_role('button', name='打开历史会话')).to_be_visible()
                expect(page.get_by_role('button', name='新会话', exact=True)).to_be_visible()
                model.click()
                page.locator('.model-option').filter(has_text='DGX Spark').click()
                expect(model).to_contain_text('DGX Spark')
                page.screenshot(animations='disabled', path=str(output / 'research-antx-mobile.png'))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                page.get_by_role('button', name='打开历史会话').click()
                expect(page.locator('.history-drawer .history-label')).to_have_count(2)
                check_chat_navigation()
                page.locator('.history-drawer .history-label').filter(has_text='棕毛需求研究').click()
                expect(page.locator('.answer-content')).to_have_count(2)
                expect(page.locator('.history-drawer')).not_to_be_visible()
                page.screenshot(animations='disabled', path=str(output / 'research-antx-mobile-answer.png'))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                # A viewer can add sources without access to admin controls or other users' history.
                page.goto(base + '/_test_login?user=qa-viewer')
                expect(page.locator('.ant-sender')).to_be_visible()
                expect(model).to_contain_text('系统默认模型')
                expect(page.get_by_role('button', name='添加研究资料')).to_be_visible()
                expect(page.get_by_role('button', name='更多操作')).to_have_count(0)
                page.get_by_role('button', name='打开历史会话').click()
                expect(page.get_by_text('还没有历史会话', exact=False)).to_be_visible()
                assert page.request.get(base + '/api/ai/user-research/conversations').json()['conversations'] == []
                assert not errors, errors
                print(json.dumps({'quick_seconds': round(quick_elapsed, 2), 'deep_seconds': round(deep_elapsed, 2),
                                  'detail_seconds': round(detail_elapsed, 2), 'detail_preview_seconds': round(preview_elapsed, 2),
                                  'detail_finding_seconds': round(finding_elapsed, 2), 'detail_cache_seconds': round(cache_elapsed, 2),
                                  'ant_design_x_components': True, 'history_crud_refresh': True, 'pending_recovery': True,
                                  'blue_versioned_citations': True, 'hover_preview': True, 'attachments_import': True,
                                  'scope_restored': True, 'mobile_history': True, 'read_only_permissions': True,
                                  'statistics_counts_and_percentages': True, 'statistics_history': True,
                                  'submission_counts_and_unknown_state': True, 'browser_errors': errors}, ensure_ascii=False))
                browser.close()
        finally:
            gate.set()
            finish.set()
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    run()
