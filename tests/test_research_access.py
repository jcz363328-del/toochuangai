import json
from unittest.mock import Mock, patch

import pytest
from flask import g, session

from test_research_agent import knowledge, web_client
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_access import ResearchAccess, ScopedResearchStore, catalog_group
from Department.流程与AI部.research_feishu import FeishuResearchReader, SourceError, sync_catalog
from Department.流程与AI部.research_history import ResearchHistory


def add_groups(store):
    for group in ('COMMON', 'TK', 'LKK'):
        store.save(source_id=group, title=f'{group}私有标题', url=f'https://a.feishu.cn/docx/{group}',
                   kind='调研', content=f'胶水研究：{group}秘密回答', origin='catalog:test')
    policy = ResearchAccess(store)
    policy.sync_groups([{'source_id': group, 'project_group': group, 'department': department} for group, department in
                        [('COMMON', '亚马逊运营部'), ('TK', '新业务拓展部'), ('LKK', '彩妆品类事业部')]])
    return policy


def scoped(store, group):
    return ScopedResearchStore(store, {'user_id': 'test', 'group': 'FULL' if group == 'LKK' else 'SHARED'})


def test_research_login_directory_and_rule_rebind(knowledge):
    from migrations import rebind_user_research_access as migrate

    cursor = Mock()
    cursor.fetchall.return_value = [('ou_current', '测试一')]
    target = [{'name': '测试一', 'user_id': 'ou_current'}]
    assert routes.directory_people(cursor, '测试一') == target
    assert "FROM dbo.feishu_id_tc " in cursor.execute.call_args.args[0]
    policy = ResearchAccess(knowledge)
    policy.set_rule('user', 'ou_old', '测试一', 'LKK', 'test')
    old = [{'name': '测试一', 'user_id': 'ou_old'}]
    status = dict(is_activated=True, is_frozen=False, is_resigned=False, is_exited=False, is_unjoin=False)
    reader = Mock()
    reader.get.return_value = {'user': {'open_id': 'ou_current', 'status': status, 'name': '测试一'}}

    def directory(_, query, legacy=False):
        result = old if legacy else target
        return result if query in result[0].values() else []

    with patch.object(migrate, 'directory_people', side_effect=directory):
        with patch.dict(status, is_resigned=True), pytest.raises(ValueError):
            migrate.plan_rebind(policy.rules(), cursor, reader)
        plan = migrate.plan_rebind(policy.rules(), cursor, reader)
        assert len(plan) == 1
        migrate.apply_rebind(policy, plan)
        assert not migrate.plan_rebind(policy.rules(), cursor, reader)
    assert policy.legacy_principal({'user_id': 'ou_old', 'name': '测试一'})['group'] == 'COMMON'
    assert policy.legacy_principal({'user_id': 'ou_current'})['group'] == 'LKK'
    assert any(event['action'] == 'rebind_user' for event in policy.audit())
    with patch.object(migrate, 'directory_people', return_value=target + old), pytest.raises(ValueError):
        migrate.plan_rebind(policy.rules(), cursor, reader)


def test_rebinding_rolls_back_batch_if_access_changed(knowledge):
    from migrations.rebind_user_research_access import apply_rebind

    policy = ResearchAccess(knowledge)
    policy.set_rule('user', 'ou_old1', '测试甲', 'LKK', 'test')
    policy.set_rule('user', 'ou_old2', '测试乙', 'TK', 'test')
    rows = [r for r in policy.rules() if r['subject_type'] == 'user']
    policy.delete_rule(rows[1]['id'], 'test')
    before = policy.rules(), policy.revision(), policy.audit()
    with pytest.raises(ValueError):
        apply_rebind(policy, [(rows[0], 'ou_new1'), (rows[1], 'ou_new2')])
    assert (policy.rules(), policy.revision(), policy.audit()) == before


def login_group(client, group):
    departments = {'LKK': ['流程与AI部'], 'TK': ['TK运营部'], 'COMMON': ['供应链中心']}
    client.application.extensions['research_access_identity'] = lambda owner: {
        'user_id': owner, 'name': owner, 'department_names': departments[group]}


