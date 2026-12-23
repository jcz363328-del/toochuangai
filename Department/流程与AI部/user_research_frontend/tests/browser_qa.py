"""Run with the repository Python environment after npm run build. Uses an isolated SQLite database."""
from pathlib import Path
import json
import sys
import tempfile
import threading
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
            return redirect('/ai/user-research')

        gate, started = threading.Event(), threading.Event()
        gate.set()

        def complete(messages):
            started.set()
            assert gate.wait(30)
            payload = json.loads(messages[1]['content'])
            findings = [{'text': '测试问卷提到自然感与佩戴方便。', 'kind': 'fact', 'evidence_ids': ['E1']}]
            if payload.get('statistics'):
                stat = payload['statistics'][0]
                findings.append({'text': '自然选项为3/4条回答记录，占75.0%，本题为多选。', 'kind': 'fact',
                                 'evidence_ids': [stat['evidence_id']], 'statistic_ids': [stat['statistic_id']]})
            return json.dumps({'findings': findings,
                               'actions': [{'text': '可以验证新手佩戴的操作步骤。', 'evidence_ids': ['E1']}],
                               'gaps': ['仅用于前端联调。']}, ensure_ascii=False)

        app.extensions['research_chat_complete'] = complete
        app.extensions['research_access_identity'] = lambda owner: {'user_id': owner, 'name': owner,
            'department_names': ['流程与AI部'] if owner == 'qa-research-user' else ['研发部']}
        knowledge = KnowledgeStore(app.config['RESEARCH_KNOWLEDGE_PATH'])
        reader = FeishuResearchReader(lambda: 'test')
        reader.pages = Mock(side_effect=[
            [{'table_id': 't1', 'name': '问卷'}],
            [{'field_name': '棕毛特点重要性', 'type': 4}, {'field_name': '用户原话', 'type': 1}],
            [{'fields': {'棕毛特点重要性': ['自然', '柔软'], '用户原话': '希望自然，佩戴方便'}},
             {'fields': {'棕毛特点重要性': ['自然', '持久']}}, {'fields': {'棕毛特点重要性': ['自然', '佩戴方便']}},
             {'fields': {'棕毛特点重要性': ['柔软']}}, {'fields': {}}],
        ])
        content, metadata = reader.read_base('test', 'https://a.feishu.cn/base/test')
        sid = knowledge.save(title='棕毛用户调研（测试）', url='https://a.feishu.cn/docx/historyqa', kind='调研', content=content, metadata=metadata)
        knowledge.save(title='棕毛用户访谈（测试）', url='https://a.feishu.cn/docx/historyqa2', kind='深访',
                       content='棕毛用户访谈：喜欢自然的外观，关注佩戴的舒适度。')
        ResearchAccess(knowledge).sync_groups([{'source_id': row['id'], 'project_group': 'COMMON'} for row in knowledge.sources()])
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        output = ROOT / 'outputs'
        output.mkdir(exist_ok=True)
        try:
            with (
                patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key != 'user_research_manage' or uid == 'qa-research-user', 'test')),
                patch.object(routes.research_spark, 'configured', return_value=True),
                patch.object(routes.research_spark, 'complete', side_effect=complete) as spark,
                sync_playwright() as p,
            ):
                browser = p.chromium.launch(headless=True, channel='chrome')
                page = browser.new_page(viewport={'width':1536, 'height':1000})
                page.set_default_timeout(10000)
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base + '/_test_login')
                expect(page.locator('.ant-sender')).to_be_visible()
                expect(page.locator('.research-conversations')).to_have_count(1)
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
                expect(page.locator('.statistics-card')).to_have_count(1)
                expect(page.locator('.statistics-sample')).to_contain_text('全表 5 条记录')
                expect(page.locator('.statistics-sample')).to_contain_text('本题未回答 1 条')
                expect(page.locator('.option-heading strong').first).to_have_text('75.0%')
                expect(page.locator('.option-count').first).to_have_text('3 / 4 条回答记录')
                page.get_by_role('button', name='查看全部 4 个选项').click()
                expect(page.locator('.statistics-option')).to_have_count(4)
                page.locator('.statistics-card').screenshot(path=str(output / 'research-statistics-card.png'), animations='disabled')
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
                page.get_by_role('button', name='开始分析', exact=True).click()
                expect(page.locator('.history-label')).to_have_count(2)
                page.get_by_role('textbox', name='搜索历史会话').fill('需求研究')
                expect(page.locator('.history-label')).to_have_count(1)
                page.locator('.history-label').click()
                expect(page.locator('.workspace-heading h1')).to_have_text('棕毛需求研究')
                page.locator('.ant-sender textarea').fill('棕毛自然感有哪些反馈？')
                page.get_by_role('button', name='开始分析', exact=True).click()
                expect(page.locator('.answer-content')).to_have_count(2)
                expect(page.locator('.statistics-card')).to_have_count(2)
                expect(page.locator('.history-label')).to_have_count(2)
                knowledge.save(source_id=sid, title='棕毛新版本', url='https://a.feishu.cn/docx/historyqa', kind='调研', content='棕毛新版本反馈：新的款式。')
                page.reload()
                expect(page.locator('.answer-content')).to_have_count(2)
                with page.expect_popup() as popup:
                    page.locator('.citation').first.click()
                source_page = popup.value
                expect(source_page.locator('body')).to_contain_text('希望自然，佩戴方便')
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
                page.set_viewport_size({'width':390, 'height':844})
                expect(page.get_by_role('button', name='打开历史会话')).to_be_visible()
                model.click()
                page.locator('.model-option').filter(has_text='DGX Spark').click()
                expect(model).to_contain_text('DGX Spark')
                page.screenshot(animations='disabled', path=str(output / 'research-antx-mobile.png'))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                page.get_by_role('button', name='打开历史会话').click()
                expect(page.locator('.history-drawer .history-label')).to_have_count(2)
                page.locator('.history-drawer .history-label').filter(has_text='棕毛需求研究').click()
                expect(page.locator('.answer-content')).to_have_count(2)
                expect(page.locator('.history-drawer')).not_to_be_visible()
                page.screenshot(animations='disabled', path=str(output / 'research-antx-mobile-answer.png'))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                # A reader can use shared evidence but gets no import/export controls or other users' history.
                page.goto(base + '/_test_login?user=qa-viewer')
                expect(page.locator('.ant-sender')).to_be_visible()
                expect(model).to_contain_text('系统默认模型')
                expect(page.get_by_role('button', name='添加研究资料')).to_have_count(0)
                expect(page.get_by_role('button', name='更多操作')).to_have_count(0)
                page.get_by_role('button', name='打开历史会话').click()
                expect(page.get_by_text('还没有历史会话', exact=False)).to_be_visible()
                assert page.request.get(base + '/api/ai/user-research/conversations').json()['conversations'] == []
                assert not errors, errors
                print(json.dumps({'ant_design_x_components': True, 'history_crud_refresh': True, 'pending_recovery': True,
                                  'blue_versioned_citations': True, 'hover_preview': True, 'attachments_import': True,
                                  'scope_restored': True, 'mobile_history': True, 'read_only_permissions': True,
                                  'statistics_counts_and_percentages': True, 'statistics_history': True,
                                  'submission_counts_and_unknown_state': True, 'browser_errors': errors}, ensure_ascii=False))
                browser.close()
        finally:
            gate.set()
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    run()
