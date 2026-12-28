"""Shared reward categories and validation for both reward creation paths."""

from collections import Counter
import threading


_STATUS_STORAGE_READY = False
_STATUS_STORAGE_LOCK = threading.Lock()


def ensure_reward_status_storage():
    """Persist visibility separately from stock; existing gifts remain enabled."""
    global _STATUS_STORAGE_READY
    if _STATUS_STORAGE_READY:
        return
    with _STATUS_STORAGE_LOCK:
        if _STATUS_STORAGE_READY:
            return
        from core.database.bjc import dui_db

        dui_db("""
            IF COL_LENGTH(N'dbo.创新_奖品表', N'is_active') IS NULL
            BEGIN
                ALTER TABLE dbo.[创新_奖品表]
                ADD [is_active] BIT NOT NULL
                    CONSTRAINT DF_innovation_reward_is_active DEFAULT (1) WITH VALUES;
            END
        """)
        _STATUS_STORAGE_READY = True


def reward_active(value):
    """Accept explicit flags only, so a malformed status cannot enable a gift."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, str)):
        text = str(value).strip().lower()
        if text in ('1', 'true'):
            return 1
        if text in ('0', 'false'):
            return 0
    raise ValueError('请选择有效的奖品状态')

REWARD_CATEGORIES = ('办公用品', '零食礼包', '生活用品', '数码好物')
# Exclusive placement in the existing column. Never expose this as a regular category.
NEW_YEAR_REWARD = '新年兑换'
UNCATEGORIZED = '未分类'
LEGACY_CATEGORIES = {
    '办公耗材': '办公用品', '学习': '办公用品',
    '速食饮品': '零食礼包', '饮品': '零食礼包',
    '有趣生活': '生活用品', '便捷生活': '生活用品',
    '舒适生活': '生活用品', '健康关怀': '生活用品',
    '睡眠改善': '生活用品', '生活电器': '生活用品',
    '健康管理': '生活用品', '品牌穿戴': '生活用品', '健身': '生活用品',
    '数码小件': '数码好物', '数码装备': '数码好物',
    '智能设备': '数码好物', '数码产品': '数码好物',
}


def load_popular_rewards(rewards, query):
    """Each completed exchange writes one consumption row for one gift.

    Legacy records identify gifts by their exact name in the remark, not an ID.
    Only unambiguous matches in the current catalog are eligible for the list.
    """
    rows = query('''
        SELECT 备注, COUNT(*) AS exchange_count
        FROM 创新_消费
        WHERE 花费积分 > 0
        GROUP BY 备注
    ''')
    counts = {remark: int(count) for remark, count in rows}
    name_counts = Counter(reward['name'] for reward in rewards)
    ranked = []
    for reward in rewards:
        count = counts.get(f"兑换奖品「{reward['name']}」", 0)
        if count > 0 and reward.get('is_active', True) and name_counts[reward['name']] == 1:
            ranked.append({**reward, 'exchange_count': count})
    return sorted(ranked, key=lambda reward: (-reward['exchange_count'], reward['id']))[:3]


def normalize_reward_category(value):
    category = str(value or '').strip()
    if category in REWARD_CATEGORIES:
        return category
    return LEGACY_CATEGORIES.get(category, UNCATEGORIZED)


def reward_integer(value, label, minimum):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f'{label}必须为整数') from None
    if not minimum <= number <= 2147483647:
        raise ValueError(f'{label}必须在 {minimum} 到 2147483647 之间')
    return number


def validate_reward_fields(data):
    name = str(data.get('name') or '').strip()
    description = str(data.get('description') or '').strip()
    category = str(data.get('category') or '').strip()
    if not name or len(name) > 100:
        raise ValueError('请填写奖品名称，最多100个字')
    if len(description) > 500:
        raise ValueError('奖品描述最多500个字')
    storefront = data.get('storefront', 'regular')
    if storefront == 'new-year':
        category = NEW_YEAR_REWARD
    elif storefront != 'regular':
        raise ValueError('请选择有效的展示页面')
    elif category not in REWARD_CATEGORIES:
        raise ValueError('请选择礼品分类：' + '、'.join(REWARD_CATEGORIES))
    return {
        'name': name,
        'description': description,
        'category': category,
        'points_required': reward_integer(data.get('points_required'), '所需积分', 1),
        'stock': reward_integer(data.get('stock', -1), '库存数量', -1),
    }