@pytest.mark.parametrize('owner,enabled,remote,host,forwarded,debug,preview,expected', [
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', False, '', None, 'LKK'),
    ('dev_operation1_user_001', '1', '127.0.0.1', 'localhost', False, '', None, 'COMMON'),
    ('real-member', '1', '127.0.0.1', 'localhost', False, '', None, 'COMMON'),
    ('dev_admin_user_001', '0', '127.0.0.1', 'localhost', False, '', None, 'COMMON'),
    ('dev_admin_user_001', '1', '192.168.1.2', 'localhost', False, '', None, 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'example.com', False, '', None, 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', True, '', None, 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', False, 'signed', None, 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', False, 'legacy', None, 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', False, '', 'other-member', 'COMMON'),
    ('dev_admin_user_001', '1', '127.0.0.1', 'localhost', False, '', 'dev_admin_user_001', 'COMMON'),
])
def test_local_admin_scope_is_temporary_and_never_inherited_by_preview_or_remote_requests(
        web_client, owner, enabled, remote, host, forwarded, debug, preview, expected):
    app = web_client.application
    login_group(web_client, 'COMMON')
    app.config['LOCAL_SUPERADMIN_LOOPBACK_BOUND'] = True
    with app.app_context():
        knowledge = routes.store()
        policy = add_groups(knowledge)
        original_rules = policy.rules()
    with patch.dict('os.environ', TC_LOCAL_SUPERADMIN=enabled), app.test_request_context(
            '/', base_url='http://' + host, environ_base={'REMOTE_ADDR': remote},
            headers={'X-Forwarded-For': '1.2.3.4'} if forwarded else {}):
        session['feishu_user_id'] = owner
        if debug == 'signed':
            g.permission_debug_state = {'user_open_id': 'other-member'}
        elif debug == 'legacy':
            session['permission_debug_user_open_id'] = 'other-member'
        scoped_store = routes.scoped_store(knowledge, user_id=preview)
        assert scoped_store.principal['group'] == ('FULL' if expected == 'LKK' else 'SHARED')
        assert len(scoped_store.sources()) == (3 if expected == 'LKK' else 1)
        assert policy.rules() == original_rules


def test_local_admin_can_open_console_and_read_all_without_persisting_a_rule(web_client):
    app = web_client.application
    login_group(web_client, 'COMMON')
    app.config['LOCAL_SUPERADMIN_LOOPBACK_BOUND'] = True
    with app.app_context():
        add_groups(routes.store())
    with web_client.session_transaction() as state:
        state['feishu_user_id'] = 'dev_admin_user_001'
    with patch.dict('os.environ', TC_LOCAL_SUPERADMIN='1'):
        library = web_client.get('/api/ai/user-research/library').json
        assert library['access']['reason'] == '本地管理员'
        assert library['can_admin_access'] and library['can_manage']
        assert len(library['sources']) == 3
        overview = web_client.get('/api/ai/user-research/access')
        assert overview.status_code == 200
        assert 'rules' not in overview.json
        with app.app_context():
            assert all(rule['subject_key'] != 'dev_admin_user_001' for rule in ResearchAccess(routes.store()).rules())


@pytest.mark.parametrize('value,expected', [(None, 'COMMON'), ('', 'COMMON'), (' LKK项目 ', 'LKK'), ('TK', 'TK'), ('tk项目组', 'TK'), ('unrecognised', 'UNCLASSIFIED')])
def test_project_labels(value, expected):
    assert catalog_group(value) == expected


def test_legacy_rules_remain_readable_for_audit(knowledge):
    policy = ResearchAccess(knowledge)
    for name in ('董事会', '用户体验与运营部', '流程与AI部', 'AI部'):
        assert policy.legacy_principal({'user_id': 'one', 'department_names': [name]})['group'] == 'LKK'
    for name in ('新业务拓展部', '内容生产工厂', 'TK运营部'):
        assert policy.legacy_principal({'user_id': 'one', 'department_names': [name]})['group'] == 'TK'
    assert policy.legacy_principal({'user_id': 'unlisted', 'name': '孙洁', 'department_names': []})['group'] == 'COMMON'
    assert policy.legacy_principal({'user_id': 'one', 'department_names': ['流程与AI部', 'TK运营部']})['group'] == 'LKK'
    key = policy.set_rule('user', 'one', '人员一', 'TK', 'admin')
    assert policy.legacy_principal({'user_id': 'one', 'department_names': ['流程与AI部']})['group'] == 'TK'
    policy.set_rule('user', 'one', '人员一', 'COMMON', 'admin', rule_id=key)
    assert policy.legacy_principal({'user_id': 'one', 'department_names': ['流程与AI部']})['group'] == 'COMMON'
    policy.delete_rule(key, 'admin')
    assert policy.legacy_principal({'user_id': 'one', 'department_names': ['流程与AI部']})['group'] == 'LKK'
    assert policy.legacy_principal({'user_id': 'child', 'department_names': ['子团队']}, lambda root: root == '内容生产工厂')['group'] == 'TK'


