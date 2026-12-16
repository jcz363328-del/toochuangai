(() => {
    'use strict';
    const el = id => document.getElementById('mcf' + id);
    const api = '/api/tk_customer_service/mcf';
    const dialog = el('Dialog');
    const valid = row => ['import', 'append', 'replace'].includes(row.status);
    const issue = row => !valid(row) && row.status !== 'duplicate';
    const node = (tag, text, cls = '') => {
        const elem = document.createElement(tag);
        elem.textContent = text ?? '';
        elem.className = cls;
        return elem;
    };
    const message = (text, cls = '') => {
        el('Message').className = cls;
        el('Message').textContent = text;
    };
    let queue = [], shops = [], files = [], token = '', page = 0, screen = '', busy = false;
    let lastBatch;
    const size = 100;

    async function request(path, body, download = false) {
        const response = await fetch(api + path, body ? {method:'POST', body} : {});
        if (path === '/shops' && response.status === 404) {
            throw new Error('当前服务未加载导入接口（404），请在主站更新后重试。');
        }
        if (response.ok && download && response.headers.get('Content-Disposition')) {
            const link = node('a');
            link.href = URL.createObjectURL(await response.blob());
            link.download = 'MCF导入异常.xlsx';
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 10000);
            return;
        }
        const data = await response.json().catch(() => null);
        if (!response.ok || !data?.success) throw new Error(data?.message || '请求失败，请检查登录状态后重试');
        return data;
    }

    async function run(label, action) {
        if (busy) return;
        busy = true;
        dialog.setAttribute('aria-busy', 'true');
        for (const section of dialog.children) section.inert = true;
        message(label);
        try {
            await action();
            if (el('Message').textContent === label) message('');
        } catch (error) {
            message(error.message || '操作失败，请稍后重试', 'mcf-error');
        } finally {
            busy = false;
            for (const section of dialog.children) section.inert = false;
            dialog.removeAttribute('aria-busy');
        }
    }

    function show(next) {
        screen = next;
        el('Title').textContent = ({
            setup:'批量导入跟踪号', preview:'核对文件与店铺', history:'导入记录',
            detail:'导入明细', done:'导入完成'
        })[next];
        el('Setup').hidden = next !== 'setup';
        el('Results').hidden = !['preview', 'detail', 'done'].includes(next);
        el('Records').hidden = next !== 'history';
        el('Back').hidden = !['preview', 'detail'].includes(next);
        el('Back').textContent = next === 'detail' ? '返回记录' : '返回修改';
        el('Cancel').textContent = ['setup', 'preview'].includes(next) ? '取消' : '关闭';
        el('Go').hidden = !['setup', 'preview'].includes(next);
        el('Go').disabled = false;
        el('Go').textContent = '解析并预览';
        dialog.querySelector('.mcf-body').scrollTop = 0;
        message('');
        if (!dialog.open) dialog.showModal();
    }

    function renderQueue() {
        el('Queue').replaceChildren();
        queue.forEach((entry, i) => {
            const group = node('div', '', 'mcf-file');
            const name = node('span', (i + 1) + '. ' + entry.file.name);
            const selected = node('small');
            name.append(selected);
            const input = node('input');
            input.setAttribute('list', 'mcfShopList');
            input.setAttribute('aria-label', '文件 ' + (i + 1) + ' 的店铺');
            input.autocomplete = 'off';
            input.disabled = shops.length === 0;
            input.placeholder = '搜索店号或店名，必选';
            input.value = entry.shop;
            const update = () => {
                const value = input.value.trim();
                const shop = shops.find(s => s.id === value);
                entry.shop = value;
                selected.textContent = shop ? '店铺 ' + shop.id + '  ' + shop.name
                    : !shops.length ? '请先重新加载店铺' : value ? '请从列表中选择有效店铺' : '尚未指定店铺';
                selected.className = shop ? 'mcf-ok' : 'mcf-warn';
                el('Go').disabled = !queue.every(item => shops.some(s => s.id === item.shop));
            };
            input.oninput = update;
            update();
            const remove = node('button', '移除', 'mcf-link');
            remove.onclick = () => { queue.splice(i, 1); renderQueue(); message(''); };
            group.append(name, input, remove);
            el('Queue').append(group);
        });
        if (!queue.length) el('Go').disabled = true;
    }

    function addFiles(list) {
        const added = Array.from(list);
        message('');
        if (queue.length + added.length > 20 || added.some(f => !/\.xlsx$/i.test(f.name))) {
            return message('单次最多 20 个文件，请选择 .xlsx 格式。', 'mcf-error');
        }
        for (const file of added) queue.push({file, shop:''});
        renderQueue();
    }

    function payload() {
        const data = new FormData();
        for (const entry of queue) {
            data.append('files', entry.file);
            data.append('shops', entry.shop);
        }
        data.append('mode', el('Mode').value);
        data.append('syncTime', el('Sync').checked ? '1' : '0');
        data.append('token', token);
        return data;
    }

    function renderRows() {
        const filter = el('Status').value;
        const selected = el('FileFilter').value;
        const matches = [];
        files.forEach((file, i) => {
            if (selected !== 'all' && Number(selected) !== i) return;
            for (const row of file.rows) {
                if (filter === 'all' || (filter === 'valid' && valid(row)) ||
                    (filter === 'issue' && issue(row)) || row.status === filter) matches.push({file, row});
            }
        });
        const body = el('Rows');
        body.replaceChildren();
        for (const {file, row} of matches.slice(page * size, (page + 1) * size)) {
            const tr = node('tr');
            const name = node('td', file.name);
            name.append(node('small', '第 ' + row.line + ' 行' + (row.seller ? ' · ' + row.seller : '')));
            const label = screen !== 'preview' && valid(row) ? (file.undone ? '已撤销' : '已导入') : row.reason;
            const result = node('td', label, issue(row) ? 'mcf-error' : row.status === 'replace' ? 'mcf-warn' : valid(row) ? 'mcf-ok' : 'mcf-muted');
            if (row.warning) result.append(node('small', row.warning, 'mcf-warn'));
            tr.append(name, node('td', file.shop), node('td', row.order || '—'),
                node('td', row.old || '—'), node('td', row.tracking || '—'), node('td', row.shipped || '—'), result);
            body.append(tr);
        }
        el('PageInfo').textContent = matches.length ? '共 ' + matches.length + ' 条，第 ' + (page + 1) + ' / ' + Math.ceil(matches.length / size) + ' 页' : '该筛选条件下没有记录';
        el('Prev').disabled = page === 0;
        el('Next').disabled = (page + 1) * size >= matches.length;
    }

    function results(data, next) {
        files = data.files;
        token = data.token || '';
        show(next);
        const rows = files.flatMap(f => f.rows);
        const count = rows.filter(valid).length;
        const problems = rows.filter(issue).length;
        const summary = el('Summary');
        summary.replaceChildren();
        const action = next === 'preview' ? '可导入' : files[0].undone ? '已撤销' : '已导入';
        const stats = [['文件', files.length], ['总行数', rows.length], [action, count, 'mcf-ok'],
            ['重复跳过', rows.length-count-problems], ['异常与冲突', problems, 'mcf-error']];
        for (const [key, value, cls] of stats) {
            const stat = node('span', key);
            stat.append(node('b', value, cls));
            summary.append(stat);
        }
        el('Status').options[1].text = action;
        el('FileFilter').replaceChildren(new Option('全部文件', 'all'));
        files.forEach((file, i) => {
            const info = file.rows.filter(valid).length + '/' + file.rows.length;
            el('FileFilter').add(new Option('店铺 ' + file.shop + ' · ' + info + ' · ' + file.name, i));
        });
        el('Status').value = 'all';
        el('Download').hidden = !problems;
        el('Go').disabled = !count;
        el('Go').textContent = '确认导入 ' + count + ' 条';
        page = 0;
        renderRows();
        if (next === 'preview') {
            const changed = rows.filter(r => r.status === 'replace').length;
            const notice = files.map(f => '店铺 ' + f.shop + '（' + f.name + '）可导入 ' + f.imported + '/' + f.total).join('，');
            message(notice + (changed ? '。其中 ' + changed + ' 条将替换原有物流，请仔细核对。' : ''), changed ? 'mcf-warn' : '');
        } else if (next === 'done') {
            message('已按文件保存批次，可在导入记录中查看或撤销。客服列表保留原有筛选条件。', 'mcf-ok');
        } else if (files[0].undone) message('已于 ' + files[0].undone + ' 撤销该批次。', 'mcf-warn');
    }

    async function history(more = false) {
        if (!more) {
            show('history');
            el('HistoryRows').replaceChildren();
            el('More').hidden = true;
        }
        const data = await request('/batches' + (more ? '?before=' + lastBatch : ''));
        for (const item of data.batches) {
            const tr = node('tr');
            const batch = node('td', '#' + item.batch);
            batch.append(node('small', item.date));
            tr.append(batch);
            for (const value of [item.name, item.shop, item.actor, item.total, item.imported, item.skipped, item.errors])
                tr.append(node('td', value));
            const actions = node('td');
            const path = '/batches/' + item.batch;
            const view = node('button', '查看', 'mcf-link');
            view.onclick = () => run('加载明细…', async () => results(await request(path), 'detail'));
            actions.append(view);
            if (item.undone) actions.append(node('small', '已撤销'));
            if (item.canUndo) {
                const undo = node('button', '撤销', 'mcf-link mcf-error');
                undo.onclick = () => {
                    if (!confirm('确认撤销店铺 ' + item.shop + ' 的批次 #' + item.batch + '？仅撤销该文件的物流变更。')) return;
                    run('正在撤销…', async () => {
                        const resp = await fetch(api + path + '/undo', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
                        const data = await resp.json();
                        if (!data.success) throw new Error(data.message || '撤销失败');
                        await history();
                        message('已撤销批次 #' + item.batch, 'mcf-ok');
                        loadData(currentPage);
                    });
                };
                actions.append(undo);
            }
            tr.append(actions);
            el('HistoryRows').append(tr);
            lastBatch = item.batch;
        }
        el('More').hidden = !data.more;
        if (!data.batches.length && !more) message('暂无导入记录。');
    }

    async function loadShopOptions() {
        el('ShopError').hidden = true;
        try {
            const names = new Map();
            for (const shop of (await request('/shops')).shops) {
                const id = String(shop.id).trim();
                const group = names.get(id) || [];
                if (shop.name) group.push(shop.name);
                names.set(id, group);
            }
            if (!names.size) throw new Error('当前没有可用的客服店铺。');
            shops = Array.from(names, ([id, group]) => ({id, name:group.join(' / ')}));
            el('ShopList').replaceChildren(...shops.map(s => new Option(s.name, s.id)));
        } catch (error) {
            shops = [];
            el('ShopProblem').textContent = '店铺列表加载失败。' +
                (error instanceof TypeError ? '请检查网络后重试。' : error.message);
            el('ShopError').hidden = false;
        }
        renderQueue();
    }
    el('RetryShops').onclick = () => run('加载店铺…', loadShopOptions);
    el('Open').onclick = () => {
        queue = [];
        shops = [];
        el('ShopList').replaceChildren();
        el('Mode').value = 'skip';
        el('Sync').checked = true;
        el('Mode').onchange();
        show('setup');
        renderQueue();
        run('加载店铺…', loadShopOptions);
    };
    el('Mode').onchange = () => {
        const replace = el('Mode').value === 'replace';
        el('Hint').className = replace ? 'mcf-warn' : 'mcf-muted';
        el('Hint').textContent = replace ? '替换会隐藏订单现有的全部跟踪号。请确保文件包含该订单的所有包裹。'
            : '按店铺和发样订单号精确匹配，不受列表日期限制。重复的跟踪号会自动跳过。';
    };
    el('History').onclick = () => run('正在加载…', () => history());
    el('More').onclick = () => run('加载更早记录…', () => history(true));
    el('Drop').onclick = () => el('Files').click();
    el('Files').onchange = () => { addFiles(el('Files').files); el('Files').value = ''; };
    el('Drop').ondragover = e => { e.preventDefault(); el('Drop').classList.add('dragging'); };
    el('Drop').ondragleave = () => el('Drop').classList.remove('dragging');
    el('Drop').ondrop = e => {
        e.preventDefault();
        el('Drop').classList.remove('dragging');
        addFiles(e.dataTransfer.files);
    };
    el('Status').onchange = el('FileFilter').onchange = () => { page = 0; renderRows(); };
    el('Prev').onclick = () => { page--; renderRows(); };
    el('Next').onclick = () => { page++; renderRows(); };
    el('Download').onclick = () => run('生成异常明细…', async () => {
        if (screen === 'preview' || screen === 'done') {
            const body = new Blob([JSON.stringify({files, token, mode:el('Mode').value, syncTime:el('Sync').checked})], {type:'application/json'});
            await request('/errors', body, true);
        } else {
            await request('/batches/' + files[0].batch + '?errors=1', null, true);
        }
    });
    el('Back').onclick = () => {
        if (screen === 'detail') return show('history');
        token = '';
        show('setup');
        renderQueue();
    };
    el('Close').onclick = el('Cancel').onclick = () => dialog.close();
    dialog.oncancel = e => { if (busy) e.preventDefault(); };
    dialog.onclose = () => { queue = []; files = []; token = ''; };
    el('Go').onclick = () => {
        const commit = screen === 'preview';
        if (commit && files.some(f => f.rows.some(r => r.status === 'replace')) &&
            !confirm('将按预览替换已有跟踪号，未列入文件的原包裹将被隐藏。确定继续吗？')) return;
        run(commit ? '正在校验并保存…' : '正在解析并匹配订单…', async () => {
            const data = await request(commit ? '/confirm' : '/preview', payload());
            results(data, commit ? 'done' : 'preview');
            if (commit) loadData(currentPage);
        });
    };
})();
