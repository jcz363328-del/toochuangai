"""Shared, transactional deletion for proposals and their parent specials."""

import pytds

from secret_settings import sql_server_config
from innovation.home_snapshots import invalidate_snapshots


def _connect():
    return pytds.connect(**sql_server_config())


def _validate(target_type, target_id):
    if target_type not in {'proposal', 'special'}:
        raise ValueError('请选择单条提案或整个专项')
    value = str(target_id or '').strip()
    if not value.isascii() or not value.isdigit() or not 0 < int(value) <= 2147483647:
        raise ValueError('编号必须为正整数')
    return int(value)


def _target(cursor, target_type, target_id, *, special_number=False, lock=False):
    hint = ' WITH (UPDLOCK, HOLDLOCK)' if lock else ''
    if target_type == 'special':
        # The AI tool accepts the visible number (e.g. 003), not an assumed ID.
        key = 'TRY_CAST(zhuanxiang_bianhao AS bigint)' if special_number else 'zhuanxiang_id'
        cursor.execute(f"""
            SELECT zhuanxiang_id, zhuanxiang_bianhao, biaoti, nanti_miaoshu, zhuangtai
            FROM dbo.chuangxin_zhuanxiang{hint} WHERE {key} = %s
        """, (target_id,))
        rows = cursor.fetchall()
        if len(rows) > 1:
            raise ValueError('专项编号不唯一，请先核对专项编号')
        if not rows:
            raise LookupError('未找到该专项')
        row = rows[0]
        cursor.execute(f'SELECT 编号 FROM dbo.chuangxin_tibao1{hint} WHERE zhuanxiang_id = %s ORDER BY 编号', (row[0],))
        proposal_ids = [r[0] for r in cursor.fetchall()]
        return dict(target_type=target_type, target_id=row[0], project_id=str(target_id),
                    display_number=row[1], title=row[2] or '', content=row[3] or '',
                    already_deleted=row[4] == 'yishanchu', proposal_ids=proposal_ids,
                    proposal_count=len(proposal_ids))
    cursor.execute(f'SELECT 编号, 标题, 内容 FROM dbo.chuangxin_tibao1{hint} WHERE 编号 = %s', (target_id,))
    row = cursor.fetchone()
    if not row:
        raise LookupError('未找到该提案')
    return dict(target_type=target_type, target_id=row[0], project_id=str(row[0]),
                display_number=str(row[0]), title=row[1] or '', content=row[2] or '',
                proposal_ids=[row[0]], proposal_count=1, already_deleted=False)


def preview_deletion(target_type, target_id, *, special_number=False):
    target_id = _validate(target_type, target_id)
    conn = _connect()
    try:
        return _target(conn.cursor(), target_type, target_id, special_number=special_number)
    finally:
        conn.rollback()
        conn.close()


def _delete_related(cursor):
    """Delete owned records; tolerate optional modules not installed in older DBs."""
    cursor.execute('SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = %s', ('dbo',))
    columns = {(str(t).lower(), str(c).lower()) for t, c in cursor.fetchall()}
    tables = (
        ('chuangxin_dianzan', '编号'),
        ('chuangxin_shoucang', 'bianhao'),
        ('chuangxin_fuzeren', 'BianHao'),
        ('ChuangXinXing', 'TiAnBianHao'),
        ('InnovationInitiatorDepartments', 'proposal_id'),
        ('chuangxin_xiangliang', 'bianhao'),
    )
    vector_fields = [f'xiangsi{i}_{suffix}' for i in range(1, 4) for suffix in ('bianhao', 'fenshu')]
    vector_fields += ['xiangsi_top3_json', 'xiangsi_gengxin_shijian']
    if all(('chuangxin_xiangliang', field) in columns for field in vector_fields):
        references = ' OR '.join(
            f'TRY_CAST(x.xiangsi{i}_bianhao AS int) IN (SELECT id FROM #delete_proposals)' for i in range(1, 4)
        )
        cursor.execute('UPDATE x SET ' + ', '.join(f'{f}=NULL' for f in vector_fields)
                       + f' FROM dbo.chuangxin_xiangliang x WHERE {references}')
    for table, column in tables:
        if (table.lower(), column.lower()) in columns:
            cursor.execute(f'DELETE FROM dbo.[{table}] WHERE TRY_CAST([{column}] AS int) IN (SELECT id FROM #delete_proposals)')
    cursor.execute('DELETE FROM dbo.chuangxin_liuzhuan1 WHERE 项目编号 IN (SELECT id FROM #delete_proposals)')
    cursor.execute('DELETE FROM dbo.chuangxin_tibao1 WHERE 编号 IN (SELECT id FROM #delete_proposals)')


def delete_innovation(target_type, target_id, *, special_number=False, expected_proposal_ids=None):
    target_id = _validate(target_type, target_id)
    conn = _connect()
    try:
        cursor = conn.cursor()
        cursor.execute('SET XACT_ABORT ON')
        target = _target(cursor, target_type, target_id, special_number=special_number, lock=True)
        if expected_proposal_ids is not None and target['proposal_ids'] != expected_proposal_ids:
            raise ValueError('关联提案已发生变化，请重新预览后删除')
        cursor.execute('CREATE TABLE #delete_proposals (id int NOT NULL PRIMARY KEY)')
        if target['proposal_ids']:
            cursor.executemany('INSERT INTO #delete_proposals (id) VALUES (%s)', [(i,) for i in target['proposal_ids']])
        _delete_related(cursor)
        if target_type == 'special':
            cursor.execute('DELETE FROM dbo.chuangxin_zhuanxiang WHERE zhuanxiang_id = %s', (target['target_id'],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    invalidate_snapshots()
    return target