def test_deleted_default_department_rule_is_not_recreated(knowledge):
    policy = ResearchAccess(knowledge)
    rule = next(rule for rule in policy.rules() if rule['name'] == 'TK运营部')
    policy.delete_rule(rule['id'], 'admin')
    assert all(rule['name'] != 'TK运营部' for rule in ResearchAccess(knowledge).rules())


@pytest.mark.parametrize('group,visible', [('COMMON', {'COMMON'}), ('TK', {'COMMON'}), ('LKK', {'COMMON', 'TK', 'LKK'})])
def test_scoped_library_search_snapshots_and_export(knowledge, group, visible):
    add_groups(knowledge)
    store = scoped(knowledge, group)
    assert {source['id'] for source in store.sources()} == visible
    assert {source['source_id'] for source in store.retrieve('胶水研究')} == visible
    assert {source['id'] for source in store.export_archive()['sources']} == visible
    for key in ('COMMON', 'TK', 'LKK'):
        assert bool(store.snapshot(key)) == (key in visible)
    assert store.export_archive()['source_count'] == len(visible)


def test_unknown_sources_are_lkk_only_and_empty_scope_never_expands(knowledge):
    knowledge.save(source_id='unknown', title='胶水未知分组', url='https://a.feishu.cn/docx/unknown', content='胶水秘密')
    assert scoped(knowledge, 'COMMON').sources() == []
    assert scoped(knowledge, 'TK').retrieve('胶水') == []
    assert len(scoped(knowledge, 'LKK').sources()) == 1


def test_manual_upload_and_duplicate_urls_follow_stricter_parent(knowledge):
    policy = add_groups(knowledge)
    knowledge.save(source_id='copy', title='上传副本', url='https://a.feishu.cn/docx/LKK?from=from_copylink', content='胶水复制正文')
    knowledge.save(source_id='file', title='Excel回答', url='https://a.feishu.cn/docx/file', content='胶水文件回答', metadata={'related_source_id': 'LKK'})
    policy.override_source('copy', 'COMMON', 'admin')
    assert not scoped(knowledge, 'TK').can_read('copy')
    assert not scoped(knowledge, 'TK').can_read('file')
    knowledge.save(source_id='duplicate', title='目录重复', url='https://a.feishu.cn/docx/LKK', content='胶水重复正文', origin='catalog:test')
    policy.sync_groups([{'source_id': 'duplicate', 'project_group': 'COMMON'}])
    assert not scoped(knowledge, 'TK').can_read('duplicate')
    policy.sync_groups([{'source_id': 'LKK', 'project_group': 'COMMON'}])
    assert not scoped(knowledge, 'COMMON').can_read('file')
    policy.assign('LKK', 'TK运营部', 'admin')
    policy.assign('duplicate', 'TK运营部', 'admin')
    assert scoped(knowledge, 'COMMON').can_read('file')


def test_manual_sources_use_visible_unambiguous_catalog_tags(knowledge):
    url = 'https://a.feishu.cn/docx/Study'
    knowledge.save(source_id='parent', origin='catalog:test', title='目录', url=url, content='内容',
                   topic='簇毛', subtopic='棕毛')
    knowledge.save(source_id='copy', title='副本', url=url + '?from=copy', content='正文')
    knowledge.save(source_id='file', title='文件', url=url + 'File', topic='导入标题', content='正文',
                   metadata={'related_source_id': 'parent'})
    policy = ResearchAccess(knowledge)
    policy.sync_groups([{'source_id': 'parent', 'project_group': 'LKK'}])
    assert not scoped(knowledge, 'COMMON').sources()
    assert {(s['topic'], s['subtopic']) for s in scoped(knowledge, 'LKK').sources()} == {('簇毛', '棕毛')}
    assert knowledge.snapshot('file')['topic'] == '导入标题'
    knowledge.save(source_id='second', origin='catalog:test', title='同链接', url=url, content='其他正文',
                   topic='其他主题')
    by_id = {s['id']: s for s in scoped(knowledge, 'LKK').sources()}
    assert by_id['copy']['topic'] == by_id['copy']['subtopic'] == ''
    assert by_id['file']['subtopic'] == '棕毛'


