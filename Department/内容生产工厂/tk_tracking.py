"""客服列表、MCF 预览和飞书提醒共用的店铺级物流查询。"""

from collections import defaultdict
from datetime import datetime


def key(value):
    return str(value or '').strip().upper()


def sql_values(values):
    return ','.join("N'" + str(v).replace("'", "''") + "'" for v in values)


def chunks(values, size=400):
    values = list(values)
    for i in range(0, len(values), size):
        yield values[i:i + size]


def load_tracking(query, orders):
    """以 (店铺, 发样订单号) 为键。旧售后数据没有店铺时只接受唯一可确定的归属。"""
    packages = defaultdict(dict)
    notes = {}
    replaced = set()
    note_sources = {}
    for batch in chunks(sorted({key(v) for v in orders if key(v)})):
        values = sql_values(batch)
        rows = query(f"""
            SET NOCOUNT ON;
            DECLARE @mcf TABLE (DanHao NVARCHAR(50), GenZongHao NVARCHAR(128),
                Dian INT, FaHuoShiJian DATETIME2, Replaces BIT, ID BIGINT);
            IF OBJECT_ID(N'dbo.TK_MCF_Tracking', N'U') IS NOT NULL
                INSERT @mcf
                SELECT FaYangDingDanHao, GenZongHao, Dian, FaHuoShiJian, Replaces, ID
                FROM dbo.TK_MCF_Tracking WHERE IsActive=1 AND FaYangDingDanHao IN ({values});

            SELECT sh.DanHao, sh.SKU, sh.GenZongHao, COALESCE(NULLIF(sh.Dian,0), legacy.Dian) AS Dian,
                   sh.FaHuoShiJian, sh.KeFuBeiZhu, 0 AS MCF, 0 AS Replaces, sh.ID, ISNULL(sh.Dian,0) AS OriginalShop
            FROM TK_DingDan_shouhou sh
            OUTER APPLY (
                SELECT MIN(zd.Dian) AS Dian
                FROM TK_WangHong_HeZuo hz JOIN ZiDian zd ON zd.SKU=hz.SKU
                WHERE ISNULL(sh.Dian,0)=0 AND hz.FaYangDingDanHao=sh.DanHao
                  AND (NULLIF(LTRIM(RTRIM(sh.SKU)), '') IS NULL OR hz.SKU=sh.SKU)
                HAVING COUNT(DISTINCT zd.Dian)=1
            ) legacy
            WHERE sh.DanHao IN ({values})
            UNION ALL
            SELECT DanHao, NULL, GenZongHao, Dian, FaHuoShiJian, NULL, 1, Replaces, ID, Dian
            FROM @mcf
            ORDER BY MCF, ID
        """) or []
        for row in rows:
            if isinstance(row, dict):
                d = {k.lower(): v for k, v in row.items()}
                row = [d.get(k) for k in ('danhao', 'sku', 'genzonghao', 'dian', 'fahuoshijian',
                                           'kefubeizhu', 'mcf', 'replaces', 'id', 'originalshop')]
            order, sku, track, shop, ship, note, mcf, replace = (list(row) + [None] * 8)[:8]
            if not key(shop):
                continue
            pair = key(shop), key(order)
            if not mcf and note is not None:
                note_key = pair + (key(sku),)
                current = len(row) < 10 or bool(row[9])
                if current or not note_sources.get(note_key):
                    notes[note_key] = str(note)
                    note_sources[note_key] = current
            if not key(track):
                continue
            if mcf and replace:
                replaced.add(pair)
            if isinstance(ship, datetime):
                ship = ship.strftime('%Y-%m-%d %H:%M:%S')
            packages[pair].setdefault((bool(mcf), key(track)), (str(track).strip(), str(ship or '')))
    result = {}
    for pair, entries in packages.items():
        active = {}
        for (mcf, tracking), value in entries.items():
            if mcf or pair not in replaced:
                active[tracking] = value
        result[pair] = active
    return result, notes


def fill_tracking(items, query):
    packages, notes = load_tracking(query, (i.get('FaYangDingDanHao') for i in items))
    for item in items:
        pair = key(item.get('dian')), key(item.get('FaYangDingDanHao'))
        tracks = packages.get(pair, {})
        if tracks:
            item['GenZongHao'] = ' / '.join(t for t, _ in tracks.values())
            item['fahuoshijian'] = max((date for _, date in tracks.values() if date), default='')
        note = notes.get(pair + (key(item.get('SKU')),))
        if note and not item.get('kefubeizhu'):
            item['kefubeizhu'] = note
    return items
