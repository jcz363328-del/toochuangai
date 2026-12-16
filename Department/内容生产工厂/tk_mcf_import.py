"""MCF 原始导出解析和预览。预览和提交使用相同的校验规则。"""
from __future__ import annotations

import hashlib
import io
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import PurePosixPath

from openpyxl import load_workbook

from .tk_tracking import chunks, key, load_tracking, sql_values

MAX_FILES = 20
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 10000
REQUIRED = ('external order id', 'tracking id')
ACTIONS = ('import', 'append', 'replace')


class ImportProblem(ValueError):
    pass


def _identifier(value, length=128):
    if value is None:
        return ''
    if isinstance(value, (int, float)):
        if abs(value) >= 10**15 or int(value) != value:
            raise ImportProblem('数字精度可能丢失，请使用原始文本编号')
        value = str(int(value))
    text = str(value).strip()
    if text in ('-', '--', '/'):
        return ''
    if len(text) > length or text.startswith('=') or any(ord(c) < 32 for c in text):
        raise ImportProblem('编号或卖家名称超长、含公式或特殊字符')
    return text


def _shipped(value):
    if value is None or str(value).strip() in ('', '-', '--', '/'):
        return ''
    try:
        time = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip())
        return time.strftime('%Y-%m-%d %H:%M:%S')
    except ValueError:
        raise ImportProblem('发货时间格式无法识别') from None


