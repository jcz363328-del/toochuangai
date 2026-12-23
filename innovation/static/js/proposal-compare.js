// 列表和委员会共用只读对比表。加载期间保留原有的打分表单。
async function loadProposalComparison(currentBianhao, targetBianhao, { signal, scoring = false } = {}) {
    const { data } = await axios.get('/innovation/api/get_innovation_compare', {
        params: { current_bianhao: currentBianhao, target_bianhao: targetBianhao },
        signal, timeout: 15000
    });
    if (signal?.aborted) return;
    if (!data.success) throw new Error('获取对比数据失败');

    const { current, target } = data.data;
    const modal = document.getElementById('similarCompareModal');
    modal.querySelector('.modal-body').scrollTop = 0;
    modal.querySelector('#proposalCompareTitle').textContent = scoring ? '提案对比' : '相似提案一一对比';
    modal.querySelector('.modal-footer button').textContent = scoring ? '返回打分' : '关闭';
    const headings = modal.querySelectorAll('thead th');
    headings[1].textContent = '当前提案 #' + current.bianhao;
    headings[2].textContent = (scoring ? '对比提案 #' : '相似提案 #') + target.bianhao;
    for (const row of modal.querySelectorAll('tr[data-field]')) {
        const field = row.dataset.field;
        [current, target].forEach((proposal, index) => {
            const cell = row.cells[index + 1];
            const value = proposal[field];
            if (field === 'initiator' && value) cell.innerHTML = proposalPerson(value);
            else cell.textContent = value || '无';
        });
    }
    return modal;
}

async function openSimilarCompare(currentBianhao, targetBianhao) {
    if (!currentBianhao || !targetBianhao) {
        InnovationApp.showMessage('缺少对比编号', 'error');
        return;
    }
    try {
        const modal = await loadProposalComparison(currentBianhao, targetBianhao);
        bootstrap.Modal.getOrCreateInstance(modal).show();
    } catch {
        InnovationApp.showMessage('无法加载对比提案，请稍后重试', 'error');
    }
}

function initCommitteeCompare(modal, currentBianhao) {
    const form = modal.querySelector('.committee-compare-search');
    const input = form.querySelector('input');
    const submitButton = form.querySelector('button[type="submit"]');
    const results = form.querySelector('#committeeCompareResults');
    let timer, request;

    function dismiss() {
        clearTimeout(timer);
        request?.abort();
        results.hidden = true;
        submitButton.setAttribute('aria-expanded', 'false');
    }

    function message(text) {
        const notice = document.createElement('div');
        notice.className = 'compare-notice';
        notice.textContent = text;
        results.replaceChildren(notice);
        results.hidden = false;
        submitButton.setAttribute('aria-expanded', 'true');
    }

    function button(label, className, onClick) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = className;
        item.textContent = label;
        item.addEventListener('click', onClick);
        return item;
    }

    async function compare(number) {
        dismiss();
        request = new AbortController();
        const { signal } = request;
        message('正在加载对比提案…');
        try {
            const comparison = await loadProposalComparison(currentBianhao, number, { signal, scoring: true });
            if (signal.aborted) return;
            dismiss();
            openStackedModal(comparison.id);
            comparison.addEventListener('hidden.bs.modal', () => input.focus({ preventScroll: true }), { once: true });
        } catch (error) {
            if (!signal.aborted) message(error.response?.status === 404
                ? '该提案已不存在，请重新查找' : '无法加载对比提案，请重试');
        }
    }

    function showMatches(items, page, hasMore) {
        results.replaceChildren();
        for (const proposal of items) {
            const item = button('', 'compare-match', () => compare(proposal.bianhao));
            const title = document.createElement('strong');
            title.textContent = '#' + proposal.bianhao + '  ' + (proposal.title || '未命名提案');
            const meta = document.createElement('small');
            meta.textContent = [proposal.initiator, proposal.initiation_time?.slice(0, 10)].filter(Boolean).join(' · ');
            const action = document.createElement('span');
            action.textContent = '对比';
            item.append(title, meta, action);
            results.append(item);
        }
        if (page > 1 || hasMore) {
            const pager = document.createElement('div');
            pager.className = 'compare-pages';
            const prev = button('上一页', '', () => search(page - 1));
            const next = button('下一页', '', () => search(page + 1));
            prev.disabled = page === 1;
            next.disabled = !hasMore;
            pager.append(prev, '第 ' + page + ' 页', next);
            results.append(pager);
        }
        results.scrollTop = 0;
    }

    async function search(page = 1, submit = false) {
        dismiss();
        const query = input.value.trim();
        if (!query || /^[#＃]$/.test(query)) {
            message('请输入提案编号或关键词');
            return;
        }
        const number = query.match(/^[#＃]?\s*([0-9]+)$/)?.[1];
        if (number === String(currentBianhao)) {
            message('这是当前提案，请输入其他编号');
            return;
        }
        request = new AbortController();
        const { signal } = request;
        message('正在查找提案…');
        try {
            const { data } = await axios.get('/innovation/api/search_innovation_compare', {
                params: { current_bianhao: currentBianhao, search: query, page },
                signal, timeout: 15000
            });
            if (signal.aborted) return;
            if (!data.success) throw new Error('查询失败');
            if (!data.data.length) {
                message('未找到其他提案，请换个编号或关键词');
            } else if (submit && number && number === data.data[0].bianhao) {
                compare(number);
            } else {
                showMatches(data.data, page, data.has_more);
            }
        } catch (error) {
            if (!signal.aborted) message(error.response?.status === 403
                ? '仅委员会成员可查找对比提案' : '查找失败，请重试');
        }
    }

    function scheduleSearch(event) {
        dismiss();
        if (!event.isComposing && input.value.trim()) timer = setTimeout(search, 300);
    }
    input.addEventListener('input', scheduleSearch);
    input.addEventListener('compositionend', scheduleSearch);
    input.addEventListener('click', () => {
        if (results.hidden && input.value.trim()) search();
    });
    form.addEventListener('submit', event => {
        event.preventDefault();
        search(1, true);
    });
    form.addEventListener('keydown', event => {
        if (event.isComposing || results.hidden) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            dismiss();
            input.focus();
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            const items = [input, ...results.querySelectorAll('button:enabled')];
            const index = items.indexOf(event.target);
            if (index < 0) return;
            event.preventDefault();
            items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length].focus();
        }
    });
    for (const event of ['pointerdown', 'focusin']) {
        modal.addEventListener(event, e => { if (!form.contains(e.target)) dismiss(); });
    }
    modal.addEventListener('hide.bs.modal', dismiss);
}
