"""TK 客服批量导入 API。"""
import hashlib
import io
import json

from flask import Blueprint, current_app, jsonify, request, send_file, session
from itsdangerous import BadData, URLSafeTimedSerializer
from openpyxl import Workbook
from werkzeug.exceptions import HTTPException

from .tk_mcf_import import ACTIONS, ImportProblem, make_plan, read_files, shop_options
from .tk_mcf_store import transaction


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='tk-mcf-preview-v1')


def _digest(files, mode, sync_time):
    content = json.dumps([session['feishu_user_id'], mode, sync_time, files],
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def _verify(token, digest):
    try:
        if _signer().loads(token, max_age=1800) == digest:
            return
    except BadData:
        pass
    raise ImportProblem('预览已过期，或文件、店铺、物流有变化，请重新预览')


def _error_report(files):
    book = Workbook(write_only=True)
    sheet = book.create_sheet('导入异常')
    sheet.append(['文件', '店铺', 'Excel行号', '发样订单号', '原跟踪号', '文件跟踪号', '原因'])
    for file in files:
        for row in file['rows']:
            if row['status'] in ACTIONS or row['status'] == 'duplicate':
                continue
            values = [file['name'], file['shop'], row['line'], row['order'],
                      row['old'], row['tracking'], row['reason']]
            sheet.append(["'" + v if isinstance(v, str) and v.startswith('=') else v for v in values])
    stream = io.BytesIO()
    book.save(stream)
    stream.seek(0)
    return send_file(stream, as_attachment=True, download_name='MCF导入异常.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def make_blueprint(require_permission):
    bp = Blueprint('tk_mcf', __name__, url_prefix='/api/tk_customer_service/mcf')
    allowed = require_permission('tk_customer_service')

    @bp.errorhandler(ImportProblem)
    def invalid(exc):
        return jsonify(success=False, message=str(exc)), 400

    @bp.errorhandler(Exception)
    def unexpected(exc):
        if isinstance(exc, HTTPException):
            return exc
        current_app.logger.exception('MCF 物流操作失败')
        return jsonify(success=False, message='物流操作失败，请查看导入记录或稍后重试'), 500

    @bp.get('/shops')
    @allowed
    def shops():
        with transaction() as store:
            return jsonify(success=True, shops=shop_options(store.query))

    @bp.post('/preview')
    @bp.post('/confirm')
    @allowed
    def upload():
        if (request.content_length or 0) > 50 * 1024 * 1024:
            raise ImportProblem('上传总大小不能超过 50 MB')
        confirm = request.path.endswith('/confirm')
        mode = request.form.get('mode', 'skip')
        sync_time = request.form.get('syncTime', '1') == '1'
        files = read_files(request.files.getlist('files'), request.form.getlist('shops'), sync_time)
        with transaction(write=confirm) as store:
            files = make_plan(store.query, files, mode)
            digest = _digest(files, mode, sync_time)
            if confirm:
                _verify(request.form.get('token', ''), digest)
                if not any(f['imported'] for f in files):
                    raise ImportProblem('当前没有可导入的记录')
                store.save(files, str(session['feishu_user_id']), session.get('feishu_user_name') or '用户')
        if confirm:
            digest = _digest(files, mode, sync_time)
        return jsonify(success=True, files=files, token=_signer().dumps(digest))

    @bp.post('/errors')
    @allowed
    def errors():
        data = request.get_json(silent=True) or {}
        files = data.get('files', [])
        _verify(data.get('token', ''), _digest(files, data.get('mode'), data.get('syncTime')))
        return _error_report(files)

    @bp.get('/batches')
    @allowed
    def history():
        before = min(request.args.get('before', 2**63 - 1, type=int), 2**63 - 1)
        with transaction() as store:
            rows = store.history(str(session['feishu_user_id']), before)
        return jsonify(success=True, batches=rows[:50], more=len(rows) > 50)

    @bp.get('/batches/<int:batch>')
    @allowed
    def detail(batch):
        with transaction() as store:
            file = store.detail(batch)
        if request.args.get('errors'):
            return _error_report([file])
        return jsonify(success=True, files=[file])

    @bp.post('/batches/<int:batch>/undo')
    @allowed
    def undo(batch):
        if not request.is_json:
            raise ImportProblem('请在导入记录中确认撤销')
        with transaction(write=True) as store:
            store.undo(batch, str(session['feishu_user_id']))
        return jsonify(success=True)

    return bp
