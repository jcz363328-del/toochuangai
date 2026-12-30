"""Build permission-scoped workspace catalogs."""

from __future__ import annotations

from core import workspace_layout


def dashboard_workspace_catalog(
    accessible,
    *,
    _OPERATION_DEPT_FUNCTIONS,
    _can_access_ai_workspace,
    _normalize_dashboard_functions,
    _permission_debug_effective_state,
    app,
    jsonify,
    permission_manager,
    render_template,
    session,
    url_for,
    management=False,
):
    from urllib.parse import urlsplit
    from core.utils.dashboard_workspace import extract_features, template_catalog_context, view_permission_keys
    user_id = session.get('feishu_user_id')
    if not user_id:
        return jsonify({'success': False}), 401
    if accessible is None:
        accessible = permission_manager.get_user_accessible_functions(user_id)
    can_access_ai_workspace = _can_access_ai_workspace()
    permission_names = {item['function_name'] for item in accessible}
    catalog_functions = [{'function_name': key} for key in permission_manager.get_permission_records()]

    def allowed(key):
        return key in permission_names

    debug_state = _permission_debug_effective_state()
    effective_name = str(
        debug_state.get('user_name') or session.get('permission_debug_user_name')
        or session.get('feishu_user_name') or ''
    ).strip()
    developer_sales_allowed = allowed('ai_dept') or can_access_ai_workspace or effective_name == '杨悦'
    developer_sales_path = url_for('developer_product_sales.page')
    routes = []
    for rule in app.url_map.iter_rules():
        if 'GET' not in rule.methods or rule.arguments - set((rule.defaults or {}).keys()):
            continue
        view = app.view_functions[rule.endpoint]
        keys = view_permission_keys(view)
        if keys:
            routes.append({'path': rule.rule, 'allowed': all(allowed(key) for key in keys), 'permissions': keys})
        elif rule.endpoint.startswith('developer_product_sales.'):
            routes.append({'path': rule.rule, 'allowed': developer_sales_allowed,
                           'permissions': ['ai_dept']})
    route_permissions = {route['path']: route['permissions'] for route in routes}
    route_permissions[url_for('business_analysis')] = ['business_analysis']
    route_permissions[url_for('tk_seedance')] = ['tk_project_seedance']
    route_permissions[url_for('seedance_web.seedance_web_index')] = ['seedance_video']
    # These views still check AI membership in addition to any function grant.
    ai_only_paths = {url_for(endpoint) for endpoint in (
        'ai_modules', 'replenishment_vben_page', 'video_claw', 'toonflow', 'lunch_push_page')}
    public_listing_paths = {url_for('listing_agent.index'), url_for('listing_agent.aba_ranking_dashboard')}
    joint_allowed = allowed('tk_dashboard_full') or allowed('tk_joint_dashboard_all') or any(permission.startswith('tk_joint_shop_') for permission in permission_names)
    operation_ids = sorted(_OPERATION_DEPT_FUNCTIONS) + ['newcomer_group']
    departments = workspace_layout.department_groups()
    # 店铺看板来自多个旧模板。按实际路由分组，保留卡片原名和逐项鉴权。
    tk_operations_paths = {url_for(endpoint) for endpoint in (
        'daily_replenishment_tiktok.page', 'tk_dashboard.tk_dashboard_page',
        'tk_dashboard.tk_dashboard_82_page', 'tk_dashboard.tk_dashboard_88_page',
        'tk_dashboard.tk_dashboard_90_page', 'tk_dashboard.tk_dashboard_sz_page',
        'tk_dashboard.tk_dashboard_project_page', 'tk_monthly_target_import',
        'tk_customer_service',
    )}
    sources = ['operations'] + [
        item['function_name'] for item in _normalize_dashboard_functions([])
        if item['function_name'] in workspace_layout.LEGACY_GROUPS or item['function_name'] in departments
    ]
    for key in sources:
        group = departments[workspace_layout.LEGACY_GROUPS.get(key, key)]
        ids = operation_ids if key == 'operations' else [key]
        for dept_id in ids:
            endpoint = None
            try:
                if dept_id in operation_ids or dept_id in {'tech_dept', 'visual_design_dept', 'photography_dept', 'procurement_dept', 'general_office', 'rd_dept', 'shenzhen_dept'}:
                    html = render_template('主站/operation_dept.html', dept_id=dept_id, dept_name=group['name'],
                        user_id=user_id, user_name=session.get('feishu_user_name', ''),
                        can_view_review_analysis=True, can_view_amazon_reply=True,
                        # 经营分析在工作台只由董事会提供，避免重复提取旧部门页的入口。
                        can_business_analysis=False,
                        can_view_tk_90=True, can_view_tk_82=True, can_view_tk_88=True)
                    candidates = extract_features(html, '/' + dept_id)
                else:
                    endpoint = {'tk_project_group': 'tk_project', 'ai_dept': 'ai_modules', 'finance_dept': 'finance_modules', 'hr_admin_dept': 'hr_admin_modules'}.get(dept_id)
                    if endpoint:
                        template = {'tk_project_group': '内容生产工厂/tk_project.html', 'ai_dept': '流程与AI部/ai_modules.html', 'finance_dept': '财务部/finance_modules.html', 'hr_admin_dept': '人力资源与行政部/hr_admin_modules.html'}[dept_id]
                        context = dict(user_id=user_id, user_name=session.get('feishu_user_name', ''), accessible_functions=catalog_functions,
                            can_view_joint_dashboard=True)
                        source = app.jinja_env.loader.get_source(app.jinja_env, template)[0]
                        flags, template_permissions = template_catalog_context(source)
                        context.update(flags)
                        context['accessible_functions'] = catalog_functions + [{'function_name': permission} for permission in template_permissions]
                        candidates = extract_features(render_template(template, **context), url_for(endpoint))
                    else:
                        candidates = []
                for item in candidates:
                    path = urlsplit(item['href']).path
                    inline_action = dept_id in {'finance_dept', 'hr_admin_dept'} and '#' in item['href'] and path == url_for(endpoint)
                    required = route_permissions.get(path, [])
                    if item['permission'] and item['permission'] not in required:
                        required = required + [item['permission']]
                    inline_tool = '#' in item['href'] and dept_id not in operation_ids and endpoint and path == url_for(endpoint)
                    if not required and inline_tool and item.get('scopePermission'):
                        required = [item['scopePermission']]
                    if dept_id == 'ai_dept' and path == url_for('listing_agent.index') and urlsplit(item['href']).fragment == 'abaRankingImport':
                        required = ['listing_agent_aba_import']
                    if inline_action and not required:
                        required = [dept_id]
                    item['required_permissions'] = required
                    item['allowed'] = all(allowed(permission) for permission in required)
                    if dept_id == 'ai_dept' and not can_access_ai_workspace and (
                            path in ai_only_paths or (not required and path not in public_listing_paths)):
                        item['allowed'] = False
                    if dept_id == 'tk_project_group' and path == url_for('tk_dashboard.tk_dashboard_project_page'):
                        item['allowed'] = joint_allowed
                        item['required_permissions'] = ['tk_dashboard_full / tk_joint_dashboard_all / tk_joint_shop_*']
                    target = group
                    if (dept_id in operation_ids or dept_id == 'tk_project_group') and path in tk_operations_paths:
                        target = departments['tk_operations']
                    elif dept_id == 'shenzhen_dept' and path == url_for('review_analysis.review_analysis'):
                        # 深圳月度损益归财经，通用差评分析沿用运营入口。
                        target = departments['operations']
                    target['items'].append(item)
            except Exception:
                app.logger.exception('Workspace catalog failed: %s', dept_id)
                group['errors'].append(dept_id)
    for destination, menu, endpoint, permission, icon in [
        ('board', '经营分析', 'business_analysis', 'business_analysis', 'fas fa-chart-pie'),
        ('operations', '我开发的产品销售', 'developer_product_sales.page', 'ai_dept', 'fas fa-box-open'),
        ('operations', '智能补货中心', 'daily_replenishment_operation.page', 'daily_replenishment_operation', 'fas fa-warehouse'),
        ('walmart_operations', '智能补货中心-沃尔玛', 'walmart_replenishment.page', 'walmart_replenishment', 'fas fa-warehouse'),
    ]:
        href = url_for(endpoint)
        departments[destination]['items'].append({'menu': menu, 'href': href,
            'permission': permission, 'required_permissions': [permission],
            'allowed': developer_sales_allowed if href == developer_sales_path else allowed(permission),
            'iconClass': icon, 'id': menu + '::' + href})
    groups = list(departments.values())
    for group in groups:
        group['items'] = list({item['id']: item for item in group['items']}.values())
    # These overview-only links have no department template to extract from.
    available_items = []
    for menu, endpoint, permission, icon in [
        ('创新提案管理', 'innovation_proposals.innovation_proposals', 'innovation_proposals', 'fa-regular fa-lightbulb'),
        ('360价值评价', 'value_evaluation.page', 'value_evaluation', 'fa-solid fa-people-arrows'),
        ('年会精彩瞬间', 'annual_moments', '', 'fa-solid fa-images'),
        ('培训视频', 'training_videos', '', 'fa-solid fa-video'),
    ]:
        href = url_for(endpoint)
        required = list(route_permissions.get(href, []))
        if permission and permission not in required:
            required.append(permission)
        available_items.append({'menu': menu, 'href': href, 'id': menu + '::' + href, 'iconClass': icon,
                                'permission': permission, 'required_permissions': required,
                                'allowed': all(allowed(key) for key in required), 'overviewVisible': True})
    if not management:
        # Resolve moves first so a tool originally in AI can be placed elsewhere
        # without exposing the rest of the AI catalog to non-members.
        groups = workspace_layout.apply_placements(groups, workspace_layout.load_placements(), available_items)
        # 先应用管理员的分配，再隐藏空部门。未开通的应用仍计入目录。
        groups = [group for group in groups
                  if group['items'] and (group['key'] != 'ai_dept' or can_access_ai_workspace)]
    user_key = str(debug_state.get('user_name') or user_id).strip()
    payload = {'success': True, 'groups': groups, 'routes': routes, 'user_key': user_key, 'can_access_ai_workspace': can_access_ai_workspace}
    if management:
        payload['available_items'] = available_items
    response = jsonify(payload)
    response.headers['Cache-Control'] = 'no-store'
    return response
