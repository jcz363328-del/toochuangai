"""Run with .venv/Scripts/python.exe tests/portal_management_browser.py.

Render only the Flask template. Every browser request is handled in memory.
"""

import os
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, render_template, session
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
EDGE = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
ORIGIN = 'https://portal.test'
TOKEN = 'fixture-only'
CONFLICT = '其他管理员已修改此项，请刷新后重新编辑。'


def template():
    app = Flask(__name__, root_path=str(ROOT))
    app.secret_key = 'fixture-only'
    with app.test_request_context('/permission_management'):
        session['permission_csrf'] = TOKEN
        return render_template('主站/permission_management.html', return_url='/ai_modules',
                               return_label='返回AI部功能')


class MockPortal:
    def __init__(self):
        self.html = template()
        self.writes = []
        self.rule = dict(id=26, function_name='review_analysis', name='差评分析系统', description='查看商品差评',
                         departments=['运营部'], users=[], enabled=True, version='v1')
        self.card = dict(name='差评分析', href='/review_analysis', defaults=['ops'], groups=['ops'],
                         custom=False, version='c1', rules=['review_analysis'], aliases=['评论分析'])
        self.catalog = dict(
            rules=[self.rule, dict(self.rule, id=27, function_name='public_news', name='公司公告',
                                   departments=['all'])],
            cards=[self.card],
            departments=['运营部', '研发部', '财务部'],
            groups=[dict(key='ops', name='运营部'), dict(key='rd', name='研发部'), dict(key='ai', name='AI部')],
            members=[dict(id='ou_wang', name='王小明'), dict(id='ou_chen', name='陈乐')],
        )
        self.access = dict(function_name='review_analysis', name='差评分析系统',
                           has_permission=False, override_state=None)
        self.person = dict(user_id='ou_chen', name='陈乐', departments=['财务部'], permissions=[self.access])

    def respond(self, route):
        request = route.request
        url = urlsplit(request.url)
        assert url.netloc == 'portal.test', request.url
        if url.path == '/permission_management':
            return route.fulfill(body=self.html, content_type='text/html; charset=utf-8')
        if url.path.startswith('/static/'):
            return route.fulfill(path=ROOT / url.path.lstrip('/'))
        if url.path == '/favicon.ico':
            return route.fulfill(status=204)
        endpoint = url.path.removeprefix('/api/admin/')
        if request.method == 'GET':
            if endpoint == 'permission_overview':
                data = dict(summary=dict(user_count=0, grant_count=0, deny_count=0), recent=[])
            else:
                assert endpoint == 'portal_settings', endpoint
                data = self.catalog
            return route.fulfill(json=dict(success=True, data=data))

        assert request.method == 'POST' and request.headers.get('x-permission-csrf') == TOKEN
        body = request.post_data_json
        if endpoint == 'search_user':
            assert body['search_value'] in ('陈乐', 'ou_chen')
            return route.fulfill(json=dict(success=True, data=self.person))
        self.writes.append((endpoint, body))
        if endpoint == 'portal_settings':
            if body['type'] == 'rule':
                assert body['id'] == self.rule['id'] and body['version'] == self.rule['version']
                if body['version'] == 'v1':
                    self.rule.update(version='v2', departments=['研发部'])
                    return route.fulfill(status=409, json=dict(success=False, message=CONFLICT))
                self.rule.update({key: body[key] for key in ('departments', 'users', 'enabled')}, version='v3')
                return route.fulfill(json=dict(success=True, rule=self.rule))
            assert body['type'] == 'placement' and body['href'] == self.card['href']
            assert body['version'] == self.card['version']
            groups = body['groups'] or self.card['defaults']
            self.card.update(groups=groups, custom=groups != self.card['defaults'],
                             version='c2' if groups != self.card['defaults'] else 'c1')
            return route.fulfill(json=dict(success=True, card=self.card))
        assert body['user_id'] == self.person['user_id'] and body['function_name'] == self.access['function_name']
        mode = {'grant_permission': 'allow', 'revoke_permission': 'deny', 'reset_permission': None}[endpoint]
        self.access.update(override_state=mode, has_permission=mode == 'allow')
        route.fulfill(json=dict(success=True, message='已保存'))


