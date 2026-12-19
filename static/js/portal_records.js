'use strict';

/* Additional tabs in the permission portal. Fetch business records only on demand. */
function createPortalRecords({$, node, button, notice, success, api, table, paginate, firstPage}) {
    const lookups = {
        shops: [['operator', '运营', '输入完整运营姓名'], ['shop', '店铺', '输入店铺编号']],
        computers: [['user', '用户名', '输入姓名或部分文字'], ['cnid', 'CNID', '输入计算机登记编号']],
        parameters: [['keyword', '参数', '搜索参数名、参数值或说明']],
    };
    const has = key => Object.hasOwn(lookups, key);
    const by = $('lookupBy'), lookup = $('lookup'), summary = $('recordSummary');
    const dialog = $('recordDialog'), form = $('recordForm'), save = $('recordSave');
    const shopKinds = [[1, '1 · 增删改'], [2, '2 · 阅读']];
    const kindName = kind => shopKinds.find(([n]) => n === kind)?.[1] || String(kind);
    let tab, query, rows, version, requestId = 0, kindFilter, editing;
    const request = body => api('/api/admin/portal_records/' + tab, body);

    function chooseLookup(value = '') {
        const [, , hint] = lookups[tab].find(([key]) => key === by.value);
        lookup.placeholder = hint;
        lookup.inputMode = ['cnid', 'shop'].includes(by.value) ? 'numeric' : 'search';
        lookup.value = value;
        if (by.value === 'operator' || by.value === 'user') lookup.setAttribute('list', 'members');
        else lookup.removeAttribute('list');
    }
    function select(key) {
        ++requestId;
        tab = key;
        rows = null;
        $('recordTools').hidden = !has(tab);
        if (!has(tab)) return;
        $('shopTools').hidden = tab !== 'shops';
        $('shopResults').hidden = true;
        $('computerTools').hidden = tab !== 'computers';
        by.hidden = $('runQuery').hidden = tab === 'parameters';
        $('addParameter').hidden = tab !== 'parameters';
        by.replaceChildren(...lookups[tab].map(([value, label]) => new Option(label, value)));
        chooseLookup();
        search({});
    }
    async function search(criteria, keepResults = false) {
        query = criteria;
        kindFilter = 0;
        firstPage();
        if (!keepResults) $('shopResults').hidden = true;
        await refresh();
    }
    async function refresh() {
        const op = ++requestId;
        rows = null;
        notice('problem');
        $('pages').hidden = true;
        $('allRecords').hidden = !Object.keys(query).length && !(tab === 'parameters' && lookup.value);
        summary.replaceChildren();
        $('content').replaceChildren(node('p', '正在查询…', 'empty'));
        try {
            const result = await request({action: 'list', ...query});
            if (op !== requestId) return;
            rows = result.rows;
            version = result.version;
            render();
        } catch (error) {
            if (op !== requestId) return;
            notice('problem', error.message);
            $('content').replaceChildren(node('p', '未能读取记录，请检查条件后重新查询或刷新。', 'empty'));
        }
    }
    function find(key, value, keepResults = false) {
        by.value = key;
        chooseLookup(value);
        return search({[key]: value}, keepResults);
    }
    by.onchange = () => { chooseLookup(); lookup.focus(); };
    $('recordQuery').onsubmit = event => {
        event.preventDefault();
        if (tab !== 'parameters') search(lookup.value.trim() ? {[by.value]: lookup.value.trim()} : {});
    };
    lookup.oninput = () => {
        if (tab === 'parameters') { firstPage(); render(); }
    };
    $('allRecords').onclick = () => {
        chooseLookup();
        if (tab === 'parameters' && rows) { firstPage(); render(); }
        else search({});
    };
    $('multipleDepartments').onclick = () => { chooseLookup(); search({multiple: true}); };

    function actions(...buttons) {
        const wrap = node('div', undefined, 'row-actions');
        wrap.append(...buttons);
        return wrap;
    }
    function detail(main, sub) {
        const wrap = node('div', undefined, 'record-detail');
        wrap.append(main || '—');
        if (sub) wrap.append(node('small', sub, 'note'));
        return wrap;
    }
    function renderShops() {
        const subject = query.operator ? '运营 · ' + query.operator : query.shop != null ? '店铺 · ' + query.shop : '全部店铺';
        summary.append(node('strong', subject));
        for (const [kind, label] of [[0, '全部'], ...shopKinds]) {
            const count = kind ? rows.filter(r => r.kind === kind).length : rows.length;
            const filter = button(label + ' (' + count + ')', () => {
                kindFilter = kind;
                firstPage();
                render();
            }, 'tag');
            filter.setAttribute('aria-pressed', String(kind === kindFilter));
            summary.append(filter);
        }
        if (query.operator && rows.length) {
            summary.append(button('删除该运营的全部权限', clearShops, 'text danger'));
        }
        const visible = paginate(kindFilter ? rows.filter(r => r.kind === kindFilter) : rows, '没有符合条件的店铺权限');
        if (!visible.length) return;
        table(['店铺', '运营', '权限类型', '操作'], [20, 30, 30, 20], visible.map(r => [
            button(String(r.shop), () => find('shop', String(r.shop)), 'record-link'),
            button(r.operator, () => find('operator', r.operator), 'record-link'),
            node('span', kindName(r.kind), r.kind === 1 ? 'tag blue' : 'tag'),
            button('删除权限', () => editShops(false, r), 'text danger'),
        ]));
    }
    function renderComputers() {
        const subject = query.multiple ? '登记在多个部门的员工' : query.cnid ? 'CNID · ' + query.cnid
            : query.user ? '用户名包含“' + query.user + '”' : '全部计算机';
        summary.append(node('strong', subject + ' · ' + rows.length + ' 条'),
            node('span', '点击计算机名查看最后使用时间', 'note'));
        const visible = paginate(rows, '没有符合条件的计算机登记');
        if (!visible.length) return;
        table(['计算机名 / CNID', '用户名', '部门', 'C 盘序列号', '邮箱 / 备注', '是否离职', '操作'],
            [19, 10, 12, 13, 23, 9, 14], visible.map(r => [
                detail(button(r.computer || '查看使用时间', () => lastUsed(r), 'record-link'), 'CNID ' + r.id),
                r.user || '—', r.department || '—', r.serial || '—', detail(r.email, r.note),
                r.left === 'Y' ? '是' : r.left === 'N' ? '否' : '—',
                actions(button('编辑', () => editComputer(r)), button('删除', () => remove(r), 'text danger')),
            ]));
    }
    function renderParameters() {
        const q = lookup.value.trim().toLowerCase();
        const filtered = q ? rows.filter(r => [r.name, r.value, r.note].some(v => v?.toLowerCase().includes(q))) : rows;
        $('allRecords').hidden = !q;
        summary.append(node('strong', '共 ' + filtered.length + ' 个参数'), node('span', '点击参数名可修改参数值和说明', 'note'));
        const visible = paginate(filtered, '没有符合条件的参数');
        if (!visible.length) return;
        table(['参数名 / ID', '参数值', '说明', '操作'], [27, 31, 28, 14], visible.map(r => [
            detail(button(r.name, () => editParameter(r), 'record-link'), 'ID ' + r.id),
            node('span', r.value || '—', 'record-value'), node('span', r.note || '—', 'record-value'),
            actions(button('编辑', () => editParameter(r)), button('删除', () => remove(r), 'text danger')),
        ]));
    }
    function render() {
        if (!rows) return;
        summary.replaceChildren();
        if (tab === 'shops') renderShops();
        else if (tab === 'computers') renderComputers();
        else renderParameters();
    }

    function field(name, label, value, {limit, choices, multiline, required, placeholder, members} = {}) {
        const wrap = node('label', label);
        const el = node(choices ? 'select' : multiline ? 'textarea' : 'input', undefined, 'picker-input');
        el.name = name;
        el.required = !!required;
        if (limit) el.maxLength = limit;
        if (choices) el.append(...choices.map(([key, title]) => new Option(title, key)));
        if (placeholder) el.placeholder = placeholder;
        if (members) el.setAttribute('list', 'members');
        if (multiline) el.rows = multiline;
        el.value = value ?? '';
        wrap.append(el);
        return wrap;
    }
    function edit({title, hint, fields = [], payload, label = '保存', dangerous = false}) {
        editing = payload;
        $('recordTitle').textContent = title;
        notice('recordError');
        notice('recordHint', hint);
        $('recordFields').replaceChildren(...fields);
        $('departmentConfirm').hidden = true;
        $('allowDepartment').checked = false;
        $('allowDepartment').required = false;
        save.hidden = !payload;
        save.textContent = label;
        save.classList.toggle('destructive', dangerous);
        $('recordCancel').textContent = payload ? '取消' : '关闭';
        dialog.showModal();
        form.querySelector('.record-body').scrollTop = 0;
        form.querySelector('input:not([type=checkbox]),textarea')?.focus();
    }
    function editShops(adding, row) {
        const duplicateCount = row && rows.filter(r =>
            r.operator === row.operator && r.shop === row.shop && r.kind === row.kind).length;
        const common = {action: adding ? 'add' : 'delete'};
        if (row) {
            edit({title: '删除店铺权限', dangerous: true, label: '确认删除',
                hint: '将删除 ' + row.operator + ' 在店铺 ' + row.shop + ' 的“' + kindName(row.kind)
                    + '”权限，共 ' + duplicateCount + ' 条记录。',
                payload: {...common, operator: row.operator, shops: String(row.shop), kind: row.kind}});
            return;
        }
        edit({title: adding ? '添加店铺权限' : '批量删除店铺权限', dangerous: !adding,
            label: adding ? '确认添加' : '确认删除', payload: common,
            hint: adding ? '可同时添加多个店铺，已存在的权限会跳过。' : '将删除下列店铺中该运营的指定类型权限，包括重复记录。',
            fields: [
                field('operator', '运营', query.operator, {required: true, members: true, limit: 5}),
                field('shops', '店铺编号', query.shop, {required: true, multiline: 2, placeholder: '多个编号用逗号分隔，如 2,26,59'}),
                field('kind', '权限类型', kindFilter || '', {choices: [['', '请选择类型'], ...shopKinds], required: true}),
            ]});
    }
    $('grantShops').onclick = () => editShops(true);
    $('revokeShops').onclick = () => editShops(false);
    function clearShops() {
        edit({title: '删除该运营的全部权限', dangerous: true, label: '确认清空',
            hint: '将删除 ' + query.operator + ' 在所有店铺的两类权限，共 ' + rows.length + ' 条记录。此操作无法撤销。',
            fields: [field('confirm', '请再次输入运营姓名', '', {required: true, limit: 5})],
            payload: {action: 'clear', operator: query.operator, version}});
    }
    async function lastUsed(row) {
        edit({title: row.computer + ' · 最后使用时间', hint: '正在查询使用记录…'});
        const op = ++requestId;
        try {
            const result = await request({action: 'last_used', id: row.id});
            if (op === requestId) notice('recordHint', result.last_used || '暂无使用记录');
        } catch (error) {
            if (op === requestId) notice('recordHint', error.message);
        }
    }
    const userField = (value, required) => field('user', '用户名', value, {limit: 50, members: true, required});
    const departmentField = (value, required) => field('department', '部门', value, {limit: 12, required});
    function editComputer(row) {
        let serial = row.serial || '';
        if (serial && !/^c/i.test(serial)) serial = 'C' + serial;
        edit({title: '编辑计算机 · CNID ' + row.id, payload: {action: 'update', id: row.id, version: row.version},
            fields: [
                field('computer', '计算机名', row.computer, {limit: 50, required: true}),
                userField(row.user), departmentField(row.department),
                field('serial', 'C 盘序列号', serial, {limit: 20}),
                field('email', '邮箱', row.email, {limit: 100}),
                field('note', '备注', row.note, {limit: 500, multiline: 3}),
            ]});
    }
    $('addVirtual').onclick = () => edit({
        title: '新增虚拟电脑', label: '确认新增', payload: {action: 'virtual'},
        hint: '计算机名与用户名相同。已有登记的用户不能重复新增，请核对离职状态。',
        fields: [userField(query.user, true), departmentField('', true),
            field('left', '是否离职', 'Y', {choices: [['Y', '是 · 已离职'], ['N', '否 · 在职']]})],
    });
    function editParameter(row) {
        edit({title: row ? '编辑参数 · ID ' + row.id : '新增参数',
            payload: row ? {action: 'update', id: row.id, version: row.version} : {action: 'add'},
            hint: row?.name, fields: [
                ...(row ? [] : [field('name', '参数名', '', {required: true, limit: 100})]),
                field('value', '参数值', row?.value, {multiline: 4}),
                field('note', '说明', row?.note, {multiline: 3, limit: 500}),
            ]});
    }
    $('addParameter').onclick = () => editParameter();
    function remove(row) {
        const computer = tab === 'computers';
        const subject = computer ? 'CNID ' + row.id + ' · ' + row.computer + '（' + (row.user || '未登记用户') + '）'
            : 'ID ' + row.id + ' · ' + row.name;
        edit({title: computer ? '删除计算机登记' : '删除参数', label: '确认删除', dangerous: true,
            hint: '确认删除 ' + subject + '？此操作无法撤销。', payload: {action: 'delete', id: row.id, version: row.version}});
    }
    function afterSave(body, result) {
        if (tab === 'shops') {
            if (body.action === 'clear') {
                success('已删除 ' + result.deleted + ' 条店铺权限');
                search(query);
            } else {
                const details = $('shopResults');
                details.hidden = false;
                details.open = true;
                details.querySelector('summary').textContent = body.operator + ' · ' + kindName(Number(body.kind))
                    + ' · 共 ' + result.results.length + ' 家店铺，变更 ' + result.changed + ' 家';
                details.querySelector('div').replaceChildren(...result.results.map(item =>
                    node('span', '店铺 ' + item.shop + ' · ' + item.result, 'tag')));
                find('operator', body.operator.trim(), true);
            }
        } else if (tab === 'computers' && body.action !== 'delete') {
            success((body.action === 'virtual' ? '虚拟电脑已新增' : '登记已更新') + ' · CNID ' + result.id);
            find('cnid', String(result.id));
        } else {
            success(body.action === 'delete' ? '已删除' : '参数已保存');
            if (body.name) { chooseLookup(body.name.trim()); firstPage(); }
            refresh();
        }
    }
    $('recordClose').onclick = $('recordCancel').onclick = () => dialog.close();
    dialog.oncancel = event => { if (save.disabled) event.preventDefault(); };
    dialog.onclose = () => {
        if (dialog.open) return;
        if (!editing) ++requestId;
        $('recordFields').replaceChildren();
        editing = null;
    };
    form.oninput = event => {
        if (event.target.name === 'department') {
            $('departmentConfirm').hidden = true;
            $('allowDepartment').required = $('allowDepartment').checked = false;
        }
    };
    form.onsubmit = async event => {
        event.preventDefault();
        if (save.disabled || !editing) return;
        notice('recordError');
        const body = {...editing, ...Object.fromEntries(new FormData(form))};
        if ($('allowDepartment').checked) body.confirm_department = body.department.trim();
        const caption = save.textContent;
        save.textContent = '正在提交…';
        $('recordClose').disabled = $('recordCancel').disabled = save.disabled = true;
        form.querySelector('.record-body').inert = true;
        try {
            const result = await request(body);
            if (result.confirm_department) {
                $('departmentConfirm').hidden = false;
                $('allowDepartment').required = true;
                $('departmentConfirm').querySelector('span').textContent =
                    '“' + result.confirm_department + '”尚无登记记录，确认使用此部门。';
                return;
            }
            dialog.close();
            afterSave(body, result);
        } catch (error) {
            notice('recordError', error.message);
        } finally {
            $('recordClose').disabled = $('recordCancel').disabled = save.disabled = false;
            save.textContent = caption;
            form.querySelector('.record-body').inert = false;
        }
    };
    return {has, select, render, refresh};
}