def test_group_change_applies_to_old_versions_and_history(knowledge):
    policy = add_groups(knowledge)
    old = knowledge.snapshot('COMMON')
    answer = {'mode': 'analysis', 'sources': [{'source_id': 'COMMON', 'content': '旧的秘密', 'digest': old['digest']}],
              'statistics': [], 'findings': [{'text': '旧的敏感结论'}], 'actions': [], 'gaps': []}
    assert scoped(knowledge, 'COMMON').sanitize_answer(answer) == answer
    policy.assign('COMMON', '彩妆品类事业部', 'admin')
    assert scoped(knowledge, 'COMMON').snapshot('COMMON', old['digest']) is None
    masked = scoped(knowledge, 'COMMON').sanitize_answer(answer)
    assert masked['mode'] == 'access_changed' and masked['sources'] == [] and masked['findings'] == []
    assert '秘密' not in json.dumps(masked, ensure_ascii=False)
    policy.override_source('COMMON', 'COMMON', 'admin')
    assert not scoped(knowledge, 'COMMON').snapshot('COMMON', old['digest'])
    policy.assign('COMMON', 'TK运营部', 'admin')
    policy.sync_groups([{'source_id': 'COMMON', 'project_group': 'LKK'}])
    assert scoped(knowledge, 'COMMON').snapshot('COMMON', old['digest'])
    policy.assign('COMMON', '', 'admin')
    assert not scoped(knowledge, 'COMMON').snapshot('COMMON', old['digest'])


def test_catalog_requires_owner_column_and_classifies_even_when_body_read_fails(knowledge):
    reader = FeishuResearchReader(lambda: 'test')
    reader.resolve = Mock(return_value=('bitable', 'base', '目录'))
    reader.pages = Mock(side_effect=[[{'table_id': 'one'}], [{'field_name': '用研主题'}]])
    with pytest.raises(SourceError, match='部门或需求方'):
        reader.catalog()
    policy = add_groups(knowledge)
    reader = Mock()
    reader.catalog.return_value = [{'source_id': 'COMMON', 'title': '目录', 'url': 'https://a.feishu.cn/docx/COMMON',
                                   'linked': True, 'kind': '调研', 'department': '新业务拓展部', 'project_group': 'COMMON'}]
    reader.read.side_effect = SourceError('权限变化')
    job, _ = knowledge.start_job()
    sync_catalog(knowledge, reader, job)
    assert knowledge.snapshot('COMMON')
    assert not scoped(knowledge, 'COMMON').snapshot('COMMON')


@pytest.mark.parametrize('group,visible', [('COMMON', {'COMMON'}), ('TK', {'COMMON'}), ('LKK', {'COMMON', 'TK', 'LKK'})])
def test_http_enforces_list_direct_links_exports_and_model_input(web_client, group, visible):
    with web_client.application.app_context():
        knowledge = routes.store()
        add_groups(knowledge)
        job, _ = knowledge.start_job()
        knowledge.update_job(job, message='正在读取：LKK秘密标题')
    login_group(web_client, group)
    captured = []
    web_client.application.extensions['research_chat_complete'] = lambda messages: captured.append(messages) or '{}'
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'test')):
        response = web_client.get('/api/ai/user-research/library')
        assert {source['id'] for source in response.json['sources']} == visible
        if group != 'LKK':
            assert response.json['job'] is None
            assert 'LKK秘密标题' not in response.get_data(as_text=True)
        for key in ('COMMON', 'TK', 'LKK'):
            assert web_client.get(f'/ai/user-research/sources/{key}').status_code == (200 if key in visible else 404)
        exported = web_client.get('/api/ai/user-research/export')
        if group == 'LKK':
            assert {source['id'] for source in exported.json['sources']} == visible
        else:
            assert exported.status_code == 403
        result = web_client.post('/api/ai/user-research/analyze', json={'question': '胶水研究'}, headers={'X-Research-CSRF': web_client.csrf_token})
        assert result.status_code == 200
        payload = json.loads(captured[0][1]['content'])
        assert {entry['title'] for entry in payload['evidence']} == {key + '私有标题' for key in visible}
        if group != 'LKK':
            assert web_client.post('/api/ai/user-research/analyze', json={'question': '胶水研究', 'source_ids': ['LKK']}, headers={'X-Research-CSRF': web_client.csrf_token}).status_code == 403


