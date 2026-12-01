(function () {
    'use strict';
    const buckets = ['dashboard_favorites', 'dashboard_favorite_items', 'dashboard_hidden_default_favorites'];
    const loads = new Map();
    const flushes = new Map();
    const touched = new Map();
    const itemKey = item => typeof item === 'string' ? item : `${item.menu}::${item.href}`;
    const read = key => {
        try {
            const value = JSON.parse(localStorage.getItem(key) || '[]');
            return Array.isArray(value) ? value : [];
        } catch (_) {
            return [];
        }
    };
    const valid = item => typeof item === 'string' || (item && item.menu && item.href);
    const pendingKey = user => `dashboard_favorites_pending:${user}`;

    async function request(user, change) {
        const response = await fetch('/api/dashboard/favorites/state?' + new URLSearchParams({user_key: user}), {
            cache: 'no-store',
            signal: AbortSignal.timeout(4000),
            ...(change ? {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(change)} : {})
        });
        if (!response.ok) throw new Error('无法同步收藏');
        const data = await response.json();
        if (!data.success) throw new Error('无法同步收藏');
        return data.state;
    }

    function flush(user) {
        if (flushes.has(user)) return flushes.get(user);
        const key = pendingKey(user);
        const work = (async () => {
            let state;
            let queue = read(key);
            while (queue.length) {
                state = await request(user, queue[0]);
                queue = read(key).slice(1);
                localStorage.setItem(key, JSON.stringify(queue));
            }
            return state;
        })().finally(() => flushes.delete(user));
        flushes.set(user, work);
        return work;
    }

    async function restore(user) {
        if (!user || user === 'guest') return;
        let state = await flush(user) || await request(user);
        for (const bucket of buckets) {
            const key = `${bucket}:${user}`;
            if (!Object.hasOwn(state, bucket) && localStorage.getItem(key) !== null) {
                state = await request(user, {bucket, bootstrap: read(key).filter(valid)});
            }
            if (Object.hasOwn(state, bucket)) {
                // A slow GET must not undo edits made while hydration was in flight.
                const merged = new Map(state[bucket].filter(valid).map(item => [itemKey(item), item]));
                const local = new Map(read(key).filter(valid).map(item => [itemKey(item), item]));
                for (const id of touched.get(key) || []) {
                    if (local.has(id)) merged.set(id, local.get(id));
                    else merged.delete(id);
                }
                localStorage.setItem(key, JSON.stringify([...merged.values()]));
            }
        }
    }

    window.dashboardFavorites = {
        hydrate(user) {
            if (!loads.has(user)) loads.set(user, restore(user).catch(() => {}));
            return loads.get(user);
        },
        save(key, values) {
            const separator = key.indexOf(':');
            const bucket = key.slice(0, separator);
            const user = key.slice(separator + 1);
            const oldItems = new Map(read(key).filter(valid).map(item => [itemKey(item), item]));
            const newItems = new Map(values.filter(valid).map(item => [itemKey(item), item]));
            localStorage.setItem(key, JSON.stringify(values));
            if (!user || user === 'guest' || !buckets.includes(bucket)) return;
            const add = [...newItems].filter(([id]) => !oldItems.has(id)).map(([, item]) => item);
            const remove = [...oldItems.keys()].filter(id => !newItems.has(id));
            if (!add.length && !remove.length) return;
            if (!touched.has(key)) touched.set(key, new Set());
            for (const id of [...add.map(itemKey), ...remove]) touched.get(key).add(id);
            const pending = pendingKey(user);
            localStorage.setItem(pending, JSON.stringify([...read(pending), {bucket, add, remove}]));
            flush(user).catch(() => {});
        }
    };
})();