def check_rules(page, mock):
    row = page.locator('tbody tr').filter(has_text='差评分析系统')
    expect(row).to_contain_text('运营部')
    page.locator('#state').select_option('public')
    expect(page.locator('tbody tr')).to_have_count(1)
    expect(page.locator('tbody')).to_contain_text('全体登录用户')
    page.locator('#resetFilters').click()
    row.get_by_text('设置权限').click()
    page.locator('#enabled').uncheck()
    expect(page.locator('#disableHint')).to_be_visible()
    page.locator('#save').click()
    expect(page.locator('#editError')).to_have_text(CONFLICT)
    expect(page.locator('#enabled')).not_to_be_checked()
    expect(row).to_contain_text('已启用')
    page.locator('#cancel').click()
    page.locator('#refresh').click()
    expect(row).to_contain_text('研发部')

    row.get_by_text('设置权限').click()
    for picker, name in [('departmentPicker', '运营部'), ('memberPicker', '王小明')]:
        section = page.locator('#' + picker)
        section.locator('input[type=search]').fill(name)
        section.locator('.option').filter(has_text=name).get_by_role('checkbox').check()
    page.locator('#leader').check()
    page.locator('#save').click()
    expect(page.locator('#editor')).to_be_hidden()
    expect(row).to_contain_text('王小明')
    expect(row).to_contain_text('部门负责人')
    assert set(mock.rule['departments']) == {'研发部', '运营部'}
    assert set(mock.rule['users']) == {'ou_wang', '@department_leader'}
    assert mock.rule['enabled'] and mock.rule['version'] == 'v3'


def check_cards(page, mock):
    page.locator('[data-tab=cards]').click()
    page.locator('#query').fill('评论分析')
    row = page.locator('tbody tr')
    expect(row).to_contain_text('系统默认')
    row.get_by_text('调整位置').click()
    for label, checked in [('运营部', False), ('研发部', True), ('AI部', True)]:
        page.locator('#destinations label').filter(has_text=label).get_by_role('checkbox').set_checked(checked)
    page.locator('#save').click()
    expect(row).to_contain_text('自定义')
    assert set(mock.card['groups']) == {'ai', 'rd'}
    page.locator('#department').select_option('ops')
    expect(row).to_have_count(0)
    page.locator('#department').select_option('rd')
    expect(row).to_contain_text('AI部')
    page.locator('#resetFilters').click()
    row.get_by_text('调整位置').click()
    page.locator('#restore').click()
    page.locator('#save').click()
    expect(row).to_contain_text('系统默认')
    assert mock.card['groups'] == ['ops']
    assert [body['type'] for _, body in mock.writes] == ['rule', 'rule', 'placement', 'placement']


def check_person(page, mock):
    page.locator('[data-tab=people]').click()
    expect(page.locator('#memberSummary')).to_contain_text('最近调整')
    page.locator('#member').fill('陈乐')
    page.locator('#findMember button[type=submit]').click()
    expect(page.locator('#memberSummary')).to_contain_text('陈乐')
    row = page.locator('tbody tr')
    for mode, label in [('allow', '单独授权'), ('deny', '单独禁用'), ('default', '遵循默认规则')]:
        row.get_by_text('调整权限').click()
        page.locator(f'input[name=override][value={mode}]').check()
        page.locator('#save').click()
        expect(row).to_contain_text(label)
        expect(row).to_contain_text('已授权' if mode == 'allow' else '未授权')
    assert [path for path, _ in mock.writes[4:]] == ['grant_permission', 'revoke_permission', 'reset_permission']


def check_mobile(page):
    page.set_viewport_size(dict(width=390, height=844))
    for tab, action in [('people', '调整权限'), ('rules', '设置权限'), ('cards', '调整位置')]:
        if tab != 'people':
            page.locator(f'[data-tab={tab}]').click()
        page.locator('tbody tr').first.get_by_text(action).click()
        expect(page.locator('#editor')).to_be_visible()
        expect(page.locator('#save')).to_be_in_viewport()
        for selector in ('html', '.panel', '#tabs', '#editor', '.edit-body'):
            assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), (tab, selector)
        page.locator('#cancel').click()


