// The dashboard resolves every destination against the newly authorized catalog.
// Child pages only report scroll offsets for an entry opened by that dashboard.
(() => {
    'use strict';
    if (window.top !== window) return;
    const owner = document.currentScript.dataset.owner;
    if (!/^[a-f0-9]{32}$/.test(owner)) return;
    const navigation = performance.getEntriesByType('navigation')[0]?.type;
    const historyId = history.state?.tcWorkspaceTab;
    const dashboard = location.pathname === '/' || location.pathname === '/dashboard';
    const launchKey = 'tc:workspace:launch';
    const tabKey = 'tc:workspace:tab';
    const prefix = 'tc:workspace:v2:' + owner + ':';
    const recentKey = 'tc:workspace:recent:' + owner;
    const leasePrefix = 'tc:workspace:lease:' + owner + ':';
    const workspaceParam = 'tc_workspace';
    const ttl = 24 * 60 * 60 * 1000;
    const leaseTtl = 2 * 60 * 1000;
    const xiaoha = '/visual_design_dept/image_tool';
    const offset = n => Number.isFinite(n) && n > 0 ? Math.min(n, 10000000) : 0;
    const featureKey = value => typeof value === 'string' && /^[a-z][a-z0-9_]{0,79}$/.test(value);

    // A Feishu sidebar tab keeps its own session across page navigations. Only
    // its opaque ID is mirrored in history, never put in links or shared URLs.
    function tabId() {
        const valid = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id);
        let id;
        try {
            const queryId = new URLSearchParams(location.search).get(workspaceParam);
            id = valid(queryId) ? queryId : sessionStorage.getItem(tabKey);
            // window.open can start with a copy of the opener's sessionStorage.
            if (!valid(queryId) && navigation === 'navigate' && window.opener && history.length === 1 && !historyId) {
                id = null;
                sessionStorage.removeItem(tabKey);
                launch(null);
            }
            if (!valid(id)) {
                if (!dashboard && !valid(historyId)) return null;
                id = valid(historyId) ? historyId : null;
                // Feishu can destroy a WebView and later reopen the fixed app
                // URL. Reclaim its last record only after the old tab released
                // its lease; an actually new parallel tab therefore stays new.
                const recent = localStorage.getItem(recentKey);
                const saved = valid(recent) && JSON.parse(localStorage.getItem(prefix + recent));
                const leased = valid(recent) && Number(localStorage.getItem(leasePrefix + recent));
                if (!id && valid(recent) && fresh(saved) && !(Date.now() - leased < leaseTtl)) id = recent;
                if (!id) id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                    n => n.toString(16).padStart(2, '0')).join('');
            }
            sessionStorage.setItem(tabKey, id);
        } catch (_) { return null; }
        try {
            const state = history.state;
            const url = new URL(location.href);
            url.searchParams.set(workspaceParam, id);
            if ((historyId !== id || url.href !== location.href) &&
                (state === null || Object.getPrototypeOf(state) === Object.prototype)) {
                history.replaceState({...state, tcWorkspaceTab: id}, '', url.href);
            }
        } catch (_) { /* Preserve navigation when the WebView restricts history. */ }
        return id;
    }
    const tab = tabId();
    if (!tab) return;
    const key = prefix + tab;

    function lease(active = true) {
        try {
            if (active) localStorage.setItem(leasePrefix + tab, String(Date.now()));
            else localStorage.removeItem(leasePrefix + tab);
        } catch (_) {}
    }
    lease();
    const leaseTimer = setInterval(() => lease(), 30000);
    window.addEventListener('pagehide', () => { clearInterval(leaseTimer); lease(false); });
    document.addEventListener('click', event => {
        const anchor = event.target.closest?.('a[href]');
        if (!anchor || event.defaultPrevented) return;
        try {
            const url = new URL(anchor.href, location.href);
            if (url.origin === location.origin && (url.pathname === '/' || url.pathname === '/dashboard')) {
                url.searchParams.set(workspaceParam, tab);
                anchor.href = url.href;
            }
        } catch (_) {}
    }, true);

    function fresh(entry) {
        const age = Date.now() - entry?.at;
        return Number.isFinite(entry?.at) && age >= 0 && age < ttl;
    }
    function prune() {
        try {
            // The previous account-wide record cannot be assigned to a tab.
            localStorage.removeItem('tc:workspace:v1:' + owner);
            for (let i = localStorage.length - 1; i >= 0; i--) {
                const name = localStorage.key(i);
                if (!name?.startsWith(prefix)) continue;
                let saved;
                try { saved = JSON.parse(localStorage.getItem(name)); } catch (_) {}
                if (!fresh(saved)) localStorage.removeItem(name);
            }
        } catch (_) { /* A full or disabled store must not block the dashboard. */ }
    }
    function read() {
        try {
            const entry = JSON.parse(localStorage.getItem(key));
            if (fresh(entry)) return entry;
            localStorage.removeItem(key);
        } catch (_) { /* Storage may be disabled by the embedded browser. */ }
        return null;
    }
    function write(entry) {
        try {
            localStorage.setItem(key, JSON.stringify({...entry, at: Date.now()}));
            localStorage.setItem(recentKey, tab);
        } catch (_) {}
    }
    function launch(value) {
        try {
            if (value === null) sessionStorage.removeItem(launchKey);
            else if (value) sessionStorage.setItem(launchKey, JSON.stringify({...value, tab}));
            else {
                const saved = JSON.parse(sessionStorage.getItem(launchKey));
                if (saved?.tab === tab) return saved;
            }
        } catch (_) {}
    }

    // Wait for deferred tables and images, but never pull the user back after input.
    function track(element, position, save, horizontal = 0) {
        let pending = offset(position);
        let left = offset(horizontal);
        let retry, timer;
        const deadline = performance.now() + 5000;
        function cancel() {
            clearTimeout(retry);
            pending = 0;
            left = 0;
        }
        function restore() {
            const node = element();
            if (node && pending) node.scrollTop = pending;
            if (node && left) node.scrollLeft = left;
            if ((pending || left) && performance.now() < deadline &&
                (!node || node.scrollTop + 1 < pending || node.scrollLeft + 1 < left)) {
                retry = setTimeout(restore, 120);
            } else cancel();
        }
        function flush() {
            clearTimeout(timer);
            timer = null;
            const node = element();
            save(pending || offset(node?.scrollTop), left || offset(node?.scrollLeft));
        }
        for (const event of ['wheel', 'touchstart', 'pointerdown', 'keydown']) {
            window.addEventListener(event, cancel, {capture: true, passive: true, once: true});
        }
        document.addEventListener('scroll', event => {
            if ((event.target === document ? document.scrollingElement : event.target) !== element()) return;
            if (!timer && !pending && !left && !document.hidden) timer = setTimeout(flush, 180);
        }, true);
        document.addEventListener('visibilitychange', () => { if (document.hidden) flush(); });
        window.addEventListener('pagehide', flush);
        if (pending || left) requestAnimationFrame(restore);
        return {cancel, flush};
    }

    if (!dashboard) {
        const entry = read();
        const page = entry?.app;
        const opened = launch();
        // A reloaded tool can retain its history entry after losing sessionStorage.
        if (!page || (opened ? opened.owner !== owner || opened.id !== page.id : historyId !== tab)) return;
        const isXiaoha = page.path === xiaoha && /^\/lashforge\/?$/.test(location.pathname);
        if (!isXiaoha && page.path !== location.pathname.replace(/\/$/, '')) return;
        // A successful reopen counts as use even without another scroll.
        launch({owner, id: page.id, arrived: true});
        write(entry);
        const element = () => isXiaoha ? document.querySelector('[data-testid="stMain"]') : document.scrollingElement;
        function save(y) {
            const latest = read();
            if (latest?.app?.id !== page.id) return;
            latest.app.y = y;
            if (isXiaoha) {
                const feature = new URLSearchParams(location.search).get('feature');
                if (featureKey(feature)) latest.app.feature = feature;
            }
            write(latest);
        }
        const position = track(element, page.y, save);
        if (isXiaoha) {
            // Streamlit switches features in place, sometimes without remounting
            // its components. Record the change even if the WebView is killed.
            let lastFeature;
            function syncFeature() {
                const feature = new URLSearchParams(location.search).get('feature');
                if (!featureKey(feature) || feature === lastFeature) return;
                lastFeature = feature;
                position.flush();
            }
            syncFeature();
            if (window.navigation) window.navigation.addEventListener('currententrychange', syncFeature);
            else setInterval(() => { if (!document.hidden) syncFeature(); }, 750);
        } else {
            // Some tools scroll within a table or a main panel. Keep only child
            // indices, never page contents, arbitrary selectors or form values.
            let path = Array.isArray(page.pane) ? page.pane.slice(0, 24) : [];
            const panel = () => path.length && path.reduce((node, i) =>
                Number.isInteger(i) && i >= 0 ? node?.children[i] : null, document.body);
            const nested = track(panel, page.paneY, (y, x) => {
                const latest = read();
                if (!path.length || latest?.app?.id !== page.id) return;
                write({...latest, app: {...latest.app, pane: path, paneY: y, paneX: x}});
            }, page.paneX);
            document.addEventListener('scroll', event => {
                let node = event.target;
                if (!(node instanceof HTMLElement) || node === panel() || node.clientHeight < 120 ||
                    (node.scrollHeight <= node.clientHeight && node.scrollWidth <= node.clientWidth) ||
                    node.closest('dialog, input, textarea, [contenteditable]')) return;
                const next = [];
                while (node && node !== document.body && next.length < 24) {
                    const parent = node.parentElement;
                    if (!parent) return;
                    next.unshift(Array.prototype.indexOf.call(parent.children, node));
                    node = parent;
                }
                if (node !== document.body) return;
                nested.cancel();
                path = next;
                nested.flush();
            }, true);
        }
        return;
    }

    window.workspaceResume = function ({groups, available, dialogFor, itemKey, sidebar, selection}) {
        prune();
        const previous = read();
        const chatLink = document.querySelector('a.dashboard-ai-link');
        const chat = chatLink && {menu: '图创AI', href: chatLink.href};
        if (chat) chatLink.addEventListener('click', event => {
            if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) open(chat);
        });
        const explicit = location.hash || [...new URLSearchParams(location.search).keys()]
            .some(name => !['desktop', 'from', 'source', workspaceParam].includes(name));
        const returning = navigation === 'back_forward' || document.referrer.startsWith(location.origin + '/');
        const lastLaunch = launch();
        const recentLaunch = lastLaunch?.owner === owner && !lastLaunch.arrived && Date.now() - lastLaunch.at < 15000;
        const savedGroup = previous?.group;
        const group = explicit ? 'favorites'
            : groups.has(savedGroup) || savedGroup === 'recent' ? savedGroup
            : [...groups.values()].find(entry => entry.legacy_keys?.includes(savedGroup))?.key || 'favorites';
        let leaving = false;
        let scroll;
        const snapshot = y => ({
            group: selection() === 'add' ? 'favorites' : selection(),
            y: offset(y), nav: offset(sidebar.scrollTop),
        });
        const remember = y => { if (!leaving) write(snapshot(y)); };

        function destination(item) {
            if (!item || item.allowed === false || dialogFor(item)) return;
            const url = new URL(item.href, location.href);
            // Never replay arbitrary links, actions, OAuth parameters or downloads.
            if (url.origin !== location.origin || url.username || url.password || url.search ||
                /^\/(?:$|dashboard$|api\/|static\/|feishu\/|login|logout|download|uploads\/)/i.test(url.pathname)) return;
            url.searchParams.set(workspaceParam, tab);
            return url;
        }
        function open(item) {
            const url = destination(item);
            leaving = true;
            const state = snapshot(window.scrollY);
            if (url) {
                state.app = {id: itemKey(item), path: url.pathname.replace(/\/$/, '')};
                launch({owner, id: state.app.id, at: Date.now()});
            }
            write(state);
        }
        function mount() {
            const id = previous?.app?.id;
            const item = chat && itemKey(chat) === id ? chat : available.get(id);
            const url = destination(item);
            const restore = !explicit && previous?.group === group;
            if (restore) sidebar.scrollTop = offset(previous.nav);
            scroll = track(() => document.scrollingElement, restore ? previous.y : 0, remember);
            sidebar.addEventListener('scroll', () => remember(window.scrollY), {passive: true});
            window.addEventListener('pageshow', event => {
                if (event.persisted) {
                    leaving = false;
                    launch(null);
                    remember(window.scrollY);
                }
            });
            if (url && !explicit && !returning && !recentLaunch) {
                if (url.pathname === xiaoha && featureKey(previous.app.feature)) {
                    url.searchParams.set('feature', previous.app.feature);
                }
                leaving = true;
                // Navigating before load may replace the dashboard's history
                // entry, which would make Back exit the app instead of returning.
                const redirect = () => setTimeout(() => {
                    if (!leaving || read()?.app?.id !== id) return;
                    launch({owner, id, at: Date.now()});
                    location.assign(url.href);
                }, 0);
                if (document.readyState === 'complete') redirect();
                else window.addEventListener('load', redirect, {once: true});
                return;
            }
            launch(null);
            remember(restore ? previous.y : 0);
        }
        return {group, open, mount, select() { leaving = false; scroll?.cancel(); remember(0); }};
    };
})();
