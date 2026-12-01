"""Public color survey and authenticated response management."""

import io
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytds
from flask import Blueprint, jsonify, render_template, request, send_file
from openpyxl import Workbook

from secret_settings import relocate_storage_path, sql_server_config


VERSION = '2026-11-30-v1'
ROOT = Path(relocate_storage_path(r'D:\tuchuangai\彩妆调研'))
MAX_BODY = 32 * 1024
TABLE = 'dbo.caizhuang_diaoyan_suoyin'


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def config(version=VERSION):
    if not isinstance(version, str) or not 1 <= len(version) <= 50 or any(c not in '0123456789abcdefghijklmnopqrstuvwxyz-' for c in version):
        raise ValueError('Unknown survey version')
    path = ROOT / '配置' / f'{version}.json'
    if not path.exists() and version == VERSION:
        write_atomic(path, Path(__file__).with_name(f'{VERSION}.json').read_bytes())
    if not path.is_file():
        raise ValueError('Unknown survey version')
    return json.loads(path.read_bytes())


def validate(body):
    if not isinstance(body, dict):
        raise ValueError('Invalid response')
    cfg = config(body.get('version'))
    layouts = {one['id']: one for one in cfg['layouts']}
    layout_id = body.get('layout')
    if not isinstance(layout_id, str) or layout_id not in layouts:
        raise ValueError('Select a base palette')
    ethnicity = body.get('ethnicity', '')
    if ethnicity not in ('', 'White', 'Black', 'Latina', 'Asian', 'Prefer not to say'):
        raise ValueError('Invalid ethnicity option')
    foundation = body.get('foundation', {})
    if not isinstance(foundation, dict):
        raise ValueError('Invalid foundation')
    clean_foundation = {}
    for season in ('summer', 'winter'):
        fields = foundation.get(season, {})
        if not isinstance(fields, dict):
            raise ValueError('Invalid foundation')
        clean_foundation[season] = {}
        for key in ('brand', 'shade'):
            value = fields.get(key, '')
            if not isinstance(value, str) or len(value) > 100:
                raise ValueError('Foundation entries must be at most 100 characters')
            clean_foundation[season][key] = value.strip()

    base_colors = {item['id'] for group in cfg['basic'].values() for item in group}
    accent_colors = {group['id']: {item['id'] for item in group['colors']} for group in cfg['accents']}

    def slots(items, size, colors, base=False):
        if not isinstance(items, list) or not 1 <= len(items) <= size:
            raise ValueError('Fill at least one palette slot')
        result, used_slots = [], set()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('Invalid palette slot')
            position, color = item.get('slot'), item.get('color')
            if type(position) is not int or not 1 <= position <= size or position in used_slots:
                raise ValueError('Invalid palette slot')
            if not isinstance(color, str) or color not in colors:
                raise ValueError('Invalid color for this palette')
            used_slots.add(position)
            clean = {'slot': position, 'color': color}
            if base:
                texture, area = item.get('texture'), item.get('area')
                if texture not in cfg['textures'] or area not in cfg['areas']:
                    raise ValueError('Select a texture and a face area for each base color')
                clean.update(texture=texture, area=area, size=layouts[layout_id]['slots'][position - 1]['size'])
            result.append(clean)
        return sorted(result, key=lambda item: item['slot'])

    base = slots(body.get('base'), len(layouts[layout_id]['slots']), base_colors, base=True)
    accents = body.get('accents')
    if not isinstance(accents, list) or not 1 <= len(accents) <= 3:
        raise ValueError('Choose one to three accent families')
    picked = set()
    clean_accents = []
    for accent in accents:
        family = accent.get('family') if isinstance(accent, dict) else None
        if not isinstance(family, str) or family not in accent_colors or family in picked:
            raise ValueError('Invalid accent family')
        picked.add(family)
        skipped = accent.get('skipped', False)
        items = accent.get('slots', [])
        if type(skipped) is not bool or (skipped and items != []):
            raise ValueError('Invalid skipped palette')
        clean_accents.append({'family': family, 'skipped': skipped,
                              'slots': [] if skipped else slots(items, 3, accent_colors[family])})
    if all(item['skipped'] for item in clean_accents):
        raise ValueError('Complete at least one accent palette')
    return {'version': cfg['version'], 'ethnicity': ethnicity, 'foundation': clean_foundation,
            'layout': layout_id, 'base': base, 'accents': clean_accents}


def body_json():
    raw = request.stream.read(MAX_BODY + 1)
    if not request.is_json or len(raw) > MAX_BODY:
        raise ValueError('Invalid JSON payload')
    return json.loads(raw)


def file_for(response_id, stored=None):
    response_id = str(UUID(str(response_id)))
    relative = f'答卷/{response_id}.json'
    if stored is not None and stored != relative:
        raise ValueError('Invalid response path')
    return ROOT / relative, relative


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def save_new(response_id, answer):
    path, relative = file_for(response_id)
    with pytds.connect(**sql_server_config()) as conn:
        cursor = conn.cursor()
        cursor.execute(f'SELECT json_lujing FROM {TABLE} WITH (UPDLOCK,HOLDLOCK) WHERE id=%s', (response_id,))
        if cursor.fetchone() is not None:
            return
        answer.update(id=response_id, submitted_at=utcnow(), updated_at=None)
        cursor.execute(f'INSERT INTO {TABLE} (id,json_lujing) VALUES (%s,%s)', (response_id, relative))
        write_atomic(path, json.dumps(answer, ensure_ascii=False, indent=2).encode('utf-8'))
        conn.commit()