def check_records(page):
    """Check both new and original tabs in the same session, including mobile action hitboxes."""
    rows = {
        'shops': [dict(operator='王小明', shop=0, kind=1)],
        'computers': [dict(id=2, user='陈乐', computer='PC_TEST_02', department='研发部', serial='123',
                           email='chen@example.test', note='登记备注', left='N', version='c2')],
        'parameters': [dict(id=3, name='运营部_发货通知', value='test@example.test', note='提醒', version='p3')],
    }

    def respond(route):
        request = route.request
        assert request.method == 'POST' and request.headers['x-permission-csrf'] == TOKEN
        key = urlsplit(request.url).path.split('/')[-1]
        body = request.post_data_json
        if body['action'] == 'list':
            return route.fulfill(json=dict(success=True, rows=rows[key], version='shop-version'))
        if key == 'shops':
            if len(body['operators']) == 1:
                assert body == dict(action='add', operators=['王小明'], shops='0，2', kinds=['1'])
            else:
                assert body == dict(action='add', operators=['王小明', '陈乐'], shops='0  2\n59', kinds=['1', '2'])
            shops = [0, 2] if len(body['operators']) == 1 else [0, 2, 59]
            groups = []
            for operator in body['operators']:
                for kind in map(int, body['kinds']):
                    group = dict(operator=operator, kind=kind, added=[], existing=[])
                    for shop in shops:
                        row = dict(operator=operator, shop=shop, kind=kind)
                        if row in rows[key]:
                            group['existing'].append(shop)
                        else:
                            group['added'].append(shop)
                            rows[key].append(row)
                    groups.append(group)
            return route.fulfill(json=dict(success=True, shop_count=len(shops), groups=groups,
                                           changed=sum(len(group['added']) for group in groups)))
        if key == 'computers':
            assert body == dict(action='last_used', id=2)
            return route.fulfill(json=dict(success=True, last_used='2026-12-19 09:30:00'))
        assert body == dict(action='update', id=3, version='p3', value='<新版>', note='提醒')
        rows[key][0]['value'] = body['value']
        return route.fulfill(json=dict(success=True, id=3))

    page.route(ORIGIN + '/api/admin/portal_records/*', respond)
    page.set_viewport_size(dict(width=1366, height=900))
    # A running older backend can serve the new template before its routes are loaded.
    page.route(ORIGIN + '/api/admin/portal_records/shops',
               lambda route: route.fulfill(status=404, content_type='text/html', body='Not Found'), times=1)
    page.locator('[data-tab=shops]').click()
    expect(page.locator('#problem')).to_contain_text('未找到该接口（404）')
    page.locator('#refresh').click()
    expect(page.locator('#problem')).to_be_hidden()
    page.get_by_role('button', name='王小明', exact=True).click()
    expect(page.locator('#recordSummary')).to_contain_text('运营 · 王小明')
    page.locator('#grantShops').click()
    expect(page.get_by_role('button', name='移除王小明')).to_be_visible()
    page.locator('[name=shops]').fill('0，2')
    page.locator('#recordSave').click()
    expect(page.locator('#recordError')).to_contain_text('至少选择一种权限类型')
    page.locator('[name=kinds][value="1"]').check()
    page.locator('#recordSave').click()
    expect(page.locator('#shopResults')).to_contain_text('已存在')
    expect(page.locator('#shopResults')).to_contain_text('已添加')
    expect(page.locator('tbody tr')).to_have_count(2)
    page.set_viewport_size(dict(width=390, height=844))
    page.locator('#recordSummary .danger').click()
    expect(page.locator('#recordHint')).to_contain_text('共 2 条记录')
    page.locator('#recordCancel').click()
    page.locator('#recordSummary').get_by_text('2 · 阅读', exact=False).click()
    page.locator('#grantShops').click()
    expect(page.locator('[name=kinds][value="2"]')).to_be_checked()
    page.get_by_role('button', name='移除王小明').click()
    page.locator('[name=shops]').fill('0  2\n59')
    page.locator('#recordSave').click()
    expect(page.locator('#recordError')).to_contain_text('至少选择一位运营')
    search = page.get_by_role('searchbox', name='搜索并选择运营')
    search.fill('新运营')
    page.get_by_role('button', name='添加姓名“新运营”').click()
    page.get_by_role('button', name='移除新运营').click()
    for name in ('王小明', '陈乐'):
        search.fill(name)
        page.get_by_role('checkbox', name=name).check()
    expect(page.locator('#recordFields .picker-title')).to_contain_text('已选 2 项')
    expect(page.locator('#recordSave')).to_be_in_viewport()
    for selector in ('#recordDialog', '.record-body', '#recordFields'):
        assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), selector
    page.locator('[name=kinds][value="1"]').check()
    page.locator('#recordSave').click()
    expect(page.locator('#shopResults summary')).to_have_text('2 位运营 · 3 家店铺 · 2 种权限，已添加 10 条，已存在 2 条')
    expect(page.locator('#shopResults')).to_contain_text('王小明 · 1 · 增删改 · 已存在 · 店铺 0、2')
    expect(page.locator('#shopResults')).to_contain_text('陈乐 · 2 · 阅读 · 已添加 · 店铺 0、2、59')
    expect(page.locator('tbody tr')).to_have_count(12)
    expect(page.locator('#lookup')).to_have_value('')
    page.locator('#revokeShops').click()
    expect(page.locator('[name=operator]')).to_have_value('')
    expect(page.locator('select[name=kind]')).to_be_visible()
    page.locator('#recordCancel').click()
    page.locator('[data-tab=computers]').click()
    page.get_by_role('button', name='PC_TEST_02').click()
    expect(page.locator('#recordHint')).to_contain_text('2026-12-19 09:30:00')
    page.locator('#recordCancel').click()
    page.locator('tbody .action').click()
    expect(page.locator('[name=serial]')).to_have_value('C123')
    expect(page.locator('#recordSave')).to_be_in_viewport()
    page.locator('#recordCancel').click()
    page.locator('[data-tab=parameters]').click()
    page.get_by_role('button', name='运营部_发货通知').click()
    page.locator('[name=value]').fill('<新版>')
    page.locator('#recordSave').click()
    expect(page.locator('tbody')).to_contain_text('<新版>')
    for selector in ('html', '#tabs', '#content', '.record-bar'):
        assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), selector
    page.locator('[data-tab=rules]').click()
    expect(page.locator('tbody')).to_contain_text('差评分析系统')


