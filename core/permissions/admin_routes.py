"""Portal permission administration handlers."""

from flask import session as current_session


def get_user_permissions(
    get_feishu_auth_url,
    jsonify,
    permission_manager,
    session,
):
    """获取当前用户权限API"""
    user_id = session.get('feishu_user_id')

    if not user_id:
        return jsonify({
            'success': False,
            'message': '用户未登录',
            'auth_url': get_feishu_auth_url()
        })

    try:
        accessible_functions = permission_manager.get_user_accessible_functions(user_id)
        user_departments = permission_manager.get_user_departments(user_id)

        return jsonify({
            'success': True,
            'data': {
                'user_id': user_id,
                'user_name': session.get('feishu_user_name'),
                'departments': [dept.get('name', '') for dept in user_departments],
                'accessible_functions': accessible_functions,
                'is_developer': permission_manager.is_developer(user_id)
            }
        })
    except Exception:
        return jsonify({
            'success': False,
            'message': '暂时无法获取用户权限，请稍后重试。'
        })


def permission_management(
    render_template,
    request,
    url_for,
):
    source = str(request.args.get('source') or '').strip().lower()
    if source == 'ai':
        return_url = url_for('ai_modules')
        return_label = '返回AI部功能'
    elif source == 'admin':
        return_url = url_for('admin_dashboard')
        return_label = '返回管理员功能'
    else:
        return_url = url_for('dashboard')
        return_label = '返回工作台'
    return render_template(
        '主站/permission_management.html',
        return_url=return_url,
        return_label=return_label,
    )


def permission_overview(
    jsonify,
    permission_manager,
):
    """权限目录、用户级调整和统计概览。"""
    try:
        return jsonify({
            'success': True,
            'data': permission_manager.get_permission_management_overview(),
        })
    except Exception:
        return jsonify({
            'success': False,
            'message': '暂时无法加载权限概览，请稍后重试。',
        }), 500


def search_user(
    jsonify,
    permission_manager,
    request,
):
    """搜索用户API"""
    try:
        data = request.get_json(silent=True)
        search_value = data.get('search_value') if isinstance(data, dict) else None

        if not isinstance(search_value, str) or not search_value.strip() or len(search_value) > 256:
            return jsonify({
                'success': False,
                'message': '请输入有效的姓名、飞书用户编号或邮箱。'
            }), 400

        # 获取用户信息和权限
        user_info = permission_manager.search_user_by_id_or_email(search_value.strip())

        if not user_info:
            return jsonify({
                'success': False,
                'message': '未找到该用户，请检查姓名、飞书用户编号或邮箱。'
            })

        # 获取用户的所有权限信息
        all_permissions = permission_manager.get_all_permissions_for_user(user_info['user_id'])

        return jsonify({
            'success': True,
            'data': {
                'user_id': user_info['user_id'],
                'name': user_info['name'],
                'email': user_info['email'],
                'departments': user_info['departments'],
                'permissions': all_permissions
            }
        })

    except Exception:
        return jsonify({
            'success': False,
            'message': '暂时无法查询用户权限，请稍后重试。'
        }), 500


def _change_permission(action, *, jsonify, permission_manager, request, session):
    """只接受个人覆盖设置，管理员不能移除自己正在使用的后台权限。"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(success=False, message='请先选择用户和功能。'), 400
    user_id = data.get('user_id')
    function_name = data.get('function_name')
    user_name = data.get('user_name') or ''
    if (not isinstance(user_id, str) or not 1 <= len(user_id.strip()) <= 100
            or not isinstance(function_name, str) or not 1 <= len(function_name.strip()) <= 200
            or not isinstance(user_name, str) or len(user_name) > 200):
        return jsonify(success=False, message='用户或功能信息无效，请重新选择。'), 400

    user_id, function_name = user_id.strip(), function_name.strip()
    operator_ids = {
        str(session.get(key) or '').strip().casefold()
        for key in ('feishu_user_id', 'feishu_open_id')
    }
    if (action in ('revoke', 'reset') and function_name == 'admin_functions'
            and user_id.casefold() in operator_ids):
        return jsonify(success=False, message='不能撤销或重置自己的权限管理权限。'), 400

    try:
        if action == 'reset':
            result = permission_manager.reset_user_permission_override(user_id, function_name)
        else:
            update = (permission_manager.grant_user_permission if action == 'grant'
                      else permission_manager.revoke_user_permission)
            result = update(user_id, function_name, user_name=user_name.strip(),
                            updated_by=str(session.get('feishu_user_name') or '').strip())
        if not result['success']:
            return jsonify(success=False, message=result['message']), 400
        if action == 'reset':
            return jsonify(result)
        return jsonify(success=True, message='成功授予权限' if action == 'grant' else '成功撤销权限',
                       function_display_name=result.get('function_display_name') or '所选功能')
    except Exception:
        return jsonify(success=False, message='未能保存用户权限，请稍后重试。'), 500


def grant_permission(jsonify, permission_manager, request, session):
    return _change_permission('grant', jsonify=jsonify, permission_manager=permission_manager,
                              request=request, session=session)


def revoke_permission(jsonify, permission_manager, request, session):
    return _change_permission('revoke', jsonify=jsonify, permission_manager=permission_manager,
                              request=request, session=session)


def reset_permission(jsonify, permission_manager, request):
    return _change_permission('reset', jsonify=jsonify, permission_manager=permission_manager,
                              request=request, session=current_session)