def test_history_retry_and_inflight_analysis_recheck_current_policy(web_client):
    with web_client.application.app_context():
        knowledge = routes.store()
        policy = add_groups(knowledge)
    login_group(web_client, 'LKK')
    headers = {'X-Research-CSRF': web_client.csrf_token}
    def complete(messages):
        evidence = json.loads(messages[1]['content'])['evidence']
        ref = next(item['evidence_id'] for item in evidence if item['title'].startswith('LKK'))
        login_group(web_client, 'TK')
        return json.dumps({'findings': [{'text': 'LKK机密结论', 'evidence_ids': [ref]}]})
    web_client.application.extensions['research_chat_complete'] = complete
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'test')):
        answer = web_client.post('/api/ai/user-research/analyze', json={'question': '胶水研究', 'request_id': 'stable'}, headers=headers)
        assert answer.status_code == 200 and answer.json['mode'] == 'access_changed'
        assert '机密结论' not in answer.get_data(as_text=True)
        detail = web_client.get('/api/ai/user-research/conversations/' + answer.json['conversation_id'])
        assert detail.json['turns'][0]['answer']['mode'] == 'access_changed'
        retry = web_client.post('/api/ai/user-research/analyze', json={'question': '胶水研究', 'request_id': 'stable'}, headers=headers)
        assert retry.json['mode'] == 'access_changed'


def test_console_denies_non_admin_even_if_the_module_permission_is_granted(web_client):
    headers = {'X-Research-CSRF': web_client.csrf_token}
    for group in ('COMMON', 'TK'):
        login_group(web_client, group)
        with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'test')):
            assert web_client.get('/api/ai/user-research/access').status_code == 403
            assert web_client.post('/api/ai/user-research/access/rules', json={'subject_type': 'user', 'subject_key': 'research-user', 'access_group': 'LKK'}, headers=headers).status_code == 403
            assert web_client.post('/api/ai/user-research/access/sync', json={}, headers=headers).status_code == 403
            data = {'title': group, 'url': f'https://a.feishu.cn/docx/{group}', 'content': '资料正文'}
            assert web_client.post('/api/ai/user-research/import', json=data, headers=headers).status_code == 201
    login_group(web_client, 'LKK')
    with patch.object(routes.permission_manager, 'check_user_permission', side_effect=lambda uid, key: (key == 'user_research', 'test')):
        assert web_client.get('/api/ai/user-research/access').status_code == 403


def test_console_writes_are_csrf_protected_audited_and_validate_identities(web_client):
    with web_client.application.app_context():
        add_groups(routes.store())
    headers = {'X-Research-CSRF': web_client.csrf_token}
    login_group(web_client, 'LKK')
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'test')), \
         patch.object(routes, 'lookup_people', side_effect=lambda q: [{'user_id': 'ou_test', 'name': '人员一'}] if q == 'ou_test' else []):
        data = {'subject_type': 'user', 'subject_key': 'ou_test', 'access_group': 'TK'}
        assert web_client.post('/api/ai/user-research/access/rules', json=data).status_code == 403
        prefix = '/api/ai/user-research/access/'
        assert web_client.post(prefix + 'rules', json=data, headers=headers).status_code == 410
        target = prefix + 'sources/LKK'
        assert web_client.patch(target, json={'department': '供应链中心'}).status_code == 403
        for invalid in ({'group': 'COMMON'}, {'department': '线下运营部'}, {'department': []}):
            assert web_client.patch(target, json=invalid, headers=headers).status_code == 400
        assert web_client.patch(target, json={'department': '供应链中心'}, headers=headers).status_code == 200
        audit = web_client.get('/api/ai/user-research/access').json['audit']
        assert audit[0]['action'] == 'assign_department' and audit[0]['after_value']['department'] == '供应链中心'


