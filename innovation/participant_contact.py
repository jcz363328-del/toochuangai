"""Read-only Feishu profile cards shared by the innovation pages."""
from datetime import datetime, timedelta, timezone
import re
import sqlite3

import requests
from flask import current_app, jsonify, request, session

from department_permissions import permission_manager
from innovation.config import department_display_names
from innovation.participant_avatars import _avatar, _directory
from innovation.contact_cache import cache_store

_BEIJING = timezone(timedelta(hours=8))


class UnverifiedContact(Exception):
    pass


class ContactUnavailable(Exception):
    pass


def _response(status=200, **fields):
    if 'department' in fields:
        fields['department'] = department_display_names(fields['department'], ' / ')
    result = jsonify(success=status == 200, **fields)
    result.headers['Cache-Control'] = 'private, no-store'
    return result, status


def _target():
    viewer = str(session.get('feishu_user_id') or '').strip()
    if not viewer:
        return None, _response(401, message='请先登录飞书。')
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return None, _response(403, message='请从创新项目内查看。')
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None, _response(400, message='请求格式有误。')
    if body.get('me') is True:
        if not re.fullmatch(r'ou_[a-zA-Z0-9_-]+', viewer):
            return None, _response(409, message='当前为本地账号，登录飞书后可查看个人名片。')
        return (viewer, None), None
    name = body.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        return None, _response(400, message='姓名有误。')
    name = name.strip()
    try:
        store = cache_store()
        try:
            found, uid = store.resolve(name) if store else (False, None)
        except (OSError, sqlite3.Error):
            found, uid = False, None
        if not found:
            uid = _directory([name]).get(name)
    except Exception:
        return None, _response(503, message='暂时无法查询通讯录，请稍后重试。')
    if not uid or not uid.startswith('ou_'):
        return None, _response(409, message='通讯录中未找到唯一匹配的飞书账号。')
    return (uid, name), None


def _public_profile(uid):
    token = permission_manager.get_access_token()
    if not token:
        return {}
    response = permission_manager._feishu_request(
        'GET', f'https://open.feishu.cn/open-apis/contact/v3/users/{uid}',
        params={'user_id_type': 'open_id', 'department_id_type': 'open_department_id'},
        headers={'Authorization': 'Bearer ' + token})
    result = response.json()
    if result.get('code') != 0:
        return {}
    return result['data']['user']


def _fetch_card(uid):
    user = _public_profile(uid)
    if not user:
        raise ContactUnavailable()
    actual = str(user.get('name') or '').strip()
    if (not actual or user.get('open_id') != uid
            or (user.get('status') or {}).get('is_resigned')):
        raise UnverifiedContact()

    departments = []
    for dept_id in user.get('department_ids') or []:
        dept = permission_manager.get_department_info(dept_id) or {}
        if dept.get('name') and dept['name'] not in departments:
            departments.append(dept['name'])
    leader_id = user.get('leader_user_id') or ''
    leader = {}
    if leader_id.startswith('ou_') and leader_id != uid:
        leader = permission_manager.get_user_info_by_user_id(leader_id) or {}
    avatars = user.get('avatar') or {}
    return dict(
        name=actual, nickname=user.get('nickname') or '', open_id=uid,
        avatar=_avatar(avatars.get('avatar_240')) or _avatar(avatars),
        department=' / '.join(departments), city=user.get('city') or '',
        leader=(leader.get('name') or '').split('（', 1)[0].strip(),
        leader_avatar=_avatar(leader.get('avatar')),
        chat_url=f'https://applink.feishu.cn/client/chat/open?openId={uid}',
    )


def participant_contact():
    target, error = _target()
    if error:
        return error
    uid, name = target
    store = cache_store()
    try:
        cached = store.card(uid) if store else None
    except (OSError, sqlite3.Error, ValueError):
        cached = None
    if cached and (not name or name == cached['name'].split('（', 1)[0].strip()):
        return _response(**cached)
    try:
        fields = _fetch_card(uid)
        if name and name != fields['name'].split('（', 1)[0].strip():
            raise UnverifiedContact()
    except UnverifiedContact:
        return _response(409, message='无法核实飞书身份，暂时无法查看名片。')
    except (ContactUnavailable, requests.RequestException, KeyError, ValueError, TypeError):
        return _response(503, message='暂时无法读取飞书名片，请稍后重试。')
    if store:
        try:
            store.save(uid, fields)
        except (OSError, sqlite3.Error):
            current_app.logger.warning('Innovation card could not be cached')
    return _response(**fields)


def participant_schedule():
    """Show only today's busy periods with the viewer's own calendar access."""
    target, error = _target()
    if error:
        return error
    uid, name = target
    body = request.get_json()
    if uid != body.get('open_id'):
        return _response(409, message='成员信息已变更，请重新打开名片。')
    resolver = current_app.extensions.get('innovation_user_token')
    token = resolver() if resolver and session['feishu_user_id'].startswith('ou_') else ''
    if not token:
        return _response(403, message='请用飞书账号登录后查看日程忙闲。')
    start = datetime.now(_BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    try:
        result = requests.post(
            'https://open.feishu.cn/open-apis/calendar/v4/freebusy/list',
            params={'user_id_type': 'open_id'}, headers={'Authorization': 'Bearer ' + token},
            json={'user_id': uid, 'time_min': start.isoformat(), 'time_max': end.isoformat()},
            timeout=(3, 7), allow_redirects=False).json()
        if result.get('code') != 0:
            return _response(403, message='飞书未授权查看该成员的日程忙闲。')
        busy = []
        for event in result['data'].get('freebusy_list') or []:
            left = datetime.fromisoformat(event['start_time']).astimezone(_BEIJING)
            right = datetime.fromisoformat(event['end_time']).astimezone(_BEIJING)
            left_str = max(start, left).strftime('%H:%M')
            right_str = '24:00' if right >= end else right.strftime('%H:%M')
            busy.append(f'{left_str}–{right_str}')
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return _response(503, message='暂时无法读取日历，请稍后重试。')
    return _response(busy=busy)
