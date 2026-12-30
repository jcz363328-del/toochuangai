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
    output = ROOT / 'outputs' / 'research-board-upload-qa'
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='research-access-qa-') as directory:
        app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
        app.secret_key = 'isolated-access-test'
        app.config['RESEARCH_KNOWLEDGE_PATH'] = str(Path(directory) / 'research.sqlite3')
        app.register_blueprint(routes.research_agent_bp)
        app.add_url_rule('/login', 'feishu_auth', lambda: 'login')
        app.extensions['research_access_identity'] = lambda owner: {'user_id': owner, 'name': owner,
            'department_names': ['用户体验与运营部', '品牌中心'] if owner == 'admin' else ['TK运营部'] if owner == 'bob' else ['供应链中心']}
        @app.get('/_login')
        def login():
            session['feishu_user_id'] = request.args.get('user', 'admin')
            return redirect('/ai/user-research?view=assistant')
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
        def tags():
            changes = routes.controls.current()['fields']
            return {k: dict(code=k, label=v, section_name='用户信息', is_private=changes.get(k, k == 'F'))
                    for k, v in [('F', '电子邮箱'), ('H', '国家')]}
        def people(query):
            if query in ('测试授权', 'ou_qa_reader'):
                return [{'user_id': 'ou_qa_reader', 'name': '测试授权'}]
            return [{'user_id': 'carol', 'name': '测试普通成员'}] if query in ('carol', '测试普通成员') else []
        try:
            with patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key == 'user_research' or uid == 'admin', 'test')), \
                 patch.object(routes, 'control_fields', side_effect=tags), \
                 patch.object(routes.controls, 'default_readers', return_value=({}, [])), \
                 patch.object(routes, 'lookup_people', side_effect=people), \
                 patch.object(routes.research_departments, 'directory_choices', return_value=[
                     {'id': k, 'path': name, 'aliases': []} for k, name in routes.research_departments.ROOTS.items()
                 ]), sync_playwright() as p:
                browser = p.chromium.launch(headless=True, channel='chrome')
                page = browser.new_page(viewport={'width':1440, 'height':1000})
                page.set_default_timeout(12000)
                errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
                # The library uses the SQLite fixture. Do not open the company workbench database.
                overview = {'projects': [], 'tags': [], 'submit_departments': ['品牌中心'], 'can_view': True, 'departments': []}
                page.route('**/workbench/overview*', lambda route: route.fulfill(json=overview))
                summary = dict(all=0, brand=0, region=0, preference=0)
                page.route('**/workbench/people', lambda route: route.fulfill(json={
                    'rows': [], 'total': 0, 'facets': {}, 'summary': summary,
                    'dashboard': {'summary': summary, 'dimensions': {}},
                }))

                def open_board():
                    page.goto(base + '/ai/user-research?study=people')
                    if page.viewport_size['width'] < 768:
                        page.get_by_role('button', name='打开导航').click()
                    page.locator('.wb-nav').get_by_text('调研看板', exact=True).click()

                page.goto(base + '/_login')
                expect(page.locator('.workspace-header')).not_to_contain_text('权限控制台')
                expect(page.locator('.workspace-header')).not_to_contain_text('研究资料')
                open_board()
                add = page.get_by_role('button', name='添加资料到共享研究库')
                submit = page.get_by_role('button', name='提报调研')
                expect(add).to_be_visible()
                expect(submit).to_be_visible()
                assert add.bounding_box()['x'] < submit.bounding_box()['x']
                page.screenshot(path=str(output / 'desktop.png'), animations='disabled')
                add.click()
                department_field = page.get_by_label('提报部门', exact=True)
                expect(department_field).to_have_value('用户体验与运营部')
                expect(department_field).not_to_be_editable()
                department_field.click()
                expect(page.locator('.ant-select-dropdown:visible')).to_have_count(0)
                page.screenshot(path=str(output / 'dialog.png'), animations='disabled')
                page.get_by_label('资料名称', exact=True).press('Escape')
                expect(department_field).not_to_be_visible()
                page.get_by_role('button', name='权限管理').click()
                library = page.locator('.managed-library')
                expect(library.locator('.source-card')).to_have_count(3)
                expect(library.get_by_role('button', name='同步资料库在研问卷')).to_be_visible()
                expect(library.get_by_role('link', name='导出资料 JSON')).to_be_visible()
                library.get_by_role('button', name='添加资料').click()
                expect(page.get_by_label('资料名称', exact=True)).to_be_visible()
                expect(department_field).to_have_value('用户体验与运营部')
                expect(department_field).not_to_be_editable()
                page.keyboard.press('Escape')
                console_tab = page.get_by_role('tab', name='权限控制台')
                console_tab.click()
                console = page.locator('.access-console')
                expect(console).to_be_visible()
                console.get_by_role('tab', name='部门范围').click()
                expect(console.get_by_role('cell', name='董事会', exact=True)).to_be_visible()
                expect(console.get_by_role('row').filter(has_text='董事会').get_by_text('可提报', exact=True)).to_be_visible()
                expect(console.get_by_role('row').filter(has_text='总经办')).to_contain_text('无查看权限')
                expect(console.get_by_role('row').filter(has_text='总经办')).to_contain_text('可提报')
                expect(console.get_by_text('可提报', exact=True)).to_have_count(15)
                expect(console.get_by_role('row').filter(has_text='供应链中心')).to_contain_text('2 项')
                department = console.get_by_role('row').filter(has_text='睫毛品类事业部')
                department.get_by_role('button', name='调整权限').click()
                dialog = page.locator('.ant-modal:visible')
                dialog.get_by_text('自定义', exact=True).click()
                dialog.locator('.ant-select').click()
                page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter(has_text='彩妆品类事业部').click()
                dialog.locator('b').first.click()
                expect(dialog).to_contain_text('可查看 1 / 3 项')
                dialog.get_by_role('switch').click()
                dialog.get_by_role('button', name='保存权限').click()
                expect(department).to_contain_text('1 项')
                expect(department).to_contain_text('不可提报')
                assert policy.controls()['departments']['睫毛品类事业部']['owners'] == ['彩妆品类事业部']
                console.get_by_role('tab', name='保密字段').click()
                console.get_by_label('搜索画像字段').fill('国家')
                console.locator('.permission-group .ant-checkbox-wrapper').filter(has_text='国家').click()
                console.get_by_role('button', name=re.compile('保存字段')).click()
                expect(dialog).to_contain_text('设为保密')
                dialog.get_by_role('button', name='确认保存').click()
                expect(dialog).not_to_be_visible()
                expect(console.get_by_text('保密 2', exact=True)).to_be_visible()
                console.get_by_role('tab', name='可见人员').click()
                console.get_by_role('button', name='添加可见人员').click()
                search = dialog.get_by_role('searchbox', name='查找可见人员')
                search.fill('测试授权')
                search.press('Enter')
                dialog.get_by_role('button', name=re.compile('测试授权.*ou_qa_reader')).click()
                dialog.locator('.ant-select').click()
                page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter(has_text='电子邮箱').click()
                dialog.get_by_role('button', name='保存授权').click()
                reader = console.get_by_role('row').filter(has_text='测试授权')
                expect(reader).to_contain_text('电子邮箱')
                assert policy.controls()['readers']['ou_qa_reader']['codes'] == ['F']
                reader.get_by_role('button', name='调整权限').click()
                dialog.get_by_text('不可见', exact=True).click()
                dialog.get_by_role('button', name='保存授权').click()
                expect(reader).to_contain_text('不可见')
                console.get_by_role('tab', name='权限变更记录').click()
                expect(console.get_by_role('row').filter(has_text='测试授权')).to_have_count(2)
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
                page.get_by_role('tab', name=re.compile('研究资料')).click()
                expect(console).not_to_be_visible()
                expect(library).to_be_visible()
                assert page.locator('.wb-scroll').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
                console_tab.click()
                expect(console).to_be_visible()
                assert page.locator('.wb-scroll').evaluate('el=>el.scrollWidth<=el.clientWidth+1')

                # A viewer needs neither library management nor a request submission grant.
                overview['submit_departments'] = []
                admin_requests = []
                page.on('request', lambda req: admin_requests.append(req.url) if req.url.endswith('/access/departments') else None)
                page.goto(base + '/_login?user=bob')
                expect(page.get_by_role('button', name='添加研究资料')).to_be_visible()
                open_board()
                expect(add).to_be_visible()
                expect(submit).to_have_count(0)
                assert page.locator('.wb-scroll').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
                add.click()
                page.get_by_label('资料名称', exact=True).click()
                page.get_by_label('资料名称', exact=True).fill('看板上传测试')
                page.get_by_label('添加方式').click()
                page.locator('.ant-select-dropdown:visible').get_by_text('上传文件', exact=True).click()
                expect(department_field).to_have_value('TK运营部')
                expect(department_field).not_to_be_editable()
                page.get_by_label('原文链接', exact=True).fill('https://a.feishu.cn/docx/board-upload')
                with page.expect_file_chooser() as chooser:
                    page.get_by_role('button', name='点击选择研究文件', exact=False).click()
                chooser.value.set_files({'name': 'survey.txt', 'mimeType': 'text/plain', 'buffer': '问卷测试正文'.encode()})
                expect(page.locator('.ant-modal:visible')).to_contain_text('survey.txt')
                page.screenshot(path=str(output / 'viewer-upload.png'), animations='disabled')
                with page.expect_response(lambda response: response.url.endswith('/import')) as uploaded:
                    page.get_by_role('button', name='导入资料', exact=True).click()
                assert uploaded.value.status == 201
                assert not admin_requests, admin_requests
                source_id = uploaded.value.json()['source_id']
                assert policy.source_groups()[source_id]['department'] == 'TK运营部'
                expect(page.locator('.wb-source').filter(has_text='看板上传测试')).to_contain_text('TK运营部 · 问卷')
                knowledge.delete(source_id)

                overview['submit_departments'] = ['供应链中心']
                page.goto(base + '/_login?user=carol')
                page.locator('.knowledge-button').click()
                drawer = page.locator('.knowledge-drawer')
                expect(drawer.locator('.source-card')).to_have_count(1)
                expect(drawer.locator('.source-title')).to_have_text('COMMON研究资料')
                expect(drawer.locator('.library-actions')).to_have_count(0)
                assert page.request.get(base + '/ai/user-research/sources/TK').status == 404
                assert page.request.get(base + '/ai/user-research/sources/LKK').status == 404
                assert page.request.get(base + '/api/ai/user-research/access').status == 403
                assert page.request.get(base + '/api/ai/user-research/export').status == 403
                drawer.locator('.ant-drawer-close').click()
                expect(page.get_by_role('button', name='权限控制台')).to_have_count(0)
                expect(page.get_by_role('button', name='更多操作')).to_have_count(0)
                open_board()
                expect(submit).to_be_visible()
                expect(add).to_be_visible()
                page.get_by_role('button', name='打开导航').click()
                expect(page.locator('.wb-nav')).to_be_visible()
                expect(page.get_by_role('button', name='权限管理')).to_have_count(0)
                assert not errors, errors
                print(json.dumps({'department_scope': True, 'private_fields': True, 'readers': True, 'preview': True, 'source_override': True,
                                  'audit': True, 'reader_isolation': True, 'board_upload': True, 'desktop_mobile': True, 'browser_errors': errors}))
                browser.close()
        finally:
            server.shutdown()


if __name__ == '__main__':
    run()
