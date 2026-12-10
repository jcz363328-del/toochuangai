"""Exercise the permission console and reader isolation against a disposable database."""
from pathlib import Path
import json
import re
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from flask import Flask, redirect, request, session
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import WSGIRequestHandler, make_server
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_knowledge import KnowledgeStore
from Department.流程与AI部.research_access import ResearchAccess


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


def run():
    with tempfile.TemporaryDirectory(prefix='research-access-qa-') as directory:
        app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
        app.secret_key = 'isolated-access-test'
        app.config['RESEARCH_KNOWLEDGE_PATH'] = str(Path(directory) / 'research.sqlite3')
        app.register_blueprint(routes.research_agent_bp)
        app.add_url_rule('/login', 'feishu_auth', lambda: 'login')
        app.extensions['research_access_identity'] = lambda owner: {'user_id': owner, 'name': owner,
            'department_names': ['流程与AI部'] if owner == 'admin' else ['TK运营部'] if owner == 'bob' else ['研发部']}
        @app.get('/_login')
        def login():
            session['feishu_user_id'] = request.args.get('user', 'admin')
            return redirect('/ai/user-research')
        knowledge = KnowledgeStore(app.config['RESEARCH_KNOWLEDGE_PATH'])
        for group in ('COMMON', 'TK', 'LKK'):
            knowledge.save(source_id=group, title=f'{group}研究资料', url=f'https://a.feishu.cn/docx/{group}',
                           content=f'{group} 专属回答内容', kind='深访', origin='catalog:test')
        policy = ResearchAccess(knowledge)
        policy.sync_groups([{'source_id': group, 'project_group': group} for group in ('COMMON', 'TK', 'LKK')])
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        def people(query):
            return [{'user_id': 'carol', 'name': '测试普通成员'}] if query in ('carol', '测试普通成员') else []
        try:
            with patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key == 'user_research' or uid == 'admin', 'test')), \
                 patch.object(routes, 'lookup_people', side_effect=people), sync_playwright() as p:
                browser = p.chromium.launch(headless=True, channel='chrome')
                page = browser.new_page(viewport={'width':1440, 'height':1000})
                page.set_default_timeout(12000)
                errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base + '/_login')
                page.get_by_role('button', name='权限控制台').click()
                console = page.locator('.access-console')
                expect(console).to_be_in_viewport(ratio=1)
                expect(console.get_by_role('cell').filter(has_text='用户体验与运营部')).to_be_visible()
                console.get_by_role('button', name='添加授权规则').click()
                dialog = page.get_by_role('dialog', name='添加权限规则')
                expect(dialog).to_be_visible()
                dialog.get_by_role('searchbox', name='查找授权人员').fill('测试普通成员')
                dialog.get_by_role('button', name=re.compile(r'^查\s*找$')).click()
                dialog.get_by_label('人员账号').click()
                page.get_by_text('测试普通成员 · carol', exact=True).click()
                dialog.get_by_label('所属项目组').click()
                page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter(has_text=re.compile(r'^TK$')).click()
                dialog.get_by_role('button', name='保存权限').click()
                expect(dialog).not_to_be_visible()
                expect(console.get_by_role('cell').filter(has_text='测试普通成员')).to_be_visible()
                assert policy.principal({'user_id': 'carol', 'department_names': ['研发部']})['group'] == 'TK'
                console.get_by_role('tab', name='验证人员权限').click()
                console.get_by_role('searchbox', name='查找权限验证人员').fill('测试普通成员')
                console.get_by_role('button', name='查找人员').click()
                console.get_by_role('button', name=re.compile(r'测试普通成员\s*carol')).click()
                expect(console.get_by_text('可见 2 份资料', exact=False)).to_be_visible()
                console.get_by_role('tab', name='资料分组').click()
                row = console.get_by_role('row').filter(has_text='TK研究资料').first
                row.locator('.ant-select').click()
                page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter(has_text=re.compile(r'^LKK$')).click()
                with page.expect_response(lambda response: response.url.endswith('/access/sources/TK') and response.request.method == 'PATCH') as saved:
                    row.get_by_role('button', name=re.compile(r'^应\s*用$')).click()
                assert saved.value.ok
                expect(row.get_by_text('LKK', exact=True).first).to_be_visible()
                assert policy.source_groups()['TK']['group'] == 'LKK'
                console.get_by_role('tab', name='变更记录').click()
                expect(console.get_by_text('调整资料分组', exact=True)).to_be_visible()
                page.screenshot(path=str(ROOT / 'outputs/research-access-console.png'), animations='disabled')
                page.set_viewport_size({'width':390, 'height':844})
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                page.screenshot(path=str(ROOT / 'outputs/research-access-console-mobile.png'), animations='disabled')
                console.locator('.ant-drawer-close').click()
                expect(console).not_to_be_visible()
                expect(page.get_by_role('button', name='权限控制台')).to_be_in_viewport(ratio=1)
                page.get_by_role('button', name='权限控制台').click()
                expect(console).to_be_in_viewport(ratio=1)
                page.goto(base + '/_login?user=carol')
                page.locator('.knowledge-button').click()
                drawer = page.locator('.knowledge-drawer')
                expect(drawer.locator('.source-card')).to_have_count(1)
                expect(drawer.locator('.source-title')).to_have_text('COMMON研究资料')
                assert page.request.get(base + '/ai/user-research/sources/TK').status == 404
                assert page.request.get(base + '/ai/user-research/sources/LKK').status == 404
                assert page.request.get(base + '/api/ai/user-research/access').status == 403
                assert page.request.get(base + '/api/ai/user-research/export').status == 403
                drawer.locator('.ant-drawer-close').click()
                expect(page.get_by_role('button', name='权限控制台')).to_have_count(0)
                expect(page.get_by_role('button', name='更多操作')).to_have_count(0)
                assert not errors, errors
                print(json.dumps({'console_user_rule': True, 'preview': True, 'source_override': True,
                                  'audit': True, 'reader_isolation': True, 'desktop_mobile': True, 'browser_errors': errors}))
                browser.close()
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
