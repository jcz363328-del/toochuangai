"""Choose the initial replenishment platform from actual department membership."""

from flask import current_app, session


def default_replenishment_platform(permission_manager):
    user_id = session.get('feishu_user_id')
    if not user_id:
        return 'amazon'
    try:
        # Reuse this request's authorization context, including identity switching.
        context = permission_manager._permission_context(user_id)
        names, using_debug = permission_manager._resolve_effective_departments(
            context.get('valid_departments') or [], 'daily_replenishment_operation')
        rows = permission_manager._resolve_effective_department_rows(
            context.get('user_departments') or [], names, using_debug)
        if any(row.get('name') == '内容生产工厂'
               and row.get('status') not in {'invalid', 'unmapped'} for row in rows):
            return 'tiktok'
        # Session-only hints have no Feishu ID to trace; real child departments do.
        tree_rows = [row for row in rows if not str(row.get('department_id') or '').startswith(('local:', 'session:'))]
        if permission_manager._user_in_department_tree(tree_rows, '内容生产工厂', include_excluded=True):
            return 'tiktok'
    except Exception:
        current_app.logger.warning('Unable to resolve the initial replenishment platform', exc_info=True)
    return 'amazon'
