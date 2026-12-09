from datetime import datetime

import pytest

from innovation.pending_reminder import (
    InnovationPendingReminder,
    _has_recorded_score,
    build_pending_reminder_message,
    load_overdue_pending_projects,
)


NOW = datetime(2026, 7, 18, 9, 0, 0)


def _rows(_sql):
    if 'innovation_pending_reminder:score_history' in _sql:
        return []
    return [
        ("1001", "AI部", datetime(2026, 7, 15, 8, 0, 0), "提案一", "提案一的内容"),
        ("1002", "AI部", datetime(2026, 7, 14, 9, 0, 0), "提案二", "提案二的内容"),
        ("1003", "技术部", datetime(2026, 7, 13, 9, 0, 0), "提案三", "提案三的内容"),
    ]


class FakeMessageService:
    def __init__(self):
        self.messages = []
        self.recipient_names = {
            "ou_ai_1": "AI用户一",
            "ou_ai_2": "AI用户二",
            "ou_tech_1": "技术用户一",
        }
        self.last_send_result = {}

    def get_department_contacts(self, assignee):
        return {
            "AI部": ["ou_ai_1", "ou_ai_2"],
            "技术部": ["ou_tech_1"],
        }.get(assignee, [])

    def send_message(self, recipient, message):
        self.messages.append((recipient, message))
        return True


def test_query_preserves_pending_cutoff_and_checks_all_scoring_history():
    captured = []

    def query(sql):
        captured.append(sql)
        return _rows(sql)

    projects = load_overdue_pending_projects(now_dt=NOW, query_fn=query)
    assert len(projects) == 3
    assert "SUM(" in captured[0]
    assert "ELSE 1" in captured[0]
    assert "CAST([委员会打分] AS NVARCHAR(50))" in captured[0]
    assert "= N'-1'" in captured[0]
    assert captured[0].count("SUM(") == 2
    assert "2026-07-16 09:00:00" in captured[0]
    assert "MIN(flow.[流转时间]) <" in captured[0]
    assert len(captured) == 2
    assert 'project.[得分]' in captured[1]
    assert 'flow.[分数]' in captured[1]
    assert 'flow.[处理备注]' in captured[1]
    assert 'IN (1001,1002,1003)' in captured[1]
    assert 'liuzhuan_leixing' not in captured[1]


@pytest.mark.parametrize('project_score,department_score,committee_score,handled_at,operation,notes,expected', [
    (0, 0, '-1', None, '待处理', '', False),
    (0, None, None, None, '', '', False),
    (0, 0, ' -1 ', None, '待处理', '尚未评分，需委员会评审', False),
    (0, 0, '-1', None, '待处理', '委员会打分：-1分', False),
    (0, 0, '-1', None, '待处理', '委员会打分：1000分', False),
    (0, 0, '0', None, '待处理', '', True),
    (0, 0, '0.0', None, '待处理', '', True),
    (0, 0, 'E', None, '待处理', '', True),
    (0, 0, 'A+', None, '待处理', '', True),
    (0, 20, '-1', None, '待处理', '', True),
    (0, 'C', '-1', None, '待处理', '', True),
    (0, 'E', '-1', None, '待处理', '', True),
    (20, 0, '-1', None, '待处理', '', True),
    (0, 0, '-1', NOW, '处理', '', True),
    (0, '0', '-1', '2026-07-17 10:00:00', '处理', '', True),
    (0, 0, '-1', None, '重复提案', '', True),
    (0, 0, '-1', None, '不采纳，不执行', '', True),
    (0, 0, '-1', None, '待处理', '[2026-03-03 11:47:39] 委员会打分：0分[2026-03-03 11:47:39] 委员会备注：重复提案;', True),
    (0, 0, '-1', None, '待处理', '部门评分：E；', True),
    (0, 0, '-1', None, '待处理', '委员会打分: A+级;', True),
    (0, 0, '-1', None, '待处理', '提案评分：20分。', True),
])
def test_scoring_evidence_distinguishes_explicit_zero_from_default_zero(
    project_score, department_score, committee_score, handled_at, operation, notes, expected,
):
    assert _has_recorded_score(project_score, department_score, committee_score, handled_at, operation, notes) is expected


def _query_with_scoring_history(history):
    def query(sql):
        if 'innovation_pending_reminder:score_history' in sql:
            return history
        return [
            ('1161', 'AI部', datetime(2026, 1, 29, 16, 3, 26), '历史已评零分', '内容'),
            ('1161', '供应链中心', datetime(2026, 1, 29, 16, 3, 26), '历史已评零分', '内容'),
            ('2774', 'AI部', datetime(2026, 7, 15, 8), '真正未评分', '内容'),
        ]
    return query


def test_historical_zero_score_excludes_proposal_from_every_assignee():
    query = _query_with_scoring_history([
        (1161, 0, 0, '-1', None, '待处理', ''),
        # Archived committee rating from the screenshot's #1161.
        (1161, 0, 0, '0', None, '待处理', '[2026-03-03 11:47:39] 委员会打分：0分；'),
        (2774, 0, 0, '-1', None, '待处理', ''),
    ])
    service = FakeMessageService()
    reminder = InnovationPendingReminder(query_fn=query, service_factory=lambda: service, enabled=False)
    result = reminder.run_once(now_dt=NOW, send_messages=True)
    assert result['overdue_count'] == 1
    assert result['assignee_count'] == 1
    assert len(service.messages) == 2
    assert all('#1161' not in message and '#2774' in message for _, message in service.messages)


