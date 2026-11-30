"""Shared flow markers for consolidated historical innovation tasks."""

ARCHIVED_FLOW = 'merged_history'
GROUP_PENDING = 'merged_pending'
GROUP_HANDLED = 'merged_handled'


def active_flow_predicate(alias=''):
    column = f'{alias}.liuzhuan_leixing' if alias else 'liuzhuan_leixing'
    return f"({column} IS NULL OR {column} <> '{ARCHIVED_FLOW}')"
