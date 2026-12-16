"""All-time innovation points, the public top 20 and percentile emblems."""

# Keep the API tier keys stable when changing the displayed badges. The last
# percentile band also includes participants without points.
EMBLEM_TIERS = (
    (3, 'Challenger', '图创超新星'),
    (7, 'Grandmaster', '图创领航星'),
    (12, 'Master', '图创启明星'),
    (18, 'Diamond', '至尊梦想星'),
    (25, 'Platinum', '钻石永恒星'),
    (33, 'Gold', '铂金典藏星'),
    (42, 'Silver', '黄金幸运星'),
    (52, 'Bronze', '白银启明星'),
    (100, 'Iron', '青铜小萌星'),
)


def _earned_points(query, *, top_twenty):
    limit = 'TOP 20 ' if top_twenty else ''
    leaderboard_sql = f"""
        SELECT {limit}姓名, SUM(累计积分) AS 累计积分
        FROM (
            SELECT LTRIM(RTRIM(发起人)) AS 姓名,
                SUM(COALESCE(最高分, 0)) AS 累计积分
            FROM v_quanyuanchuangxin
            WHERE 最高分 > 0 AND NULLIF(LTRIM(RTRIM(发起人)), '') IS NOT NULL
            GROUP BY LTRIM(RTRIM(发起人))
            UNION ALL
            SELECT LTRIM(RTRIM(发起人)) AS 姓名,
                SUM(COALESCE(zhuanxiang_fafang_jifen, 0)) AS 累计积分
            FROM chuangxin_tibao1
            WHERE xiangfa_zhuangtai = 'yicainei'
              AND ISNULL(zhuanxiang_fafang_biaoshi, 0) = 1
              AND zhuanxiang_fafang_jifen > 0
              AND NULLIF(LTRIM(RTRIM(发起人)), '') IS NOT NULL
            GROUP BY LTRIM(RTRIM(发起人))
        ) AS all_points
        GROUP BY 姓名
        ORDER BY 累计积分 DESC, 姓名 ASC
    """
    try:
        return query(leaderboard_sql) or []
    except Exception:
        return query(f"""
            SELECT {limit}LTRIM(RTRIM(发起人)) AS 姓名,
                SUM(COALESCE(最高分, 0)) AS 累计积分
            FROM v_quanyuanchuangxin
            WHERE 最高分 > 0 AND NULLIF(LTRIM(RTRIM(发起人)), '') IS NOT NULL
            GROUP BY LTRIM(RTRIM(发起人))
            ORDER BY 累计积分 DESC, 姓名 ASC
        """) or []


def _ranked(rows):
    previous_score = None
    rank = 0
    for position, row in enumerate(rows, start=1):
        name, score = str(row[0]), float(row[1] or 0)
        if score != previous_score:
            rank = position
        previous_score = score
        yield rank, name, score


def load_emblem_ranks(query):
    rows = _earned_points(query, top_twenty=False)
    total = len(rows)
    return {
        name: next(key for upper, key, _ in EMBLEM_TIERS
                   if rank == 1 or rank * 100 <= upper * total)
        for rank, name, _ in _ranked(rows)
    }


def load_points_leaderboard(query):
    leaders = []
    for rank, name, score in _ranked(_earned_points(query, top_twenty=True)[:20]):
        tier = 'gold' if rank == 1 else 'silver' if rank == 2 else 'bronze' if rank == 3 else 'diamond' if rank <= 10 else 'rising'
        labels = {'gold': '创新领航者', 'silver': '创新先锋', 'bronze': '创新能手', 'diamond': '创新精英', 'rising': '创新新锐'}
        leaders.append({'rank': rank, 'name': name, 'score': score, 'tier': tier, 'tier_label': labels[tier]})
    return leaders