def parse_sheet(blob, sync_time):
    # 部分平台文件在 XML 把实际 21 列的工作表标记为 A1，必须重新扫描行。
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        if sum(f.file_size for f in archive.infolist()) > 64 * 1024 * 1024:
            raise ImportProblem('文件解压后过大，请拆分')
    book = load_workbook(io.BytesIO(blob), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        iterator = sheet.iter_rows(values_only=True, max_col=128, max_row=MAX_ROWS + 12)
        for number, values in enumerate(iterator, 1):
            headers = [' '.join(str(v or '').lower().strip(' *\t\n').split()) for v in values]
            if all(col in headers for col in REQUIRED):
                if any(headers.count(col) > 1 for col in REQUIRED):
                    raise ImportProblem('必要表头重复，无法确定列')
                break
            if number >= 10:
                raise ImportProblem('缺少 External Order ID 或 Tracking ID 列')
        else:
            raise ImportProblem('缺少 External Order ID 或 Tracking ID 列')
        rows = []
        for line, values in enumerate(iterator, number + 1):
            if line > number + MAX_ROWS:
                raise ImportProblem('文件行数过多，请拆分')
            if not any(v is not None and v != '' for v in values):
                continue
            data = dict(zip(headers, values))
            row = dict(line=line, order='', tracking='', seller='', goods='', shipped='', reason='')
            try:
                row['order'] = _identifier(data['external order id'], 50)
                row['tracking'] = _identifier(data['tracking id'])
                row['goods'] = _identifier(data.get('goods id'), 100)
                row['seller'] = _identifier(data.get('seller name'), 200)
                if sync_time:
                    row['shipped'] = _shipped(data.get('shipped time'))
                if not row['order'] or not row['tracking']:
                    raise ImportProblem('发样订单号或跟踪号为空')
            except ImportProblem as exc:
                row['reason'] = str(exc)
            rows.append(row)
        if not rows:
            raise ImportProblem('文件没有订单数据')
        if len({key(r['seller']) for r in rows if r['seller']}) > 1:
            raise ImportProblem('包含多个卖家，请按店铺拆分文件')
        return rows
    finally:
        book.close()


def read_files(files, shops, sync_time):
    if not 1 <= len(files) <= MAX_FILES or len(shops) != len(files):
        raise ImportProblem('请选择 1–20 个文件，为每个文件单独指定店铺')
    results = []
    seen = {}
    total = 0
    for file, shop in zip(files, shops):
        name = PurePosixPath((file.filename or '').replace('\\', '/')).name
        if not name.lower().endswith('.xlsx') or len(name) > 255:
            raise ImportProblem('仅支持 .xlsx 格式的文件，文件名不超过 255 字符')
        if not shop.strip():
            raise ImportProblem(f'{name} 未选择店铺')
        blob = file.stream.read(MAX_BYTES + 1)
        if len(blob) > MAX_BYTES:
            raise ImportProblem(f'{name} 超过 10 MB，请拆分')
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen and seen[digest] != shop.strip():
            raise ImportProblem(f'{name} 与另一份文件内容相同，却选择了不同店铺，请核对')
        seen[digest] = shop.strip()
        try:
            rows = parse_sheet(blob, sync_time)
        except ImportProblem as exc:
            raise ImportProblem(f'{name} 无法导入，{exc}') from None
        except Exception:
            raise ImportProblem(f'{name} 读取失败，请使用未加密的原始 Excel 文件') from None
        total += len(rows)
        if total > MAX_ROWS:
            raise ImportProblem('单次合计最多 10000 条，请分批导入')
        results.append(dict(name=name, shop=shop.strip(), digest=digest, rows=rows))
    return results


def shop_options(query):
    return [{'id': str(no), 'name': str(name or '').strip()} for no, name in query("""
        SELECT DISTINCT zd.Dian, p.DianMing
        FROM TK_WangHong_HeZuo hz JOIN ZiDian zd ON hz.SKU=zd.SKU
        LEFT JOIN PinPaiDianPu p ON p.Dian=zd.Dian
        WHERE zd.Dian>0 AND hz.FaYangDingDanHao<>''
          AND CHARINDEX('57',hz.FaYangDingDanHao)=0 AND CHARINDEX('TKWS',UPPER(hz.SKU))=0
        ORDER BY zd.Dian
    """)]


def lookups(query, rows):
    orders = {key(r['order']) for r in rows if not r['reason']}
    candidates = defaultdict(set)
    goods = defaultdict(set)
    for batch in chunks(sorted(orders)):
        for shop, order, owner, sku in query(f"""
            SELECT DISTINCT zd.Dian, hz.FaYangDingDanHao, hz.BianHao, hz.SKU
            FROM TK_WangHong_HeZuo hz JOIN ZiDian zd ON hz.SKU=zd.SKU
            WHERE hz.FaYangDingDanHao IN ({sql_values(batch)})
              AND CHARINDEX('57',hz.FaYangDingDanHao)=0 AND CHARINDEX('TKWS',UPPER(hz.SKU))=0
        """):
            candidates[str(shop), key(order)].add((key(owner), key(sku)))
    for batch in chunks(sorted({key(r['goods']) for r in rows if r['goods'] and not r['reason']})):
        for gid, shop, sku in query(f"""
            SELECT DISTINCT HuoPinID, Dian, SKU FROM KuCun3
            WHERE HuoPinID IN ({sql_values(batch)}) AND Dian IS NOT NULL
        """):
            goods[key(gid)].add((str(shop), key(sku)))
    packages, _ = load_tracking(query, orders)
    return candidates, goods, packages


def make_plan(query, files, mode):
    if mode not in ('skip', 'append', 'replace'):
        raise ImportProblem('请选择有效的冲突处理方式')
    files = [dict(file, rows=[row.copy() for row in file['rows']]) for file in files]
    shops = shop_options(query)
    by_name = defaultdict(set)
    for item in shops:
        if item['name']:
            by_name[key(item['name'])].add(item['id'])
    if any(f['shop'] not in {s['id'] for s in shops} for f in files):
        raise ImportProblem('无效店铺，请重新选择')
    candidates, goods, packages = lookups(query, [r for f in files for r in f['rows']])
    seen = set()
    groups = defaultdict(list)
    invalid_pairs = set()
    for index, file in enumerate(files):
        shop = file['shop']
        for row in file['rows']:
            pair = shop, key(row['order'])
            previous = packages.get(pair, {})
            row.update(status='error', old=' / '.join(v[0] for v in previous.values()), warning='')
            if row['reason']:
                invalid_pairs.add(pair)
                continue
            mapped = candidates.get(pair, set())
            sellers = by_name.get(key(row['seller']))
            known_goods = goods.get(key(row['goods']))
            if sellers and shop not in sellers:
                row['reason'] = '卖家名称与所选店铺不符'
            elif not mapped:
                row.update(status='missing', reason='所选店铺未找到客服订单')
            elif len({owner for owner, _ in mapped}) > 1:
                row['reason'] = '同店同号对应多个达人'
            elif known_goods and not any((shop, sku) in known_goods for _, sku in mapped):
                row['reason'] = 'Goods ID 与所选店铺或订单商品不符'
            elif (pair, key(row['tracking'])) in seen:
                row.update(status='duplicate', reason='本次文件内或文件间重复')
            else:
                if not known_goods and not sellers:
                    row['warning'] = '仅按店铺和订单号匹配，请核对店铺'
                seen.add((pair, key(row['tracking'])))
                groups[pair].append((index, row))
            if row['status'] == 'error' and row['reason']:
                invalid_pairs.add(pair)

    for pair, pending in groups.items():
        previous = packages.get(pair, {})
        incoming = {key(r['tracking']) for _, r in pending}
        replace = mode == 'replace' and previous and incoming != set(previous)
        split = len({index for index, _ in pending}) > 1
        for _, row in pending:
            if replace and pair in invalid_pairs:
                row.update(status='conflict', reason='该订单存在异常行，修正后才能替换')
            elif replace and split:
                row.update(status='conflict', reason='同一订单分布在多个文件，请合并后替换')
            elif replace:
                row.update(status='replace', reason='替换该订单全部原跟踪号')
            elif key(row['tracking']) in previous:
                row.update(status='duplicate', reason='已有相同跟踪号')
            elif previous and mode == 'skip':
                row.update(status='conflict', reason='已有不同跟踪号，暂不导入')
            elif previous:
                row.update(status='append', reason='追加包裹，保留原跟踪号')
            else:
                row.update(status='import', reason='可导入')

    for file in files:
        rows = file['rows']
        file['total'] = len(rows)
        file['imported'] = sum(r['status'] in ACTIONS for r in rows)
        file['skipped'] = sum(r['status'] == 'duplicate' for r in rows)
        file['errors'] = len(rows) - file['imported'] - file['skipped']
    return files
