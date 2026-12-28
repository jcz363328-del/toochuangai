(() => {
    'use strict';
    const $ = id => document.getElementById(id);
    const root = $('portal');
    const settingsUrl = '/api/admin/portal_settings';
    const pageSize = 12;
    const isPublic = list => list.some(name => ['all', '*', '全部', '登录用户', '全体已登录用户'].includes(name.toLowerCase()));
    let data, tab = 'rules', page = 1, editing, person, overview, pending = 0, toastTimer;
    let groupNames, memberNames, ruleNames, pickDepartments, pickMembers;
    const modes = {default: '遵循默认规则', allow: '单独授权', deny: '单独禁用'};
    const node = (tag, text, cls) => {
        const n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined) n.textContent = text;
        return n;
    };
    function button(label, click, cls = 'action') {
        const b = node('button', label, cls);
        b.type = 'button'; b.addEventListener('click', click);
        return b;
    }
    function notice(id, message = '') {
        $(id).textContent = message;
        $(id).hidden = !message;
    }
    function success(message) {
        notice('toast', message);
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => notice('toast'), 3000);
    }
    async function api(url, body) {
        const options = {cache: 'no-store', credentials: 'same-origin'};
        if (body) Object.assign(options, {method: 'POST', body: JSON.stringify(body),
            headers: {'Content-Type': 'application/json', 'X-Permission-CSRF': root.dataset.token}});
        let response, result;
        try {
            response = await fetch(url, options);
        } catch (_) {
            throw new Error('无法连接主站，请检查网络后重试。');
        }
        try {
            result = await response.json();
        } catch (_) {
            if (response.status === 404) throw new Error('主站未找到该接口（404），请确认主站已更新并重启后再刷新。');
            if (response.status === 401 || response.redirected) throw new Error('登录状态已过期，请重新登录。');
            throw new Error('主站返回异常（HTTP ' + response.status + '），请稍后刷新重试。');
        }
        if (!response.ok || !result?.success) throw new Error(result?.message || '操作失败，请刷新后重试。');
        return result;
    }
    function displayMember(value) {
        if (value === '@department_leader') return '部门负责人';
        return memberNames.get(value) || (/^o[un][_-]/.test(value) ? '飞书成员（尾号 ' + value.slice(-4) + '）' : value);
    }
    function tags(values, color = '', empty = '未设置', max = 2, onSelect) {
        if (!values.length) return node('span', empty, 'note');
        const box = node('div', undefined, 'tags');
        const tag = (value, index) => onSelect
            ? button(value, () => onSelect(index), 'tag ' + color)
            : node('span', value, 'tag ' + color);
        box.append(...values.slice(0, max).map(tag));
        if (values.length > max) {
            const more = button('+' + (values.length - max), () => {
                box.replaceChildren(...values.map(tag));
            }, 'tag');
            more.title = values.join('、');
            more.setAttribute('aria-label', '展开全部，共' + values.length + '项');
            box.append(more);
        }
        return box;
    }
    function feature(name, icon, tone = '', sub = '') {
        const wrap = node('div', undefined, 'feature');
        const pic = node('span', undefined, 'feature-icon ' + tone);
        pic.append(node('i', undefined, 'fa-solid fa-' + icon));
        const label = node('div', name);
        if (sub) label.append(node('small', sub));
        wrap.append(pic, label);
        return wrap;
    }
    function status(value, yes = '已启用', no = '已停用') {
        return node('span', value ? yes : no, value ? 'state' : 'state off');
    }
    function table(headers, widths, rows, action = true) {
        const el = node('table');
        const head = el.createTHead().insertRow();
        headers.forEach((title, index) => {
            const th = node('th', title); th.style.width = widths[index] + '%'; th.scope = 'col';
            head.append(th);
        });
        const body = el.createTBody();
        for (const cells of rows) {
            const row = body.insertRow();
            cells.forEach((value, index) => {
                const cell = row.insertCell();
                cell.dataset.label = headers[index];
                if (index === cells.length - 1 && action) cell.className = 'cell-action';
                cell.append(value);
            });
        }
        $('content').replaceChildren(el);
    }
    const cardNames = keys => keys.map(key => groupNames.get(key)).filter(Boolean);
    const associated = key => data.cards.filter(card => card.rules.includes(key));
    function ruleLocations(rule) {
        const cards = associated(rule.function_name);
        const groups = [...new Set(cards.flatMap(card => card.groups))];
        return tags(cardNames(groups), 'blue', cards.length ? '仅总览' : '无独立入口');
    }
    function includesQuery(values, q) {
        return !q || values.join(' ').toLowerCase().includes(q);
    }
    function paginate(rows, emptyText = '没有符合条件的功能') {
        $('pages').hidden = !rows.length;
        if (!rows.length) {
            $('content').replaceChildren(node('p', emptyText, 'empty'));
            return [];
        }
        const pages = Math.ceil(rows.length / pageSize);
        page = Math.min(page, pages);
        const start = (page - 1) * pageSize;
        const visible = rows.slice(start, start + pageSize);
        $('range').textContent = '第 ' + (start + 1) + '–' + (start + visible.length) + ' 项，共 ' + rows.length + ' 项';
        $('pageNumber').textContent = page + ' / ' + pages;
        $('prev').disabled = page === 1;
        $('next').disabled = page === pages;
        return visible;
    }
    const records = createPortalRecords({$, node, button, notice, success, api, table, paginate, picker, status,
        firstPage: () => { page = 1; }});
    function render() {
        if (records.has(tab)) return records.render();
        if (!data) return;
        $('people').hidden = tab !== 'people';
        $('filters').hidden = tab === 'people' && !person;
        $('department').hidden = tab === 'people';
        $('pages').hidden = true;
        $('recentButton').hidden = !person;
        if (tab === 'people' && !person) { showRecent(); return; }
        const q = $('query').value.trim().toLowerCase();
        const dept = $('department').value, state = $('state').value;
        $('resetFilters').hidden = !(q || dept || state);
        let rows;
        if (tab === 'rules') {
            rows = data.rules.filter(r => {
                const all = isPublic(r.departments);
                return (!dept || all || r.departments.includes(dept))
                    && (!state || (state === 'public' ? all : state === 'enabled' ? r.enabled : !r.enabled))
                    && includesQuery([r.name, ...r.departments, ...r.users.map(displayMember),
                        ...associated(r.function_name).map(c => c.name)], q);
            });
        } else if (tab === 'cards') {
            rows = data.cards.filter(c => (!dept || c.groups.includes(dept))
                && (!state || (state === 'custom' ? c.custom : state === 'overview' ? !c.groups.length : !c.custom))
                && includesQuery([c.name, ...c.aliases, ...cardNames(c.groups), ...c.rules.map(key => ruleNames.get(key))], q));
        } else {
            rows = person.permissions.filter(p => (!state || (state === 'custom' ? p.override_state : state === 'allowed' ? p.has_permission : !p.has_permission))
                && includesQuery([p.name], q));
        }
        $('total').textContent = '共 ' + rows.length + ' 项';
        const visible = paginate(rows);
        if (!visible.length) return;
        if (tab === 'rules') {
            table(['功能名称', '访问部门', '额外成员', '所在部门卡片', '状态', '操作'], [23, 23, 15, 20, 9, 10],
                visible.map(r => {
                    const all = isPublic(r.departments);
                    const icon = all ? 'earth-asia' : r.departments.length ? 'building' : 'user';
                    return [feature(r.name, icon, all ? 'green' : r.departments.length ? '' : 'violet'),
                        all ? tags(['全体登录用户'], 'public') : tags(r.departments, '', '未指定部门'),
                        tags(r.users.map(displayMember), '', '—'), ruleLocations(r), status(r.enabled),
                        button('设置权限', () => edit('rule', r))];
                }));
        } else if (tab === 'cards') {
            table(['功能卡片', '展示部门', '关联权限（点击设置）', '位置来源', '操作'], [25, 28, 24, 12, 11],
                visible.map(c => [feature(c.name, 'table-cells-large', '', c.aliases.join('、')),
                    tags(cardNames(c.groups), 'blue', '仅总览', 3),
                    tags(c.rules.map(key => ruleNames.get(key)), 'blue', '—', 2,
                        index => edit('rule', data.rules.find(r => r.function_name === c.rules[index]))),
                    node('span', c.custom ? '自定义' : '系统默认', c.custom ? 'tag public' : 'note'),
                    button('调整位置', () => edit('placement', c))]));
        } else {
            $('memberSummary').replaceChildren(node('strong', person.name),
                node('span', (person.departments.join('、') || '未获取到部门') + ' · 已授权 ' +
                    person.permissions.filter(p => p.has_permission).length + ' 项', 'note'));
            table(['功能名称', '当前权限', '个人设置', '操作'], [40, 22, 23, 15],
                visible.map(p => [feature(p.name, 'user-check'), status(p.has_permission, '已授权', '未授权'),
                    modes[p.override_state || 'default'], button('调整权限', () => edit('override', p))]));
        }
    }
    function resetFilters() {
        $('query').value = '';
        $('query').placeholder = tab === 'rules' ? '搜索功能、部门或成员' : tab === 'cards' ? '搜索卡片、部门或关联权限' : '搜索成员的功能权限';
        $('department').replaceChildren(new Option(tab === 'cards' ? '全部展示部门' : '全部访问部门', ''));
        if (tab === 'rules') data.departments.forEach(name => $('department').add(new Option(name, name)));
        if (tab === 'cards') data.groups.forEach(group => $('department').add(new Option(group.name, group.key)));
        const states = {rules: [['全部状态', ''], ['已启用', 'enabled'], ['已停用', 'disabled'], ['全员开放', 'public']],
            cards: [['全部位置', ''], ['自定义', 'custom'], ['系统默认', 'default'], ['仅总览', 'overview']],
            people: [['全部权限', ''], ['已授权', 'allowed'], ['未授权', 'denied'], ['已单独设置', 'custom']]};
        $('state').replaceChildren(...states[tab].map(([label, value]) => new Option(label, value)));
        page = 1;
        render();
    }
    function showRecent() {
        if (!overview) {
            $('memberSummary').replaceChildren();
            $('content').replaceChildren(node('p', '输入成员姓名，查看和调整个人权限。', 'empty'));
            return;
        }
        const summary = overview.summary;
        $('memberSummary').replaceChildren(node('strong', '最近调整'),
            node('span', '共 ' + summary.user_count + ' 人 · 单独授权 ' + summary.grant_count + ' 项 · 单独禁用 ' + summary.deny_count + ' 项', 'note'));
        if (!overview.recent.length) {
            $('content').replaceChildren(node('p', '目前没有单独设置的个人权限。', 'empty'));
            return;
        }
        table(['成员', '功能名称', '个人设置', '操作人', '修改时间'], [19, 28, 14, 17, 22],
            overview.recent.map(item => [button(item.user_name || displayMember(item.user_id),
                () => searchPerson(item.user_id), 'text'), item.function_display_name,
                status(item.is_allowed, '单独授权', '单独禁用'), item.updated_by || '—', item.updated_at || '—']), false);
    }
    async function recent() {
        const op = ++pending;
        person = null; $('member').value = '';
        notice('problem'); resetFilters();
        try {
            const res = await api(root.dataset.overview);
            if (op === pending) { overview = res.data; render(); }
        } catch (error) { if (op === pending) notice('problem', error.message); }
    }
    async function searchPerson(value) {
        const op = ++pending;
        notice('problem');
        person = null;
        $('people').hidden = false; $('filters').hidden = $('pages').hidden = true;
        $('memberSummary').replaceChildren(); $('recentButton').hidden = false;
        $('content').replaceChildren(node('p', '正在查询成员权限…', 'empty'));
        try {
            const result = await api('/api/admin/search_user', {search_value: value});
            if (op !== pending) return;
            person = result.data;
            $('member').value = person.name;
            resetFilters();
        } catch (error) {
            if (op === pending) { notice('problem', error.message); render(); }
        }
    }
    function selectTab(key) {
        ++pending;
        tab = key;
        for (const b of $('tabs').children) b.setAttribute('aria-pressed', String(b.dataset.tab === tab));
        notice('problem');
        records.select(tab);
        if (records.has(tab)) {
            $('people').hidden = $('filters').hidden = true;
            return;
        }
        if (tab === 'people') recent();
        else resetFilters();
    }
    async function load() {
        const op = ++pending;
        $('refresh').disabled = true;
        for (const b of $('tabs').children) b.disabled = true;
        notice('problem');
        try {
            const res = await api(settingsUrl);
            if (op !== pending) return;
            const initialQuery = !data && new URLSearchParams(location.search).get('q');
            data = res.data;
            groupNames = new Map(data.groups.map(v => [v.key, v.name]));
            memberNames = new Map(data.members.map(v => [v.id, v.name]));
            ruleNames = new Map(data.rules.map(v => [v.function_name, v.name]));
            $('members').replaceChildren(...[...new Set(memberNames.values())].map(name => new Option(name, name)));
            $('ruleCount').textContent = data.rules.length;
            $('cardCount').textContent = data.cards.length;
            selectTab(tab);
            if (initialQuery && tab === 'rules') {
                $('query').value = initialQuery;
                render();
            }
        } catch (error) {
            notice('problem', error.message);
            if (!data) $('content').replaceChildren(node('p', '无法读取权限设置，请点击右上角刷新。', 'empty'));
        } finally {
            $('refresh').disabled = false;
            for (const b of $('tabs').children) b.disabled = !data && !records.has(b.dataset.tab);
        }
    }

    const form = $('editForm');
    const scope = form.elements.namedItem('scope');
    const overrides = form.elements.namedItem('override');

    function picker(section, label, choices, selected, {display = key => key, customLimit = 0} = {}) {
        const values = new Set(selected);
        const title = node('div', undefined, 'picker-title');
        const count = node('small');
        const chips = node('div', undefined, 'tags picker-tags');
        const search = node('input', undefined, 'picker-input');
        const list = node('div', undefined, 'options');
        title.append(node('b', label), count);
        search.type = 'search';
        search.setAttribute('aria-label', '搜索并选择' + label);
        search.placeholder = '搜索并选择' + label + (customLimit ? '，也可输入完整姓名手动添加' : '');
        list.hidden = true;
        section.replaceChildren(title, chips, search, list);
        function sync() {
            count.textContent = '已选 ' + values.size + ' 项';
            chips.replaceChildren();
            for (const key of values) {
                const chip = button(display(key), () => {
                    values.delete(key);
                    sync();
                    for (const option of list.querySelectorAll('input')) {
                        if (option.value === key) option.checked = false;
                    }
                }, 'tag blue');
                chip.setAttribute('aria-label', '移除' + display(key));
                chip.append(node('i', undefined, 'fa-solid fa-xmark'));
                chips.append(chip);
            }
        }
        function filter() {
            list.hidden = false;
            const name = search.value.trim();
            const query = name.toLowerCase();
            list.replaceChildren();
            for (const key of choices) {
                if (!includesQuery([display(key), key], query)) continue;
                const option = node('label', undefined, 'option');
                const input = node('input');
                input.type = 'checkbox';
                input.value = key;
                input.checked = values.has(key);
                input.addEventListener('change', () => {
                    if (input.checked) values.add(key);
                    else values.delete(key);
                    sync();
                });
                option.append(input, display(key));
                list.append(option);
            }
            if (customLimit && name && !choices.has(name)) {
                if (name.length > customLimit) {
                    list.append(node('span', label + '姓名不能超过 ' + customLimit + ' 个字符。', 'note'));
                } else {
                    list.append(button('添加姓名“' + name + '”', () => {
                        choices.add(name);
                        values.add(name);
                        sync();
                        search.value = '';
                        search.focus();
                    }, 'text'));
                }
            }
            if (!list.childElementCount) list.append(node('span', '没有匹配的' + label, 'note'));
            list.scrollTop = 0;
        }
        search.addEventListener('input', filter);
        search.addEventListener('focus', filter);
        search.addEventListener('click', () => { if (list.hidden) filter(); });
        search.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });
        sync();
        return values;
    }
    function hideOtherLists(event) {
        for (const list of event.currentTarget.querySelectorAll('.options:not([hidden])')) {
            if (!list.parentElement.contains(event.target)) list.hidden = true;
        }
    }
    // 收起列表会改变后续控件的位置，等点击完成再收起，避免误点。
    for (const container of [form, $('recordForm')]) {
        container.addEventListener('click', hideOtherLists);
        container.addEventListener('focusin', event => {
            if (event.target.matches(':focus-visible')) hideOtherLists(event);
        });
    }

    function updateScope() {
        const all = scope.value === 'all';
        $('customAccess').hidden = all;
        $('disableHint').hidden = $('enabled').checked;
        $('accessHint').textContent = all
            ? '所有登录用户均可访问。已单独禁用的成员仍按个人设置执行。'
            : '所选部门和成员均可访问。部门按现有层级规则包含下级部门。个人设置优先，清空名单不会清除个人设置。';
    }
    function edit(type, item) {
        editing = {type, item};
        notice('editError');
        $('editTitle').textContent = item.name;
        $('editType').textContent = {rule: '设置功能权限', placement: '调整展示部门', override: '调整个人权限'}[type];
        $('ruleFields').hidden = type !== 'rule';
        $('cardFields').hidden = type !== 'placement';
        $('overrideFields').hidden = type !== 'override';
        const admin = item.function_name === 'admin_functions';
        const entries = associated(item.function_name).map(card => card.name);
        $('impact').hidden = type === 'placement' || (!admin && entries.length < 2);
        $('impact').classList.toggle('sensitive', admin);
        $('impact').textContent = admin
            ? '此权限可管理授权、计算机和参数，也可删除创新项目和切换测试身份。请保留自己的管理权限。'
            : '以下入口共用此权限，保存后将一起生效。' + entries.join('、');
        if (['innovation_new_year', 'innovation_reward_manage'].includes(item.function_name)) {
            $('impact').hidden = false;
            $('impact').textContent = item.description;
        }
        if (type === 'rule') {
            const all = isPublic(item.departments);
            $('enabled').checked = item.enabled;
            $('enabled').disabled = admin;
            form.querySelector('[name=scope][value=all]').disabled = admin;
            scope.value = all && !admin ? 'all' : 'custom';
            $('leader').checked = item.users.includes('@department_leader');
            pickDepartments = picker($('departmentPicker'), '部门', data.departments, all ? [] : item.departments);
            const users = item.users.filter(id => id !== '@department_leader');
            const choices = new Set(users);
            for (const [id, name] of memberNames) {
                if (!choices.has(name)) choices.add(id);
            }
            pickMembers = picker($('memberPicker'), '成员', choices, users, {display: displayMember});
            updateScope();
        } else if (type === 'placement') {
            $('destinations').replaceChildren();
            for (const group of data.groups) {
                const label = node('label');
                const input = node('input');
                input.type = 'checkbox';
                input.value = group.key;
                input.checked = item.groups.includes(group.key);
                label.append(input, group.name);
                $('destinations').append(label);
            }
            $('defaultGroups').textContent = '默认位置为' + (cardNames(item.defaults).join('、') || '仅总览');
            $('cardHint').textContent = '关联权限为' + item.rules.map(key => ruleNames.get(key)).join('、')
                + '。同一入口的多个名称会一起调整，成员仍需具备对应权限。';
        } else {
            $('overrideSubject').textContent = person.name + ' · ' + (item.has_permission ? '当前已授权' : '当前未授权');
            overrides.value = item.override_state || 'default';
        }
        $('editor').showModal();
        form.querySelector('.edit-body').scrollTop = 0;
    }
    $('restore').onclick = () => {
        for (const input of $('destinations').querySelectorAll('input')) {
            input.checked = editing.item.defaults.includes(input.value);
        }
        notice('editError');
    };
    form.addEventListener('change', e => {
        if (e.target.name === 'scope' || e.target.id === 'enabled') updateScope();
    });
    $('cancel').onclick = $('close').onclick = () => $('editor').close();
    $('editor').oncancel = e => { if ($('save').disabled) e.preventDefault(); };

    form.addEventListener('submit', async e => {
        e.preventDefault();
        if ($('save').disabled) return;
        const {type, item} = editing;
        notice('editError');
        $('close').disabled = $('cancel').disabled = $('save').disabled = true;
        $('save').textContent = '正在保存…';
        form.querySelector('.edit-body').inert = true;
        try {
            if (type === 'rule') {
                const departments = scope.value === 'all' ? ['all'] : [...pickDepartments];
                const users = [...pickMembers];
                if ($('leader').checked) users.push('@department_leader');
                const res = await api(settingsUrl, {type, id: item.id, version: item.version,
                    enabled: $('enabled').checked, departments, users});
                Object.assign(item, res.rule);
            } else if (type === 'placement') {
                const groups = Array.from($('destinations').querySelectorAll('input:checked'), el => el.value);
                if (!groups.length && item.defaults.length) throw new Error('请至少选择一个展示部门，或恢复默认位置。');
                const res = await api(settingsUrl, {type, href: item.href, groups, version: item.version});
                Object.assign(item, res.card);
            } else {
                const urls = {allow: '/api/admin/grant_permission', deny: '/api/admin/revoke_permission', default: root.dataset.reset};
                await api(urls[overrides.value], {user_id: person.user_id, user_name: person.name, function_name: item.function_name});
                overview = null;
            }
            $('editor').close();
            success({rule: '功能权限已保存', placement: '卡片位置已保存，刷新工作台后可查看', override: '个人权限已保存'}[type]);
            if (type === 'override') searchPerson(person.user_id);
            else render();
        } catch (error) {
            notice('editError', error.message);
        } finally {
            form.querySelector('.edit-body').inert = false;
            $('close').disabled = $('cancel').disabled = $('save').disabled = false;
            $('save').textContent = '保存设置';
        }
    });
    $('query').oninput = $('department').onchange = $('state').onchange = () => { page = 1; render(); };
    $('prev').onclick = () => { page--; render(); };
    $('next').onclick = () => { page++; render(); };
    $('resetFilters').onclick = resetFilters;
    $('refresh').onclick = () => records.has(tab) ? records.refresh() : load();
    for (const b of $('tabs').children) b.onclick = () => selectTab(b.dataset.tab);
    $('recentButton').onclick = recent;
    $('findMember').onsubmit = e => {
        e.preventDefault();
        const query = $('member').value.trim();
        if (query) searchPerson(query);
    };
    load();
})();