def read_answer(response_id, stored):
    path, _ = file_for(response_id, stored)
    return json.loads(path.read_bytes())


def list_answers():
    with pytds.connect(**sql_server_config()) as conn:
        cursor = conn.cursor()
        cursor.execute(f'SELECT id,json_lujing FROM {TABLE} ORDER BY tijiao_shijian DESC')
        rows = cursor.fetchall()
    answers = []
    for response_id, stored in rows:
        try:
            answers.append(read_answer(response_id, stored))
        except (OSError, ValueError, UnicodeError):
            answers.append({'id': str(response_id), '_load_error': '答卷文件缺失或无法读取，请联系管理员核对持久化存储。'})
    return answers


def update_answer(response_id, body):
    with pytds.connect(**sql_server_config()) as conn:
        cursor = conn.cursor()
        cursor.execute(f'SELECT json_lujing FROM {TABLE} WITH (UPDLOCK,HOLDLOCK) WHERE id=%s', (response_id,))
        row = cursor.fetchone()
        if row is None:
            raise FileNotFoundError
        path, _ = file_for(response_id, row[0])
        previous = path.read_bytes()
        original = json.loads(previous)
        if not isinstance(body, dict) or body.get('version') != original['version']:
            raise ValueError('保留答卷原配置版本')
        answer = validate(body)
        answer.update(id=response_id, submitted_at=original['submitted_at'], updated_at=utcnow())
        cursor.execute(f'UPDATE {TABLE} SET gengxin_shijian=SYSUTCDATETIME() WHERE id=%s', (response_id,))
        write_atomic(path, json.dumps(answer, ensure_ascii=False, indent=2).encode('utf-8'))
        try:
            conn.commit()
        except Exception:
            write_atomic(path, previous)
            raise
    return answer


def export_xlsx(answers):
    book = Workbook()
    overview = book.active
    overview.title = '答卷'
    base = book.create_sheet('基础盘')
    accents = book.create_sheet('跳色盘')
    overview.append(['答卷编号', '提交时间 UTC', '配置版本', '族裔', '夏季品牌', '夏季色号', '冬季品牌', '冬季色号', '盘型'])
    base.append(['答卷编号', '格位', '大小', '色号', '色名', 'HEX', '质地', '部位'])
    accents.append(['答卷编号', '色系', '状态', '格位', '色号', '色名', 'HEX'])
    versions = {}
    for answer in answers:
        if answer['version'] not in versions:
            cfg = config(answer['version'])
            colors = [color for one in cfg['basic'].values() for color in one]
            colors += [color for one in cfg['accents'] for color in one['colors']]
            versions[answer['version']] = {color['id']: color for color in colors}
        palette = versions[answer['version']]
        key = answer['id']
        foundation = answer['foundation']
        overview.append([key, answer['submitted_at'], answer['version'], answer['ethnicity'],
                         foundation['summer']['brand'], foundation['summer']['shade'],
                         foundation['winter']['brand'], foundation['winter']['shade'], answer['layout']])
        for item in answer['base']:
            color = palette[item['color']]
            base.append([key, item['slot'], item['size'], color['id'], color['name'], color['hex'], item['texture'], item['area']])
        for accent in answer['accents']:
            if accent['skipped']:
                accents.append([key, accent['family'], '已跳过'])
            for item in accent['slots']:
                color = palette[item['color']]
                accents.append([key, accent['family'], '已完成', item['slot'], color['id'], color['name'], color['hex']])
    # User input such as a foundation brand is always written as text.
    for sheet in book:
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for row in sheet:
            for cell in row:
                if cell.data_type == 'f':
                    cell.data_type = 's'
    output = io.BytesIO()
    book.save(output)
    output.seek(0)
    return output


def register_survey(app, require_permission):
    blueprint = Blueprint('makeup_survey', __name__, url_prefix='/makeup-survey', template_folder='templates')

    @blueprint.get('/', strict_slashes=False)
    def survey():
        return render_template('makeup_survey.html', config=config(), response_id=str(uuid4()))

    @blueprint.post('/submit')
    def submit():
        try:
            body = body_json()
            if not isinstance(body, dict):
                raise ValueError('Invalid response')
            response_id = str(UUID(str(body.get('id'))))
            save_new(response_id, validate(body))
        except ValueError as error:
            return jsonify(success=False, message=str(error)), 400
        return jsonify(success=True, id=response_id)

    @blueprint.get('/admin')
    @require_permission('admin_functions')
    def admin():
        return render_template('makeup_survey_admin.html', answers=list_answers())

    @blueprint.put('/admin/<uuid:response_id>')
    @require_permission('admin_functions')
    def edit(response_id):
        try:
            return jsonify(success=True, answer=update_answer(str(response_id), body_json()))
        except ValueError as error:
            return jsonify(success=False, message=str(error)), 400
        except FileNotFoundError:
            return jsonify(success=False, message='答卷不存在'), 404

    @blueprint.get('/admin/export')
    @require_permission('admin_functions')
    def export():
        answers = list_answers()
        if any(answer.get('_load_error') for answer in answers):
            return jsonify(success=False, message='存在无法读取的答卷，请先修复管理页标记的异常记录，再导出完整答卷。'), 409
        return send_file(export_xlsx(answers), as_attachment=True, download_name='彩妆调研答卷.xlsx')

    app.register_blueprint(blueprint)