def check_arrivals(page):
    rows = []

    def respond(route):
        request = route.request
        assert request.method == 'POST' and request.headers['x-permission-csrf'] == TOKEN
        body = request.post_data_json
        action = body.pop('action')
        if action == 'list':
            matches = [row for row in rows if all(str(row[key]) == value for key, value in body.items())]
            return route.fulfill(json=dict(success=True, rows=matches))
        if action == 'add':
            assert body == dict(shop='73', name='陈乐')
            rows.append(dict(shop=73, name='陈乐', enabled=True, version='a1'))
        else:
            assert action == 'update'
            assert body == dict(original_shop=73, original_name='陈乐', version='a1',
                                shop='56', name='新接收人', enabled=False)
            rows[0].update(shop=56, name='新接收人', enabled=False, version='a2')
        return route.fulfill(json=dict(success=True, shop=rows[0]['shop'], name=rows[0]['name'], changed=True))

    page.route(ORIGIN + '/api/admin/portal_records/arrivals', respond)
    page.set_viewport_size(dict(width=1366, height=900))
    page.get_by_role('button', name='到货通知', exact=True).click()
    expect(page.locator('#shopTools')).to_be_hidden()
    expect(page.locator('#content')).to_contain_text('没有符合条件的到货通知权限')
    page.locator('#lookup').fill('73')
    page.locator('#runQuery').click()
    expect(page.locator('#recordSummary')).to_contain_text('店铺 · 73')
    page.locator('#addArrival').click()
    expect(page.get_by_label('店铺代号')).to_have_value('73')
    recipient = page.get_by_label('接收人姓名')
    expect(recipient).to_have_attribute('list', 'members')
    recipient.fill('陈乐')
    page.locator('#recordSave').click()
    expect(page.locator('tbody')).to_contain_text('已启用')
    page.get_by_role('button', name='陈乐', exact=True).click()
    expect(page.locator('#recordSummary')).to_contain_text('接收人 · 陈乐')
    page.locator('#addArrival').click()
    expect(recipient).to_have_value('陈乐')
    page.locator('#recordCancel').click()
    page.set_viewport_size(dict(width=390, height=844))
    page.get_by_role('button', name='修改权限').click()
    page.get_by_label('店铺代号').fill('56')
    recipient.fill('新接收人')
    page.get_by_label('通知状态').select_option('0')
    expect(page.locator('#recordSave')).to_be_in_viewport()
    page.locator('#recordSave').click()
    expect(page.locator('#lookup')).to_have_value('56')
    expect(page.locator('tbody')).to_contain_text('新接收人')
    expect(page.locator('tbody')).to_contain_text('已停用')
    for selector in ('html', '#tabs', '#content', '.record-bar'):
        assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), selector


