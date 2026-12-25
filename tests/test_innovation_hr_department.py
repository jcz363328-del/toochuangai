"""Exercise the HR rename without writing to SQL Server or sending messages."""
from io import BytesIO

import pytest
from flask import session
from openpyxl import load_workbook

from innovation import innovation_blueprint, specials, web_app  # noqa: F401
from innovation.config import DEPARTMENT_FEISHU_MAPPING, DEPARTMENTS
from innovation.pending_reminder import build_pending_reminder_message, group_projects_by_assignee
from integrations.feishu.department_forwarding import _parse_forward_departments


OLD = '人力行政部'
NEW = '人力资源与行政部'


@pytest.mark.parametrize('previous_meeting', ['review', 'group'])
def test_old_draw_still_excludes_current_name(monkeypatch, previous_meeting):
    def read(sql, single=False):
        if single:
            return 1
        if f"meeting_type = N'{previous_meeting}'" not in sql:
            return []
        if 'selected_at, selected_by' in sql:
            return [(OLD, None, '历史导入')]
        if 'TOP 1 draw_batch' in sql and 'TOP 2 department' not in sql:
            return ['batch-1']
        return [OLD]

    monkeypatch.setattr(web_app, 'sf_db', read)
    monkeypatch.setattr(web_app, '_ensure_innovation_meeting_draw_storage', lambda: None)
    monkeypatch.setattr(web_app.app, 'secret_key', 'test-only')
    with web_app.app.test_request_context('/'):
        session['feishu_user_id'] = 'test'
        data = web_app.innovation_meeting_draw_state().get_json()
    assert data['departments'].count(NEW) == 1
    assert OLD not in str(data)
    assert NEW in web_app.INNOVATION_MEETING_INITIAL_SELECTIONS['review']
    meeting = data['meetings'][previous_meeting]
    assert meeting['selected'] == meeting['latest_result'] == [NEW]
    assert meeting['selected_details'] == [{'department': NEW, 'selected_at': '历史导入'}]
    assert NEW not in data['meetings']['review']['candidates']
    assert (NEW in data['meetings']['group']['candidates']) == (previous_meeting == 'review')


def test_export_keeps_current_name_and_deduplicates_receivers(tmp_path, monkeypatch):
    names = [NEW, OLD, '人力', '人力规划组']
    rows = [(i, '测试', name, '', '', '', '', '', '', '', f'{OLD}, {NEW}', '', '', '')
            for i, name in enumerate(names, 1)]
    monkeypatch.setattr(web_app, 'sf_db', lambda sql: rows)
    monkeypatch.setitem(web_app.APP_CONFIG, 'export_folder', str(tmp_path))
    with web_app.app.test_request_context('/'):
        response = web_app.export_innovations()
        response.direct_passthrough = False
        try:
            workbook = load_workbook(BytesIO(response.get_data()))
        finally:
            response.close()
    data = list(workbook.active.values)[1:]
    assert [row[2] for row in data] == [NEW, NEW, NEW, '人力规划组']
    assert all(row[10] == NEW for row in data)


def test_multi_department_card_and_special(monkeypatch):
    class Cards:
        def departments(self, names):
            return {name: f'{OLD} / {NEW} / 品牌中心' for name in names}

    monkeypatch.setattr(web_app, 'cache_store', Cards)
    items = [{'initiator': '甲'}]
    web_app._attach_initiator_departments(items)
    assert items[0]['initiator_department'] == f'{NEW} / 品牌中心'
    monkeypatch.setattr(specials, 'sf_db', lambda sql: [])
    item = specials._special_from_row((1, '001', '', '', '', '', f'{OLD}, 品牌中心',
                                       OLD, 'caogao', 0, '', None, None))
    assert item['fabu_bumen'] == f'{NEW}, 品牌中心'
    assert item['chengjie_bumen'] == NEW


def test_legacy_names_share_one_reminder_and_contact_mapping():
    assert DEPARTMENTS.count(NEW) == 1 and OLD not in DEPARTMENTS
    assert DEPARTMENT_FEISHU_MAPPING[NEW] == DEPARTMENT_FEISHU_MAPPING[OLD]
    items = [{'assignee': name} for name in ('人力', OLD, NEW)]
    assert group_projects_by_assignee(items) == {NEW: items}
    assert NEW in build_pending_reminder_message(OLD, [])
    assert _parse_forward_departments(f'发给{OLD}，同步{NEW}') == [NEW]
