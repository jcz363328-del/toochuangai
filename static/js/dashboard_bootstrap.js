(function () {
    'use strict';
    const config = JSON.parse(document.getElementById('dashboardClientConfig').textContent);
    performance.mark('dashboard-shell-ready');
    if (!config.deferred) {
        window.dashboardBootstrapReady = Promise.resolve(config);
        return;
    }
    // The document can be interactive while deferred workspace scripts are still loading.
    const domReady = new Promise(ready => document.addEventListener('DOMContentLoaded', ready, {once: true}));
    window.dashboardBootstrapReady = new Promise(resolve => {
        const retry = document.getElementById('dashboardRetry');
        const status = document.getElementById('dashboardLoadingStatus');
        let loading = false;
        async function load() {
            if (loading) return;
            loading = true;
            retry.hidden = true;
            status.closest('.dashboard-loading').setAttribute('aria-busy', 'true');
            status.textContent = '正在加载工作台…';
            try {
                const response = await fetch(config.bootstrapUrl, {
                    credentials: 'same-origin', cache: 'no-store',
                    signal: AbortSignal.timeout(20000),
                });
                if (response.status === 401) {
                    window.dispatchEvent(new Event('dashboard:bootstrap-error'));
                    const data = await response.json();
                    status.textContent = '登录已过期，请重新登录。';
                    status.closest('.dashboard-loading').setAttribute('aria-busy', 'false');
                    if (typeof data.auth_url !== 'string') return;
                    const target = new URL(data.auth_url, location.href);
                    if (target.origin === location.origin) {
                        const link = document.createElement('a');
                        link.href = target.href;
                        link.textContent = '飞书登录';
                        status.append(' ', link);
                    }
                    return;
                }
                if (!response.ok) throw new Error('首页加载失败');
                const data = await response.json();
                if (!data.success || typeof data.html !== 'string') throw new Error('首页数据不完整');
                await domReady;
                // Parse inert markup. Scripts from the response are never executed.
                const parsed = new DOMParser().parseFromString(data.html, 'text/html');
                parsed.querySelectorAll('script:not([type="application/json"])').forEach(script => script.remove());
                const state = JSON.parse(parsed.getElementById('dashboardClientConfig').textContent);
                const catalog = parsed.getElementById('workspaceCatalog');
                if (state.deferred || !catalog || !parsed.querySelector('.page') || !parsed.querySelector('.right-tools')) {
                    throw new Error('首页数据不完整');
                }
                document.querySelector('.right-tools').replaceWith(document.importNode(parsed.querySelector('.right-tools'), true));
                document.querySelector('.page').replaceWith(document.importNode(parsed.querySelector('.page'), true));
                document.getElementById('identitySwitchModal')?.remove();
                const modal = parsed.getElementById('identitySwitchModal');
                if (modal) document.body.append(document.importNode(modal, true));
                document.getElementById('workspaceCatalog').textContent = catalog.textContent;
                resolve(state);
            } catch (_) {
                window.dispatchEvent(new Event('dashboard:bootstrap-error'));
                status.textContent = '加载暂未完成，请重试。';
                status.closest('.dashboard-loading').setAttribute('aria-busy', 'false');
                retry.hidden = false;
            } finally {
                loading = false;
            }
        }
        retry.addEventListener('click', load);
        load();
    });
})();
