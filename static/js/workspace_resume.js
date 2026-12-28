// The dashboard resolves every destination against the newly authorized catalog.
// Child pages only report scroll offsets for an entry opened by that dashboard.
(() => {
    'use strict';
    if (window.top !== window) return;
    const owner = document.currentScript.dataset.owner;
    if (!/^[a-f0-9]{32}$/.test(owner)) return;
    const key = 'tc:workspace:v1:' + owner;
    const tabKey = 'tc:workspace:launch';
    const ttl = 24 * 60 * 60 * 1000;
    const xiaoha = '/visual_design_dept/image_tool';
    const offset = n => Number.isFinite(n) && n > 0 ? Math.min(n, 10000000) : 0;
    const featureKey = value => typeof value === 'string' && /^[a-z][a-z0-9_]{0,79}$/.test(value);

    function read() {
        try {
            const entry = JSON.parse(localStorage.getItem(key));
            const age = Date.now() - entry?.at;
            if (Number.isFinite(entry?.at) && age >= 0 && age < ttl) return entry;
            localStorage.removeItem(key);
        } catch (_) { /* Storage may be disabled by the embedded browser. */ }
        return null;
    }
    function write(entry) {
        try { localStorage.setItem(key, JSON.stringify({...entry, at: Date.now()})); } catch (_) {}
    }
    function launch(value) {
        try {
            if (value === null) sessionStorage.removeItem(tabKey);
            else if (value) sessionStorage.setItem(tabKey, JSON.stringify(value));
            else return JSON.parse(sessionStorage.getItem(tabKey));
        } catch (_) {}
    }

    // Wait for deferred tables and images, but never pull the user back after input.
    function track(element, position, save) {
        let pending = offset(position);
        let retry, timer;
        const deadline = performance.now() + 5000;
        function cancel() {
            clearTimeout(retry);
            pending = 0;
        }
        function restore() {
            const node = element();
            if (node && pending) node.scrollTop = pending;
            if (pending && performance.now() < deadline && (!node || node.scrollTop + 1 < pending)) {
                retry = setTimeout(restore, 120);
            } else cancel();
        }
        function flush() {
            clearTimeout(timer);
            timer = null;
            save(pending || offset(element()?.scrollTop));
        }
        for (const event of ['wheel', 'touchstart', 'pointerdown', 'keydown']) {
            window.addEventListener(event, cancel, {capture: true, passive: true, once: true});
        }
        document.addEventListener('scroll', event => {
            if ((event.target === document ? document.scrollingElement : event.target) !== element()) return;
            if (!timer && !pending && !document.hidden) timer = setTimeout(flush, 180);
        }, true);
        document.addEventListener('visibilitychange', () => { if (document.hidden) flush(); });
        window.addEventListener('pagehide', flush);
        if (pending) requestAnimationFrame(restore);
        return {cancel, flush};
    }

    if (location.pathname !== '/' && location.pathname !== '/dashboard') {
        const entry = read();
        const page = entry?.app;
        const opened = launch();
        if (!page || opened?.owner !== owner || opened.id !== page.id) return;
        const isXiaoha = page.path === xiaoha && /^\/lashforge\/?$/.test(location.pathname);
        if (!isXiaoha && page.path !== location.pathname.replace(/\/$/, '')) return;
        // A successful reopen counts as use even without another scroll.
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
            const nested = track(panel, page.paneY, y => {
                const latest = read();
                if (!path.length || latest?.app?.id !== page.id) return;
                write({...latest, app: {...latest.app, pane: path, paneY: y}});
            });
            document.addEventListener('scroll', event => {
                let node = event.target;
                if (!(node instanceof HTMLElement) || node === panel() || node.clientHeight < 120 ||
                    node.scrollHeight <= node.clientHeight || node.closest('dialog, input, textarea, [contenteditable]')) return;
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
        const previous = read();
        const chatLink = document.querySelector('a.dashboard-ai-link');
        const chat = chatLink && {menu: '图创AI', href: chatLink.href};
        if (chat) chatLink.addEventListener('click', event => {
            if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) open(chat);
        });
        const navigation = performance.getEntriesByType('navigation')[0]?.type;
        const explicit = location.hash || [...new URLSearchParams(location.search).keys()]
            .some(name => !['desktop', 'from', 'source'].includes(name));
        const returning = navigation === 'back_forward' || document.referrer.startsWith(location.origin + '/');
        const lastLaunch = launch();
        const recentLaunch = lastLaunch?.owner === owner && Date.now() - lastLaunch.at < 15000;
        const group = !explicit && (groups.has(previous?.group) || previous?.group === 'recent')
            ? previous.group : 'favorites';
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