def test_common_entry_is_independent_from_ai_department():
    from core.permissions.department_permissions import PERMISSION_CONFIG
    from core.permissions.permission_seed_data import build_permission_seed_rows
    rows = {row['gongneng']: row for row in build_permission_seed_rows(PERMISSION_CONFIG)}
    assert rows['user_research']['bumen'] == 'all'
    assert rows['user_research']['fujigongneng'] == ''
    from migrations.seed_user_research_permissions import MANAGEMENT_DEPARTMENTS
    assert rows['user_research_manage']['bumen'] == MANAGEMENT_DEPARTMENTS == 'AI部；流程与AI部；用户体验与运营部'


@pytest.mark.parametrize('department,admin', [
    ('流程与AI部', True), ('AI部', True), ('用户体验与运营部', True), ('研发部', False), ('品牌中心', False),
])
def test_research_management_requires_department_and_management_grant(web_client, department, admin):
    from core.permissions.department_permissions import PERMISSION_CONFIG
    from core.permissions.permission_seed_data import build_permission_seed_rows

    records = {row['gongneng']: dict(row, function_name=row['gongneng'])
               for row in build_permission_seed_rows(PERMISSION_CONFIG)
               if row['gongneng'] in ('user_research', 'user_research_manage')}
    app = web_client.application
    app.extensions.pop('research_access_identity')
    with app.app_context():
        add_groups(routes.store())
    manager = routes.permission_manager
    with patch.dict('os.environ', TC_LOCAL_SUPERADMIN='0'), \
         patch.object(manager, 'get_permission_records', return_value=records), \
         patch.object(manager, 'get_user_permission_overrides', return_value={}), \
         patch.object(manager, 'get_user_departments', return_value=[{'name': department, 'department_id': 'fixture', 'status': 'active'}]):
        library = web_client.get('/api/ai/user-research/library').get_json()
        assert library['can_admin_access'] is admin and library['can_manage'] is admin
        assert len(library['sources']) == (0 if department == '研发部' else 3)
        assert web_client.get('/api/ai/user-research/access').status_code == (200 if admin else 403)
        response = web_client.post('/api/ai/user-research/import', headers={'X-Research-CSRF': web_client.csrf_token},
                                   json={'title': '部门测试', 'url': 'https://a.feishu.cn/file/test', 'content': '问卷内容'})
        assert library['access']['can_import_sources'] is (department != '研发部')
        assert response.status_code == (201 if department != '研发部' else 403)


@pytest.mark.parametrize('department', ['品牌中心', '董事会', '彩妆品类事业部', '新业务拓展部', 'TK运营部', '总经办'])
def test_library_admin_endpoints_recheck_current_department(web_client, department):
    prefix = '/api/ai/user-research/'
    names = ['用户体验与运营部']
    web_client.application.extensions['research_access_identity'] = lambda uid: {'user_id': uid, 'department_names': names}
    headers = {'X-Research-CSRF': web_client.csrf_token}
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'granted')):
        assert web_client.get(prefix + 'access/me').json['can_admin_access']
        assert web_client.get(prefix + 'export').status_code == 200
        names[:] = [department]
        assert not web_client.get(prefix + 'access/me').json['can_admin_access']
        assert not web_client.get(prefix + 'library').json['can_manage']
        for path in ['access', 'access/departments', 'access/people', 'access/preview', 'export']:
            assert web_client.get(prefix + path).status_code == 403, path
        for method, path in [('POST', 'access/sync'), ('PATCH', 'access/sources/sample'),
                             ('POST', 'sync'), ('DELETE', 'sources/sample')]:
            assert web_client.open(prefix + path, method=method, json={}, headers=headers).status_code == 403, path
        data = {'title': '新增资料', 'url': 'https://a.feishu.cn/docx/new', 'content': '资料正文'}
        response = web_client.post(prefix + 'import', json=data, headers=headers)
        assert response.status_code == (403 if department == '总经办' else 201)
