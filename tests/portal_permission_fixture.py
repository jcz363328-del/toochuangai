"""Unit tests for initial department grants must not depend on live administrator edits."""

from core.permissions.department_permissions import FeishuPermissionManager, PERMISSION_CONFIG
from core.permissions.permission_seed_data import build_permission_seed_rows


class SeededPermissionManager(FeishuPermissionManager):
    def __init__(self):
        super().__init__()
        self.rows = {row['gongneng']: dict(row, function_name=row['gongneng'], name=row['mingcheng'])
                     for row in build_permission_seed_rows(PERMISSION_CONFIG)}

    def _fetch_permission_records_from_db(self):
        return {key: row.copy() for key, row in self.rows.items()}

    def get_user_permission_overrides(self, user_id, force_refresh=False):
        return {}

    def _permission_user_identities(self, user_id):
        return {user_id}

    def remove_department(self, department):
        for row in self.rows.values():
            names = self._split_permission_values(row['bumen'])
            row['bumen'] = '；'.join(name for name in names if name != department)
        self.clear_cache()
