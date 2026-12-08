"""Read-only shipping P90 from shipments received in the last 60 calendar days."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import math
from threading import Lock
from time import monotonic

WINDOW_DAYS = 60
CACHE_SECONDS = 900
MIN_SAMPLES = 5
HANDOFF_DAYS = 1  # A visible minimum handoff margin, not a guarantee of FBA availability.
_cache = None
_cache_lock = Lock()


def reference_today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def _method(value):
    # Keep actual logistics names; different carrier routes can have different P90s.
    return str(value or '').strip()


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def build_reference(rows, *, today):
    start = today - timedelta(days=WINDOW_DAYS - 1)
    shipments = {}
    for shipment, country, method, departed, received in rows:
        shipment = str(shipment or '').strip()
        country = str(country or '').strip()
        country = '澳大利亚' if country == '澳洲' else country
        method = _method(method)
        departed, received = _as_date(departed), _as_date(received)
        if (not shipment or not country or method in ('', '0') or not departed or not received
                or not start <= received <= today or departed > received):
            continue
        key = (shipment, country, method)
        # A shipment can appear on several logistics/SKU rows; count it once.
        shipments[key] = max(shipments.get(key, 0), (received - departed).days)
    groups = defaultdict(list)
    for (_, country, method), days in shipments.items():
        groups[(country, method)].append(days)
    routes = []
    for (country, method), days in sorted(groups.items()):
        days.sort()
        routes.append({'country': country, 'method': method, 'samples': len(days),
                       'p90_days': days[math.ceil(len(days) * .9) - 1]})
    return {'as_of': today.isoformat(), 'start': start.isoformat(), 'end': today.isoformat(),
            'window_days': WINDOW_DAYS, 'date_basis': 'received', 'routes': routes}


def get_reference(*, today=None, query_executor=None):
    """Cache only successful queries; a new Beijing calendar day always refreshes."""
    global _cache
    today = today or reference_today()
    use_cache = query_executor is None
    if query_executor is None:
        from core.database.bjc import sf_db
        query_executor = sf_db
    with _cache_lock:
        if use_cache and _cache and _cache[0] == today and monotonic() - _cache[1] < CACHE_SECONDS:
            return deepcopy(_cache[2])
        start = today - timedelta(days=WINDOW_DAYS - 1)
        until = today + timedelta(days=1)
        rows = query_executor(f"""/* replenishment:shipping_p90_60_days */
WITH Receipts AS (
 SELECT DanHao, MIN(QianShouRiQi) AS Received
 FROM dbo.FBAHuoJian_QianShou WHERE QianShouRiQi IS NOT NULL GROUP BY DanHao
 HAVING MIN(QianShouRiQi) >= '{start.isoformat()}' AND MIN(QianShouRiQi) < '{until.isoformat()}'
)
SELECT DISTINCT s.FBADanHao,s.Guo,s.WuLiu,s.FaHuoRiQi,r.Received
FROM dbo.v_WuLiuHuiZong s JOIN Receipts r ON r.DanHao=s.FBADanHao
WHERE s.LaiYuan='AMZ' AND s.FaHuoRiQi <= r.Received""")
        result = build_reference(rows or [], today=today)
        if use_cache:
            _cache = (today, monotonic(), result)
        return deepcopy(result)


def reference_response():
    from flask import current_app, jsonify
    try:
        response = jsonify(success=True, reference=get_reference())
    except Exception:
        current_app.logger.exception('Failed to load 60-day shipping P90')
        response = jsonify(success=False, message='最近60天物流时效暂时无法读取，请重新打开后重试')
        response.status_code = 503
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def recommend(country, sellable, daily, *, today=None, reference=None):
    today = today or reference_today()
    reference = get_reference(today=today) if reference is None else reference
    sellable, daily = max(0, float(sellable)), max(0, float(daily))
    all_routes = [r for r in reference['routes'] if r['country'] == country]
    routes = [r for r in all_routes if r['samples'] >= MIN_SAMPLES]
    monday_wait = (0 - today.weekday()) % 7
    monday = today + timedelta(days=monday_wait)
    result = {'country': country, 'sellable': sellable, 'daily': daily,
              'coverage_days': round(sellable / daily, 1) if daily else None,
              'monday': monday.isoformat(), 'monday_wait': monday_wait,
              'routes': routes, 'all_routes': all_routes, 'handoff_days': HANDOFF_DAYS,
              'bridge_qty': 0, 'tone': 'neutral', 'kind': 'unavailable'}
    if daily <= 0:
        result['message'] = '近期无销量，暂不推荐发货'
        return result
    coverage = sellable / daily
    sea = next(iter(sorted((r for r in routes if '海运' in r['method']),
                           key=lambda r: (r['p90_days'], -r['samples']))), None)
    fast = sorted([r for r in routes if '海运' not in r['method']], key=lambda r: (r['p90_days'], -r['samples']))
    viable = [r for r in fast if r['p90_days'] + HANDOFF_DAYS <= coverage]
    if not sea:
        result['message'] = '暂无足够海运样本'
        if viable:
            result.update(kind='express_only', method=viable[0], message='可参考快线，海运样本不足')
        elif fast:
            result.update(kind='risk', method=fast[0], tone='danger', message='最快参考线路也可能接不上库存')
        return result
    sea_days = monday_wait + sea['p90_days']
    result.update(sea=sea, sea_arrival=(today + timedelta(days=sea_days)).isoformat(), sea_total_days=sea_days)
    if coverage >= sea_days + HANDOFF_DAYS:
        deadline = today + timedelta(days=math.floor(coverage - sea['p90_days'] - HANDOFF_DAYS))
        latest_monday = deadline - timedelta(days=deadline.weekday())
        result.update(kind='sea', tone='ok', message='优先海运', latest_monday=latest_monday.isoformat())
    elif viable:
        bridge_qty = math.ceil(max(0, daily * (sea_days + HANDOFF_DAYS) - sellable))
        result.update(kind='bridge', tone='warn', method=viable[0], bridge_qty=bridge_qty,
                      message='少量快线衔接，其余海运')
    else:
        result.update(kind='risk', tone='danger', method=fast[0] if fast else None,
                      message='当前库存可能接不上，需人工加急')
    return result