@pytest.mark.parametrize('history', [
    [(1161, 0, 20, '-1', None, '待处理', '')],
    [(1161, 50, 0, '-1', None, '待处理', '')],
    [(1161, 0, 0, '-1', None, '待处理', '委员会打分：0分；')],
])
def test_other_scoring_sources_also_remove_the_whole_proposal(history):
    projects = load_overdue_pending_projects(now_dt=NOW, query_fn=_query_with_scoring_history(history))
    assert [row['project_id'] for row in projects] == ['2774']


def test_transfer_timestamp_and_default_zero_do_not_count_as_a_review():
    projects = load_overdue_pending_projects(now_dt=NOW, query_fn=_query_with_scoring_history([
        (1161, 0, 0, '-1', NOW, '待处理', '流转至AI部', '已流转'),
        (1161, 0, 0, '-1', None, '待处理', '', '待承接'),
    ]))
    assert [row['project_id'] for row in projects] == ['1161', '1161', '2774']
    assert _has_recorded_score(0, 0, '-1', NOW, '', '拒绝', '已拒绝') is True


def test_all_proposals_scored_skip_message_service():
    def unexpected_service():
        pytest.fail('Scored proposals must not create a message service')

    reminder = InnovationPendingReminder(
        query_fn=_query_with_scoring_history([
            (1161, 0, 0, '0', None, '待处理', ''),
            (2774, 0, 20, '-1', None, '待处理', ''),
        ]), service_factory=unexpected_service, enabled=False,
    )
    result = reminder.run_once(now_dt=NOW, send_messages=True)
    assert result['overdue_count'] == 0
    assert result['recipient_count'] == 0
    assert result['assignees'] == {}


def test_no_candidates_skip_history_query_and_message_service():
    calls = []

    def query(sql):
        calls.append(sql)
        return []

    def unexpected_service():
        pytest.fail('No pending proposals should not create a message service')

    reminder = InnovationPendingReminder(query_fn=query, service_factory=unexpected_service, enabled=False)
    result = reminder.run_once(now_dt=NOW, send_messages=True)
    assert result['overdue_count'] == 0
    assert len(calls) == 1


def test_history_lookup_failure_does_not_send_unfiltered_reminders():
    service = FakeMessageService()
    candidate_query = _query_with_scoring_history([])

    def query(sql):
        if 'innovation_pending_reminder:score_history' in sql:
            raise RuntimeError('评分读取失败')
        return candidate_query(sql)

    reminder = InnovationPendingReminder(query_fn=query, service_factory=lambda: service, enabled=False)
    with pytest.raises(RuntimeError, match='评分读取失败'):
        reminder.run_once(now_dt=NOW, send_messages=True)
    assert service.messages == []


def test_message_contains_project_content_and_elapsed_time():
    projects = load_overdue_pending_projects(now_dt=NOW, query_fn=_rows)
    message = build_pending_reminder_message("AI部", projects[:2], now_dt=NOW)
    assert "#1001" in message
    assert "提案一的内容" in message
    assert "3天1小时" in message
    assert "请尽快进入创新管理处理" in message


def test_one_grouped_message_is_sent_to_each_assignee_contact():
    service = FakeMessageService()
    reminder = InnovationPendingReminder(
        query_fn=_rows,
        service_factory=lambda: service,
        enabled=False,
    )
    result = reminder.run_once(now_dt=NOW, send_messages=True, include_message_details=True)

    assert result["overdue_count"] == 3
    assert result["assignee_count"] == 2
    assert result["recipient_count"] == 3
    assert result["success_count"] == 3
    assert len(service.messages) == 3

    ai_messages = [message for recipient, message in service.messages if recipient.startswith("ou_ai")]
    assert len(ai_messages) == 2
    assert all("#1001" in message and "#1002" in message for message in ai_messages)
    assert result["assignees"]["AI部"]["message"] == ai_messages[0]
    assert result["assignees"]["AI部"]["recipients"] == [
        {"id": "ou_ai_1", "name": "AI用户一", "success": True},
        {"id": "ou_ai_2", "name": "AI用户二", "success": True},
    ]


def test_daily_claim_allows_only_one_scheduled_message_per_assignee():
    claimed = set()

    def claim(day_key, assignee):
        key = (day_key, assignee)
        if key in claimed:
            return False
        claimed.add(key)
        return True

    first_service = FakeMessageService()
    second_service = FakeMessageService()
    first = InnovationPendingReminder(query_fn=_rows, service_factory=lambda: first_service,
                                      enabled=False, daily_claim_fn=claim)
    second = InnovationPendingReminder(query_fn=_rows, service_factory=lambda: second_service,
                                       enabled=False, daily_claim_fn=claim)

    first.run_once(now_dt=NOW, send_messages=True, enforce_daily_once=True)
    result = second.run_once(now_dt=NOW, send_messages=True, enforce_daily_once=True)

    assert len(first_service.messages) == 3
    assert second_service.messages == []
    assert result["assignees"]["AI部"]["skipped"] == "today_already_sent"
    assert result["assignees"]["技术部"]["skipped"] == "today_already_sent"
