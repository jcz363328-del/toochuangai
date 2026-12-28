(async function () {
    'use strict';
    if (window.dashboardControllerReady) await window.dashboardControllerReady;
    const sidebar = document.querySelector('.side-nav');
    const content = document.querySelector('.dashboard-content');
    if (!sidebar || !content) return;
    const workspace = document.createElement('section');
    workspace.className = 'workspace';
    workspace.setAttribute('aria-live', 'polite');
    workspace.textContent = '正在加载功能目录…';
    content.append(workspace);
    const sources = Array.from(document.querySelectorAll('.nav-item[data-menu][data-href]')).filter(item => item.dataset.allowed !== 'false' && item.dataset.href);
    const innovationSource = sources.find(item => item.dataset.menu === '创新提案管理');
    const departments = new Set(['tk_project_group', 'tech_dept', 'visual_design_dept', 'photography_dept', 'ai_dept', 'warehouse_group', 'procurement_dept', 'general_office', 'rd_dept', 'finance_dept', 'hr_admin_dept', 'newcomer_group', 'shenzhen_dept']);
    const operations = new Set(['operation_dept_1', 'operation_dept_2', 'operation_dept_3', 'operation_dept_6', 'operation_dept_7']);
    operations.add('newcomer_group');
    const groups = new Map([['overview', {name: '总览', sources: []}], ['favorites', {name: '我的收藏', sources: []}], ['business', {name: '业务管理', sources: []}], ['operations', {name: '运营部功能', sources: []}]]);
    const departmentNames = {'内容生产工厂': 'tk_project_group', '仓储部组功能': 'warehouse_group', '采购部功能': 'procurement_dept', '总经办功能': 'general_office', '研发部功能': 'rd_dept', '财务部功能': 'finance_dept', '人力资源与行政部功能': 'hr_admin_dept', '新人组功能': 'newcomer_group', '深圳功能模块': 'shenzhen_dept'};
    sources.forEach(item => {
        const key = departmentNames[item.dataset.menu] || item.dataset.department;
        if (operations.has(key)) groups.get('operations').sources.push(item);
        else if (departments.has(key)) groups.set(key, {name: item.dataset.menu.replace(/功能模块$|功能$/, ''), sources: [item]});
        else groups.get('business').sources.push(item);
    });
    let catalogError = '';
    const bootstrapUser = (await window.dashboardBootstrapReady)?.userKey || '';
    let userKey = bootstrapUser;
    let canResume = false;
    try {
        const embedded = document.getElementById('workspaceCatalog');
        let catalog = embedded ? JSON.parse(embedded.textContent) : null;
        if (!catalog || !catalog.success) {
            const response = await fetch('/api/dashboard/workspace/catalog', {credentials: 'same-origin'});
            if (!response.ok) throw new Error('功能目录请求失败，请刷新重试');
            catalog = await response.json();
        }
        Array.from(groups.keys()).filter(key => !['overview', 'favorites', 'business'].includes(key)).forEach(key => groups.delete(key));
        userKey = catalog.user_key || userKey;
        canResume = !!window.workspaceResume && catalog.success && catalog.user_key === bootstrapUser &&
            bootstrapUser === JSON.parse(document.getElementById('dashboardClientConfig').textContent).userKey;
        catalog.groups.forEach(group => groups.set(group.key, group));
    } catch (error) { catalogError = error.message; }
    const storageKey = 'dashboard_favorite_items:' + userKey;
    const hiddenDefaultsKey = 'dashboard_hidden_default_favorites:' + userKey;
    const legacyKey = 'dashboard_favorites:' + userKey;
    const recentKey = 'dashboard_recent_items:' + userKey;
    const orderKey = 'dashboard_favorite_order:' + userKey;
    const defaults = Array.from(document.querySelectorAll('#quickFavorites .quick-card:not(.user-favorite)'));
    const defaultFavoriteMenus = new Set(defaults.map(card => card.dataset.menu));

    function storedList(key) {
        try {
            const list = JSON.parse(localStorage.getItem(key) || '[]');
            return Array.isArray(list) ? list : [];
        } catch (_) { return []; }
    }
    function saveLocal(key, list) {
        try {
            if (userKey && userKey !== 'guest') localStorage.setItem(key, JSON.stringify(list));
        } catch (_) { /* Private browsing should never prevent opening an app. */ }
    }
    function saved() {
        return storedList(storageKey).filter(item => item && item.menu && typeof item.href === 'string');
    }
    // The overview also has legacy links outside the department catalog. Prefer
    // the configured card (including its current permission) over those aliases.
    const assigned = new Map(Array.from(groups.values()).flatMap(group => group.items || [])
        .filter(item => item.assigned).map(item => [item.href, item]));
    function businessItems(group) {
        return group.sources.map(entry).filter(Boolean).map(item => {
            const placed = assigned.get(item.href);
            return placed ? {...placed, overviewVisible: item.overviewVisible} : item;
        });
    }
    function entry(item) {
        const title = item.querySelector('h3, .quick-name, .mini-name, .nav-name');
        const link = item.querySelector('a[href]');
        const menu = (item.dataset.menu || (title && title.textContent) || '').trim();
        const href = item.dataset.href || (link && link.getAttribute('href'));
        if (!menu || !href || href === '#' || item.dataset.allowed === 'false' || item.closest('[data-allowed="false"]')) return null;
        const url = new URL(href, location.href);
        if (!['http:', 'https:'].includes(url.protocol) || url.origin !== location.origin) return null;
        return {menu, href: url.pathname + url.search, iconClass: (item.querySelector('i') || {}).className || 'fa-solid fa-circle-dot', permission: item.dataset.permission || '', overviewVisible: item.dataset.overviewVisible === 'true', id: `${menu}::${url.pathname + url.search}`};
    }

    // Only the current catalog supplies executable targets, including for saved and recent items.
    function target(item) {
        const url = new URL(item.href, location.href);
        url.searchParams.delete('source');
        return url.pathname + url.search + url.hash;
    }
    const itemKey = item => item.menu + '::' + target(item);
    const distinct = items => [...new Map(items.map(item => [itemKey(item), item])).values()];
    const groupFor = new WeakMap();
    for (const group of groups.values()) {
        group.items ||= businessItems(group);
        for (const item of group.items) groupFor.set(item, group.name);
    }
    const currentItems = Array.from(groups.values()).flatMap(group => group.items);
    const available = new Map(currentItems.filter(item => item.allowed !== false).map(item => [itemKey(item), item]));
    const aiFeatureTargets = new Set((groups.get('ai_dept')?.items || []).map(target));
    const overview = distinct(Array.from(groups.entries())
        .filter(([key]) => key !== 'ai_dept')
        .flatMap(([, group]) => group.items)
        .filter(item => item.overviewVisible || !aiFeatureTargets.has(target(item))));
    const searchable = distinct([...overview, ...available.values()]);
    function currentFavorite(item) {
        let url;
        try { url = new URL(item.href, location.href); } catch (_) { return null; }
        if (url.origin !== location.origin) return null;
        const exact = available.get(itemKey(item));
        if (exact) return exact;
        // Older favorites use previous menu names or numbered anchors.
        const path = target(item);
        return currentItems.find(candidate => candidate.allowed !== false && (target(candidate) === path ||
            (/^#workspace-feature-\d+$/.test(url.hash) && candidate.menu === item.menu &&
                new URL(candidate.href, location.href).pathname === url.pathname)));
    }

    let editing = null;
    function favoriteItems() {
        const hidden = new Set(storedList(hiddenDefaultsKey));
        const legacy = new Set(storedList(legacyKey));
        const items = defaults.map(entry).filter(Boolean)
            .concat(sources.filter(node => legacy.has(node.dataset.menu)).map(entry).filter(Boolean), saved())
            .map(currentFavorite).filter(item => item && !hidden.has(item.menu));
        const order = new Map((editing || storedList(orderKey)).map((key, i) => [key, i]));
        const rank = item => order.get(itemKey(item)) ?? order.size;
        return distinct(items).sort((a, b) => rank(a) - rank(b));
    }
    function toggleFavorite(item, active) {
        const save = window.dashboardFavorites.save;
        if (defaultFavoriteMenus.has(item.menu)) {
            const hidden = storedList(hiddenDefaultsKey).filter(menu => menu !== item.menu);
            save(hiddenDefaultsKey, active ? hidden.concat(item.menu) : hidden);
        } else {
            const legacy = storedList(legacyKey);
            if (legacy.includes(item.menu)) save(legacyKey, legacy.filter(menu => menu !== item.menu));
            const values = saved().filter(original => {
                const match = currentFavorite(original);
                return !match || itemKey(match) !== itemKey(item);
            });
            save(storageKey, active ? values : values.concat(item));
        }
    }
    function recentItems() {
        return storedList(recentKey).filter(record => record && available.has(record.key) &&
            Number.isFinite(record.time) && Number.isFinite(new Date(record.time).getTime())).slice(0, 12);
    }
    function remember(item) {
        const key = itemKey(item);
        if (!available.has(key)) return;
        const rest = recentItems().filter(record => record.key !== key);
        saveLocal(recentKey, [{key, time: Date.now()}, ...rest].slice(0, 12));
    }

    const welcome = content.querySelector('.workspace-welcome');
    const quote = welcome.querySelector('#workspaceQuote');
    const headerSearch = document.getElementById('featureSearch');
    let selected = 'favorites';
    const resume = canResume && !catalogError && userKey && userKey !== 'guest'
        ? window.workspaceResume({groups, available, dialogFor, itemKey, sidebar, selection: () => selected}) : null;
    if (resume) selected = resume.group;
    const dailyQuotes = [
        ['再小的想法，也值得一次试飞。', '试飞'],
        ['把重复交给 AI，把创造留给自己。', '创造'],
        ['先完成第一次尝试，再追求完美。', '第一次尝试'],
        ['每天进步一点点，时间会给你答案。', '进步一点点'],
        ['一个人的经验，可以成为整个团队的效率。', '整个团队'],
        ['客户每一次抱怨，都可能藏着一个创新机会。', '创新机会'],
    ];
    const quoteStart = Date.parse('2026-12-17T00:00:00+08:00');
    const dayMs = 86400000;
    let quoteTimer;

    function updateDailyQuote(now) {
        if (!quote) return;
        // 所有账号以北京时间零点为界，切换页面或刷新时仍是同一句。
        const day = Math.floor((now.getTime() - quoteStart) / dayMs);
        const index = ((day % dailyQuotes.length) + dailyQuotes.length) % dailyQuotes.length;
        const [text, highlight] = dailyQuotes[index];
        if (quote.textContent !== text) {
            // 窄屏优先在逗号处换行，避免标点或短词单独成行。
            const clauses = text.match(/[^，]+，?/g).map(part => {
                const span = node('span');
                const [before, after] = part.split(highlight);
                span.append(before);
                if (after !== undefined) span.append(node('em', '', highlight), after);
                return span;
            });
            quote.replaceChildren(...clauses);
            quote.parentElement.hidden = false;
        }
        clearTimeout(quoteTimer);
        quoteTimer = setTimeout(updateWelcome, quoteStart + (day + 1) * dayMs - now.getTime());
    }

    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && !welcome.hidden) updateWelcome();
    });
    function updateWelcome() {
        const now = new Date();
        const hour = now.getHours();
        welcome.querySelector('#workspaceGreeting').textContent = hour < 6 ? '夜深了' : hour < 11 ? '早上好' :
            hour < 13 ? '中午好' : hour < 18 ? '下午好' : '晚上好';
        const date = welcome.querySelector('time');
        date.textContent = now.toLocaleDateString('zh-CN', {year: 'numeric', month: 'long', day: 'numeric'}) +
            '   ' + now.toLocaleDateString('zh-CN', {weekday: 'long'});
        updateDailyQuote(now);
    }
    function node(tag, className, text) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        if (text) element.textContent = text;
        return element;
    }
    function icon(name) {
        const ns = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(ns, 'svg');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('class', 'ui-icon');
        svg.setAttribute('aria-hidden', 'true');
        const use = document.createElementNS(ns, 'use');
        use.setAttribute('href', '#ui-' + (document.getElementById('ui-' + name) ? name : 'overview'));
        svg.append(use);
        return svg;
    }
    function button(className, label, onClick) {
        const control = node('button', className);
        control.type = 'button';
        control.setAttribute('aria-label', label);
        control.addEventListener('click', onClick);
        return control;
    }
    function action(label, symbol, onClick, style = '') {
        const control = button('workspace-action ' + style, label, onClick);
        if (symbol) control.append(icon(symbol));
        control.append(label);
        return control;
    }
    function heading(label, symbol, count, level = 'h1') {
        const row = node('div', 'workspace-heading');
        const title = node(level, 'workspace-title');
        title.append(icon(symbol), label);
        row.append(title);
        if (count != null) row.append(node('span', 'workspace-total', String(count)));
        return row;
    }

    const appDetails = {
        '创新提案管理': ['amber', '提交提案，跟进评审进度'],
        '报告智能体': ['purple', '生成日报、周报和月报'],
        '培训视频': ['coral', '在线学习培训课程'],
        '智能补货中心': ['blue', '查看库存与补货建议', '/static/branding/replenishment-ship.png'],
        '智能补货中心-Tiktok': ['dark', '管理 TikTok 店铺补货'],
        '智能补货中心-沃尔玛': ['sky', '管理沃尔玛店铺补货'],
        '小哈': ['teal', 'AI 图片生成与处理', '/static/branding/xiaoha.png'],
        '经营分析': ['indigo', '分析销售、利润和库存'],
        '差评分析系统': ['teal', '分析差评，定位产品问题'],
        'FBA追踪码/IEN查询': ['sky', '查询追踪码、IEN 和物流单号'],
        '亚马逊站内信回复智能体': ['purple', '辅助回复亚马逊站内信'],
        '客服': ['indigo', '管理跟单信息与备注'],
        '用研智能体': ['teal', '问卷、深访与用户研究', '/static/branding/research-owl.png'],
    };
    function appIcon(item) {
        const palette = ['blue', 'indigo', 'coral', 'teal', 'purple', 'sky', 'amber'];
        const [color, , image] = appDetails[item.menu] || [];
        const tone = color || palette[item.menu.charCodeAt(0) % palette.length];
        const tile = node('span', 'app-icon ' + tone);
        tile.setAttribute('aria-hidden', 'true');
        const fallback = () => tile.replaceChildren(node('i', item.iconClass || 'fa-solid fa-table-columns'));
        if (image) {
            const avatar = document.createElement('img');
            avatar.alt = '';
            avatar.draggable = false;
            avatar.addEventListener('error', fallback, {once: true});
            avatar.src = image;
            tile.append(avatar);
        } else {
            fallback();
        }
        return tile;
    }
    function dialogFor(item) {
        if (item.href.endsWith('#innovation-quick-export')) return document.querySelector('hr-innovation-export');
        if (item.menu === '创新项目删除') return document.getElementById('innovationDeleteDialog');
    }
    function openApp(item) {
        if (item.allowed === false) {
            window.alert('暂无该功能权限，请联系管理员开通。');
            return;
        }
        remember(item);
        window._logMenuClick?.(item.menu, item.href);
        const dialog = dialogFor(item);
        if (dialog) dialog.showModal();
        else {
            resume?.open(item);
            window.location.href = item.href;
        }
    }

    function configureOrder(card, item, index) {
        card.draggable = true;
        const moves = node('div', 'order-buttons');
        const move = (from, to) => {
            if (from === to || from < 0 || from >= editing.length) return;
            editing.splice(to, 0, ...editing.splice(from, 1));
            render();
            workspace.querySelectorAll('.workspace-card')[to].focus();
        };
        for (const delta of [-1, 1]) {
            const label = delta < 0 ? '前移' : '后移';
            const control = button('', label + item.menu, () => move(index, index + delta));
            control.disabled = index + delta < 0 || index + delta >= editing.length;
            control.title = label;
            control.append(icon('chevron'));
            moves.append(control);
        }
        card.append(moves);
        card.addEventListener('dragstart', event => {
            event.dataTransfer.setData('text/plain', itemKey(item));
            event.dataTransfer.effectAllowed = 'move';
            card.classList.add('dragging');
        });
        card.addEventListener('dragover', event => {
            event.preventDefault();
            card.classList.add('drop-target');
        });
        card.addEventListener('dragleave', () => card.classList.remove('drop-target'));
        card.addEventListener('dragend', () => card.classList.remove('dragging'));
        card.addEventListener('drop', event => {
            event.preventDefault();
            card.classList.remove('drop-target');
            move(editing.indexOf(event.dataTransfer.getData('text/plain')), index);
        });
    }

    function setStar(control, active) {
        control.classList.toggle('active', active);
        control.title = active ? '取消收藏' : '收藏功能';
        control.setAttribute('aria-label', control.title);
        control.setAttribute('aria-pressed', String(active));
    }
    function createCard(item, index, favorites) {
        const locked = item.allowed === false;
        const card = node('div', 'workspace-card');
        card.classList.toggle('locked', locked);
        card.tabIndex = 0;
        card.append(appIcon(item), node('strong', '', item.menu));
        if (locked) {
            const lock = node('span', 'workspace-lock', '未开通权限');
            lock.prepend(node('i', 'fa-solid fa-lock'));
            card.append(lock);
        } else {
            const summary = appDetails[item.menu]?.[1] || groupFor.get(item);
            card.append(node('span', 'app-summary', summary));
        }
        if (editing) {
            configureOrder(card, item, index);
            return card;
        }
        const adding = selected === 'add';
        const dialog = !adding && dialogFor(item);
        card.setAttribute('role', dialog || adding ? 'button' : 'link');
        card.setAttribute('aria-disabled', String(locked));
        if (dialog) card.setAttribute('aria-haspopup', 'dialog');
        const activate = () => adding ? card.querySelector('.favorite-toggle').click() : openApp(item);
        card.addEventListener('click', event => { if (!event.target.closest('button')) activate(); });
        card.addEventListener('keydown', event => {
            if (event.target === card && (event.key === 'Enter' || event.key === ' ')) {
                event.preventDefault();
                activate();
            }
        });
        if (!locked) {
            const star = button('favorite-toggle', '收藏功能', () => {
                const active = star.classList.contains('active');
                toggleFavorite(item, active);
                if (selected === 'favorites' && !headerSearch.value.trim()) render();
                else {
                    setStar(star, !active);
                    if (adding) card.setAttribute('aria-pressed', String(!active));
                }
            });
            star.dataset.favoriteId = item.id;
            star.dataset.favoriteMenu = item.menu;
            star.append(icon('favorites'));
            setStar(star, favorites.has(itemKey(item)));
            if (adding) card.setAttribute('aria-pressed', star.getAttribute('aria-pressed'));
            card.append(star);
        }
        return card;
    }

    function renderRecent() {
        const recent = recentItems();
        const section = node('section', 'recent-section');
        const row = heading('最近使用', 'recent', null, 'h2');
        const list = node('div', 'recent-list');
        if (recent.length) {
            const more = action('查看全部', null, () => select('recent'), 'quiet');
            more.append(icon('chevron'));
            row.append(more);
        } else {
            list.append(node('div', 'workspace-status', '打开应用后，最近使用的记录会显示在这里'));
        }
        for (const {key, time} of recent.slice(0, 4)) {
            const item = available.get(key);
            const link = button('recent-item', item.menu, () => openApp(item));
            link.title = item.menu;
            const copy = node('span', 'recent-copy');
            const date = new Date(time);
            const today = date.toDateString() === new Date().toDateString();
            const stamp = node('time', '', today ? '今天 ' + date.toTimeString().slice(0, 5) :
                date.toLocaleDateString('zh-CN', {month: 'long', day: 'numeric'}));
            stamp.dateTime = date.toISOString();
            copy.append(node('strong', '', item.menu), stamp);
            link.append(appIcon(item), copy);
            list.append(link);
        }
        section.append(row, list);
        workspace.append(section);
    }
    function render() {
        const query = headerSearch.value.trim().toLocaleLowerCase();
        const key = query && selected !== 'add' ? 'search' : selected;
        const home = key === 'favorites';
        const group = groups.get(key);
        const favorites = favoriteItems();
        const favoriteKeys = new Set(favorites.map(itemKey));
        const matches = item => item.menu.toLocaleLowerCase().includes(query);
        let items;
        switch (key) {
            case 'add': items = [...available.values()].filter(matches); break;
            case 'search': items = searchable.filter(matches); break;
            case 'favorites': items = favorites; break;
            case 'recent': items = recentItems().map(record => available.get(record.key)); break;
            case 'overview': items = overview; break;
            default: items = group.items;
        }
        const ordered = items.filter(item => item.allowed !== false).concat(items.filter(item => item.allowed === false));
        const label = group?.name || {search: '搜索结果', recent: '最近使用', add: '添加应用'}[key];
        const row = heading(label, key, items.length);
        const grid = node('div', 'workspace-grid');
        grid.id = 'workspaceFeatureGrid';
        welcome.hidden = !home;
        if (home) updateWelcome();
        sidebar.querySelectorAll('[data-group]').forEach(control => {
            const active = key === control.dataset.group;
            control.classList.toggle('active', active);
            control.setAttribute('aria-pressed', String(active));
        });
        if (editing) {
            editing = Array.from(favoriteKeys);
            row.append(action('取消', null, () => { editing = null; render(); }, 'quiet'),
                action('完成', 'check', () => {
                    saveLocal(orderKey, editing);
                    editing = null;
                    render();
                }, 'primary'));
        } else if (home) {
            if (items.length > 1) row.append(action('整理收藏', 'sort', () => {
                editing = Array.from(favoriteKeys);
                render();
            }));
            row.append(action('添加应用', 'add', () => select('add'), 'primary'));
        } else if (key === 'add') {
            row.append(action('完成', 'check', () => select('favorites'), 'primary'));
        } else if (key === 'recent' && items.length) {
            row.append(action('清空记录', 'trash', () => {
                if (!window.confirm('清空当前账号在此浏览器中的最近使用记录？')) return;
                saveLocal(recentKey, []);
                render();
            }));
        } else if (query) {
            row.append(action('退出搜索', 'arrow', () => select(selected), 'quiet'));
        }
        let warning = catalogError;
        if (group?.errors?.length || ((key === 'overview' || key === 'add' || query) && [...groups.values()].some(item => item.errors?.length))) {
            warning = '部分部门功能加载失败，请刷新重试。已加载的功能仍可使用。';
        }
        workspace.replaceChildren(row);
        if (key === 'add') workspace.append(node('p', 'workspace-tip', '点击应用即可收藏或取消收藏，金色星标表示已收藏。'));
        if (editing) workspace.append(node('p', 'workspace-tip', '拖动卡片或点击箭头调整顺序，完成后保存在当前浏览器。'));
        if (warning) {
            const notice = node('p', 'workspace-notice', warning);
            notice.setAttribute('role', 'alert');
            workspace.append(notice);
        }
        workspace.append(grid);
        if (!ordered.length) {
            const message = query ? '没有找到匹配的应用，请更换关键词。'
                : home ? '还没有收藏，点击应用右上角的星标即可添加。'
                : key === 'recent' ? '还没有最近使用记录。' : '当前部门尚未配置应用。';
            grid.append(node('div', 'workspace-status', message));
        }
        const lockedCount = ordered.filter(item => item.allowed === false).length;
        ordered.forEach((item, index) => {
            if (index === ordered.length - lockedCount) {
                const divider = node('div', 'workspace-locked-divider', '未开通功能（' + lockedCount + '）');
                divider.setAttribute('role', 'separator');
                divider.setAttribute('aria-label', '未开通功能');
                grid.append(divider);
            }
            grid.append(createCard(item, index, favoriteKeys));
        });
        if (home && !editing && (items.length || recentItems().length)) renderRecent();
    }

    const mobile = window.matchMedia('(max-width: 760px)');
    const toggle = document.getElementById('sidebarToggle');
    const backdrop = document.querySelector('.nav-backdrop');
    function syncNavigation(open = false) {
        const expanded = mobile.matches ? open : !document.body.classList.contains('nav-compact');
        document.body.classList.toggle('nav-open', mobile.matches && open);
        backdrop.hidden = !mobile.matches || !open;
        toggle.disabled = false;
        toggle.setAttribute('aria-expanded', String(expanded));
        toggle.title = expanded ? '收起导航' : '展开导航';
        toggle.setAttribute('aria-label', toggle.title);
        if (mobile.matches && open) (sidebar.querySelector('.active') || sidebar.querySelector('[data-group]'))?.focus();
    }
    function select(key) {
        selected = key;
        resume?.select();
        editing = null;
        headerSearch.value = '';
        syncNavigation();
        render();
        window.scrollTo(0, 0);
    }
    toggle.addEventListener('click', () => {
        if (!mobile.matches) document.body.classList.toggle('nav-compact');
        syncNavigation(backdrop.hidden);
    });
    backdrop.addEventListener('click', () => syncNavigation());
    mobile.addEventListener('change', () => syncNavigation());
    syncNavigation();

    function navItem(key, name, count) {
        const control = button('side-nav-item', name, () => select(key));
        control.dataset.group = key;
        control.title = name;
        control.append(icon(key), node('span', '', name));
        if (count != null) control.append(node('span', 'workspace-count', String(count)));
        return control;
    }
    sidebar.replaceChildren(navItem('overview', '总览'), navItem('favorites', '我的收藏'));
    const innovation = innovationSource && currentFavorite(entry(innovationSource));
    if (innovation) {
        const link = node('a', 'side-nav-item');
        link.href = innovation.href;
        link.title = innovation.menu;
        link.setAttribute('aria-label', innovation.menu);
        link.append(icon('idea'), node('span', '', innovation.menu));
        link.addEventListener('click', event => {
            remember(innovation);
            if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) resume?.open(innovation);
            window._logMenuClick?.(innovation.menu, link.href);
        });
        sidebar.append(link);
    }
    sidebar.append(navItem('recent', '最近使用'));
    const departmentsList = node('div', 'department-list');
    const sectionToggle = button('nav-section', '部门应用', () => {
        departmentsList.hidden = !departmentsList.hidden;
        sectionToggle.setAttribute('aria-expanded', String(!departmentsList.hidden));
    });
    sectionToggle.setAttribute('aria-expanded', 'true');
    sectionToggle.append('部门应用', icon('chevron'));
    groups.forEach((group, key) => {
        if (['overview', 'favorites', 'business'].includes(key)) return;
        departmentsList.append(navItem(key, group.name, group.items.length));
    });
    sidebar.append(node('div', 'nav-divider'), sectionToggle, departmentsList);

    if (/Mac|iPhone|iPad/.test(navigator.platform)) document.querySelector('.search-wrap kbd').textContent = '⌘ K';
    headerSearch.addEventListener('focus', () => syncNavigation());
    headerSearch.addEventListener('input', () => {
        editing = null;
        render();
        window.scrollTo(0, 0);
    });
    headerSearch.addEventListener('keydown', event => {
        if (event.isComposing) return;
        if (event.key === 'Enter' && headerSearch.value.trim()) workspace.querySelector('.workspace-card:not(.locked)')?.click();
        if (event.key === 'Escape') {
            event.preventDefault();
            select(selected);
            headerSearch.blur();
        }
    });
    document.addEventListener('keydown', event => {
        if (document.querySelector('dialog[open], .identity-switch-modal.open') || event.isComposing) return;
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
            event.preventDefault();
            headerSearch.focus();
            headerSearch.select();
        } else if (event.key === 'Escape' && !backdrop.hidden) {
            syncNavigation();
            toggle.focus();
        } else if (event.key === 'Escape' && (editing || headerSearch.value)) {
            select(selected);
        } else if (event.key === 'Escape' && selected === 'add') {
            select('favorites');
        }
    });

    render();
    performance.mark('dashboard-content-ready');
    window.dispatchEvent(new Event('dashboard:content-ready'));
    window.addEventListener('dashboard-favorites-updated', event => {
        if (event.detail?.userKey === userKey) render();
    });
    window.addEventListener('pageshow', event => { if (event.persisted) render(); });
    resume?.mount();
})();
