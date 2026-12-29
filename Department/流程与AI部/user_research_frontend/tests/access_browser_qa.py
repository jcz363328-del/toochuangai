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
            'department_names': ['流程与AI部'] if owner == 'admin' else ['TK运营部'] if owner == 'bob' else ['供应链中心']}
        @app.get('/_login')
        def login():
            session['feishu_user_id'] = request.args.get('user', 'admin')
            return redirect('/ai/user-research')
        knowledge = KnowledgeStore(app.config['RESEARCH_KNOWLEDGE_PATH'])
        for group in ('COMMON', 'TK', 'LKK'):
            knowledge.save(source_id=group, title=f'{group}研究资料', url=f'https://a.feishu.cn/docx/{group}',
                           content=f'{group} 专属回答内容', kind='深访', origin='catalog:test')
        policy = ResearchAccess(knowledge)
        policy.sync_groups([{'source_id': group, 'department': name} for group, name in
                            [('COMMON', 'TK运营部'), ('TK', '供应链中心'), ('LKK', '彩妆品类事业部')]])
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        def people(query):
            return [{'user_id': 'carol', 'name': '测试普通成员'}] if query in ('carol', '测试普通成员') else []
        try:
            with patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key == 'user_research' or uid == 'admin', 'test')), \
                 patch.object(routes, 'lookup_people', side_effect=people), \
                 patch.object(routes.research_departments, 'directory_choices', return_value=[
                     {'id': k, 'path': name, 'aliases': []} for k, name in routes.research_departments.ROOTS.items()
                 ]), sync_playwright() as p:
                browser = p.chromium.launch(headless=True, channel='chrome')
                page = browser.new_page(viewport={'width':1440, 'height':1000})
                page.set_default_timeout(12000)
                errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base + '/_login')
                page.get_by_role('button', name='权限控制台').click()
                console = page.locator('.access-console')
                expect(console).to_be_in_viewport(ratio=1)
                console.get_by_role('tab', name='部门范围').click()
                expect(console.get_by_role('cell', name='董事会', exact=True)).to_be_visible()
                expect(console.get_by_role('row').filter(has_text='董事会').get_by_text('可提报', exact=True)).to_be_visible()
                expect(console.get_by_role('row').filter(has_text='总经办')).to_contain_text('无查看权限')
                expect(console.get_by_role('row').filter(has_text='总经办')).to_contain_text('可提报')
                expect(console.get_by_text('可提报', exact=True)).to_have_count(15)
                expect(console.get_by_role('row').filter(has_text='供应链中心')).to_contain_text('2 项')
                console.get_by_role('tab', name='验证人员权限').click()
                console.get_by_role('searchbox', name='验证人员权限').fill('测试普通成员')
                console.get_by_role('button', name=re.compile(r'^查\s*找$')).click()
                console.get_by_role('button', name=re.compile('测试普通成员.*carol')).click()
                expect(console.get_by_text('可见调研 2 项', exact=False)).to_be_visible()
                console.get_by_role('tab', name='资料归属').click()
                row = console.locator('tr.ant-table-row:visible').filter(has_text='TK研究资料').first
                row.locator('.ant-select').click()
                page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter(has_text='新业务拓展部').click()
                with page.expect_response(lambda response: response.url.endswith('/access/sources/TK') and response.request.method == 'PATCH') as saved:
                    row.get_by_role('button', name=re.compile(r'^保\s*存$')).click()
                assert saved.value.status == 200
                assert policy.source_groups()['TK']['department'] == '新业务拓展部'
                console.get_by_role('tab', name='归属变更记录').click()
                expect(console.get_by_text('供应链中心 → 新业务拓展部', exact=True)).to_be_visible()
                page.set_viewport_size({'width':390, 'height':844})
                page.wait_for_function('document.documentElement.scrollWidth <= innerWidth', timeout=3000)
                page.screenshot(path=str(Path(directory) / 'research-access-console-mobile.png'), animations='disabled')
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
                print(json.dumps({'department_scope': True, 'preview': True, 'source_override': True,
                                  'audit': True, 'reader_isolation': True, 'desktop_mobile': True, 'browser_errors': errors}))
                browser.close()
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
