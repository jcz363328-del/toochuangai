'use strict';

/* Additional tabs in the permission portal. Fetch business records only on demand. */
function createPortalRecords({$, node, button, notice, success, api, table, paginate, firstPage, picker, status}) {
    const lookups = {
        shops: [['operator', '运营', '输入完整运营姓名'], ['shop', '店铺', '输入店铺编号']],
        arrivals: [['shop', '店铺', '输入店铺代号'], ['name', '接收人', '输入接收人完整姓名']],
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
        if (['operator', 'user', 'name'].includes(by.value)) lookup.setAttribute('list', 'members');
        else lookup.removeAttribute('list');
    }
    function select(key) {
        ++requestId;
        tab = key;
        rows = null;
        $('recordTools').hidden = !has(tab);
        if (!has(tab)) return;
        $('shopTools').hidden = tab !== 'shops';
        $('addArrival').hidden = tab !== 'arrivals';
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
            button('删除权限', () => revokeShops(r), 'text danger'),
        ]));
    }
    function renderArrivals() {
        const subject = query.name ? '接收人 · ' + query.name : query.shop != null ? '店铺 · ' + query.shop : '全部店铺';
        summary.append(node('strong', subject + ' · ' + rows.length + ' 条'),
            node('span', '仅管理到货通知，不影响店铺的阅读或增删改权限。', 'note'));
        const visible = paginate(rows, '没有符合条件的到货通知权限');
        if (!visible.length) return;
        table(['店铺', '接收人', '状态', '操作'], [20, 35, 25, 20], visible.map(r => [
            button(String(r.shop), () => find('shop', String(r.shop)), 'record-link'),
            button(r.name, () => find('name', r.name), 'record-link'),
            status(r.enabled),
            button('修改权限', () => editArrival(r)),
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
        else if (tab === 'arrivals') renderArrivals();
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
        if (!dialog.open) dialog.showModal();
        form.querySelector('.record-body').scrollTop = 0;
        form.querySelector('input:not([type=checkbox]),textarea')?.focus();
    }
    function shopNumbers(value = query.shop) {
        return field('shops', '店铺编号', value, {required: true, multiline: 2,
            placeholder: '多个编号用空格、逗号或换行分隔，如 2 26 59'});
    }
    function shopKindField(selected = [String(kindFilter)]) {
        const kinds = node('fieldset');
        const choices = node('div', undefined, 'segments');
        for (const [kind, label] of shopKinds) {
            const option = node('label'), input = node('input');
            input.type = 'checkbox';
            input.name = 'kinds';
            input.value = kind;
            input.checked = selected.includes(input.value);
            option.append(input, label);
            choices.append(option);
        }
        kinds.append(node('legend', '权限类型（可多选）'), choices);
        return kinds;
    }
    $('grantShops').onclick = () => {
        const section = node('section');
        const names = new Set(Array.from($('members').options, option => option.value));
        if (query.operator) names.add(query.operator);
        const operators = picker(section, '运营', names, query.operator ? [query.operator] : [], {customLimit: 5});
        edit({title: '添加店铺权限', label: '确认添加', payload: {action: 'add', operators},
            hint: '可多选运营。所选权限适用于每位运营和每家店铺，已有权限会跳过。',
            fields: [section, shopNumbers(), shopKindField()]});
    };
    let departmentPaths;
    $('grantShopDepartments').onclick = async () => {
        const loading = node('p', '正在读取飞书部门…');
        edit({title: '按部门授权', fields: [loading]});
        try {
            const result = await request({action: 'departments'});
            if (!dialog.open || !loading.isConnected) return;
            departmentPaths = new Map(result.departments.map(entry => [entry.id, entry.path]));
            editDepartmentGrant();
        } catch (error) {
            if (loading.isConnected) loading.textContent = error.message;
        }
    };
    function editDepartmentGrant(draft = {}) {
        const section = node('section'), scope = node('div', undefined, 'department-scope');
        const departments = picker(section, '部门', [...departmentPaths.keys()], draft.departments || [],
            {display: id => departmentPaths.get(id)});
        const children = node('label', undefined, 'option'), check = node('input');
        check.type = 'checkbox';
        check.name = 'include_children';
        check.checked = !!draft.include_children;
        children.append(check, '包含子部门');
        scope.append(section, children);
        edit({title: '按部门授权', label: '预览授权', payload: {action: 'preview_departments', departments},
            hint: '可多选部门，默认只含直属在职成员。新加入的成员需另行授权。',
            fields: [scope, shopNumbers(draft.shops), shopKindField(draft.kinds)]});
    }
    function previewDepartmentGrant(body, result) {
        const {paths, operators, excluded, shops, kinds, version} = result;
        function group(title, values) {
            const section = node('section', undefined, 'grant-preview');
            const tags = node('div', undefined, 'tags');
            for (const value of values) tags.append(node('span', value, 'tag'));
            section.append(node('b', title), tags);
            return section;
        }
        const fields = [
            group('授权部门（' + paths.length + '）', paths),
            group('店铺编号（' + shops.length + '）', shops),
            group('权限类型', kinds.map(kindName)),
            group('授权成员（' + operators.length + ' 人）', operators),
        ];
        if (excluded.length) {
            const skipped = group('已排除，不会授权', excluded);
            skipped.classList.add('excluded');
            fields.push(skipped);
        }
        fields.push(button('返回修改', () => editDepartmentGrant(body), 'text'));
        edit({title: '确认部门授权', label: '确认授权', fields,
            hint: '将为 ' + operators.length + ' 人开通 ' + shops.length + ' 家店铺的 ' + kinds.length
                + ' 种权限。店铺权限按姓名保存，已有权限会跳过。',
            payload: {...body, action: 'add_departments', version}});
    }
    function revokeShops(row) {
        if (row) {
            const duplicateCount = rows.filter(r =>
                r.operator === row.operator && r.shop === row.shop && r.kind === row.kind).length;
            edit({title: '删除店铺权限', dangerous: true, label: '确认删除',
                hint: '将删除 ' + row.operator + ' 在店铺 ' + row.shop + ' 的“' + kindName(row.kind)
                    + '”权限，共 ' + duplicateCount + ' 条记录。',
                payload: {action: 'delete', operator: row.operator, shops: String(row.shop), kind: row.kind}});
            return;
        }
        edit({title: '批量删除店铺权限', dangerous: true, label: '确认删除', payload: {action: 'delete'},
            hint: '将删除下列店铺中该运营的指定类型权限，包括重复记录。',
            fields: [
                field('operator', '运营', query.operator, {required: true, members: true, limit: 5}),
                shopNumbers(),
                field('kind', '权限类型', kindFilter || '', {choices: [['', '请选择类型'], ...shopKinds], required: true}),
            ]});
    }
    $('revokeShops').onclick = () => revokeShops();
    function clearShops() {
        edit({title: '删除该运营的全部权限', dangerous: true, label: '确认清空',
            hint: '将删除 ' + query.operator + ' 在所有店铺的两类权限，共 ' + rows.length + ' 条记录。此操作无法撤销。',
            fields: [field('confirm', '请再次输入运营姓名', '', {required: true, limit: 5})],
            payload: {action: 'clear', operator: query.operator, version}});
    }
    function editArrival(row) {
        const shop = field('shop', '店铺代号', row?.shop ?? query.shop, {required: true, limit: 10});
        shop.querySelector('input').inputMode = 'numeric';
        const fields = [shop, field('name', '接收人姓名', row?.name ?? query.name,
            {required: true, limit: 50, members: true, placeholder: '选择成员或输入完整姓名'})];
        if (row) {
            fields.push(field('enabled', '通知状态', row.enabled ? '1' : '0',
                {choices: [['1', '启用'], ['0', '停用']]}));
        }
        edit({title: row ? '修改到货通知权限' : '添加到货通知权限', fields,
            hint: row ? '修改店铺或接收人会替换原记录。停用后可随时重新启用。'
                : '保存后启用该店铺的到货通知。已有权限不会重复添加，已停用的权限会重新启用。',
            payload: row ? {action: 'update', original_shop: row.shop, original_name: row.name, version: row.version}
                : {action: 'add'}});
    }
    $('addArrival').onclick = () => editArrival();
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
    function showShopResults(body, result) {
        const details = $('shopResults');
        const title = details.querySelector('summary'), items = details.querySelector('div');
        details.hidden = false;
        details.open = true;
        items.replaceChildren();
        if (body.action === 'delete') {
            title.textContent = body.operator + ' · ' + kindName(Number(body.kind))
                + ' · 共 ' + result.results.length + ' 家店铺，变更 ' + result.changed + ' 家';
            for (const item of result.results) items.append(node('span', '店铺 ' + item.shop + ' · ' + item.result, 'tag'));
            return find('operator', body.operator.trim(), true);
        }
        const skipped = result.groups.length * result.shop_count - result.changed;
        const operators = [...new Set(result.groups.map(group => group.operator))];
        const audience = body.action === 'add_departments'
            ? '部门授权 · ' + operators.length + ' 位成员' : operators.length + ' 位运营';
        title.textContent = audience + ' · ' + result.shop_count + ' 家店铺 · '
            + body.kinds.length + ' 种权限，已添加 ' + result.changed + ' 条，已存在 ' + skipped + ' 条';
        for (const group of result.groups) {
            const subject = group.operator + ' · ' + kindName(group.kind);
            for (const [shops, status] of [[group.added, '已添加'], [group.existing, '已存在']]) {
                if (shops.length) items.append(node('span', subject + ' · ' + status + ' · 店铺 ' + shops.join('、'), 'tag'));
            }
        }
        if (operators.length === 1) return find('operator', operators[0], true);
        chooseLookup();
        return search({}, true);
    }
    function afterSave(body, result) {
        if (tab === 'shops') {
            if (body.action === 'clear') {
                success('已删除 ' + result.deleted + ' 条店铺权限');
                search(query);
            } else {
                showShopResults(body, result);
            }
        } else if (tab === 'arrivals') {
            success(body.action === 'update' ? '到货通知权限已更新'
                : result.changed ? '已启用到货通知' : '该接收人已启用到货通知，无需重复添加');
            if (query.name === result.name) refresh();
            else find('shop', String(result.shop));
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
        const fields = new FormData(form);
        const body = {...editing, ...Object.fromEntries(fields)};
        if (tab === 'arrivals' && body.action === 'update') body.enabled = body.enabled === '1';
        if (tab === 'shops' && ['add', 'preview_departments'].includes(body.action)) {
            if (body.action === 'preview_departments') {
                body.departments = [...editing.departments];
                body.include_children = fields.has('include_children');
                if (!body.departments.length) return notice('recordError', '请至少选择一个部门。');
            } else {
                body.operators = [...editing.operators];
                if (!body.operators.length) return notice('recordError', '请至少选择一位运营。');
            }
            body.kinds = fields.getAll('kinds');
            if (!body.kinds.length) return notice('recordError', '请至少选择一种权限类型。');
        }
        if ($('allowDepartment').checked) body.confirm_department = body.department.trim();
        const caption = save.textContent, submitted = editing;
        save.textContent = body.action === 'preview_departments' ? '正在读取成员…' : '正在提交…';
        $('recordClose').disabled = $('recordCancel').disabled = save.disabled = true;
        form.querySelector('.record-body').inert = true;
        try {
            const result = await request(body);
            if (body.action === 'preview_departments') {
                previewDepartmentGrant(body, result);
                return;
            }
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
            if (editing === submitted) save.textContent = caption;
            form.querySelector('.record-body').inert = false;
        }
    };
    return {has, select, render, refresh};
}