def check_department_grants(page):
    saved = []
    departments = [dict(id='a', path='运营部'), dict(id='b', path='运营部 / 一组'), dict(id='c', path='研发部')]
    operators = ['王小明', '陈乐']

    def respond(route):
        request = route.request
        assert request.headers['x-permission-csrf'] == TOKEN
        body = request.post_data_json
        action = body.pop('action')
        if action == 'list':
            return route.fulfill(json=dict(success=True, rows=[]))
        if action == 'departments':
            return route.fulfill(json=dict(success=True, departments=departments))
        selection = dict(departments=['a', 'c'], include_children=True, shops='2 26 2', kinds=['1', '2'])
        if action == 'preview_departments':
            assert body == selection
            return route.fulfill(json=dict(success=True, paths=[item['path'] for item in departments],
                                           operators=operators, shops=[2, 26], kinds=[1, 2],
                                           excluded=['同名（多个账号同名）'], version='roster'))
        assert action == 'add_departments' and body == dict(selection, version='roster')
        saved.append(body)
        groups = [dict(operator=name, kind=kind, added=[26], existing=[2]) for name in operators for kind in (1, 2)]
        return route.fulfill(json=dict(success=True, groups=groups, shop_count=2, changed=4))

    page.route(ORIGIN + '/api/admin/portal_records/shops', respond)
    page.set_viewport_size(dict(width=1366, height=900))
    page.locator('[data-tab=shops]').click()
    page.get_by_role('button', name='按部门授权').click()
    search = page.get_by_role('searchbox', name='搜索并选择部门')
    expect(search).to_be_visible()
    expect(page.get_by_label('包含子部门')).not_to_be_checked()
    page.locator('[name=shops]').fill('2 26 2')
    page.locator('#recordSave').click()
    expect(page.locator('#recordError')).to_contain_text('至少选择一个部门')
    for name in ('运营部', '研发部'):
        search.fill(name)
        page.get_by_role('checkbox', name=name, exact=True).check()
    page.get_by_label('包含子部门').check()
    for kind in (1, 2):
        page.locator(f'[name=kinds][value="{kind}"]').check()
    page.get_by_role('button', name='预览授权').click()
    expect(page.locator('#recordFields')).to_contain_text('运营部 / 一组')
    expect(page.locator('#recordFields')).to_contain_text('同名（多个账号同名）')
    expect(page.locator('#recordHint')).to_contain_text('2 人开通 2 家店铺的 2 种权限')
    page.set_viewport_size(dict(width=390, height=844))
    page.get_by_role('button', name='返回修改').click()
    expect(page.locator('[name=shops]')).to_have_value('2 26 2')
    expect(page.get_by_label('包含子部门')).to_be_checked()
    expect(page.locator('#recordFields .picker-tags button')).to_have_count(2)
    page.get_by_role('button', name='预览授权').click()
    expect(page.locator('#recordTitle')).to_have_text('确认部门授权')
    expect(page.locator('#recordFields')).to_contain_text('陈乐')
    expect(page.locator('#recordSave')).to_be_in_viewport()
    assert not saved
    page.get_by_role('button', name='确认授权').click()
    expect(page.locator('#shopResults summary')).to_contain_text('部门授权 · 2 位成员 · 2 家店铺 · 2 种权限')
    expect(page.locator('#shopResults')).to_contain_text('已添加 4 条，已存在 4 条')
    assert len(saved) == 1
    for selector in ('html', '#shopTools', '#shopResults'):
        assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), selector


def main():
    mock = MockPortal()
    errors = []
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, executable_path=os.getenv('PORTAL_TEST_BROWSER')
                                          or (str(EDGE) if EDGE.exists() else None))
        page = browser.new_page(viewport=dict(width=1366, height=900), service_workers='block')
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', mock.respond)
        page.goto(ORIGIN + '/permission_management')
        check_rules(page, mock)
        check_cards(page, mock)
        check_person(page, mock)
        check_mobile(page)
        check_records(page)
        check_arrivals(page)
        check_department_grants(page)
        assert not errors, errors
        browser.close()
    print('权限管理七个选项卡的桌面和手机测试通过，未连接数据库。')


if __name__ == '__main__':
    main()
