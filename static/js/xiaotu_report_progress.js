// Shared by the submission receipt and the history list. Only poll active jobs.
window.ReportProgress = (() => {
    const stages = {
        ocr: '正在识别图片',
        analyzing: 'AI 正在生成评价',
        notifying: '评价已生成，正在发送飞书通知',
        sent: '评价已生成，飞书通知已发送',
        notify_failed: '评价已生成，飞书通知未全部发出',
        delivery_unknown: '评价已生成，通知结果待核实',
        analysis_failed: '报告已保存，AI 评价生成失败',
        recalling: '正在撤回通知',
        recalled: '已撤回，等待修改',
        superseded: '报告已更新'
    };
    const active = new Set(['ocr', 'analyzing', 'notifying', 'recalling']);
    const receipts = new Map();
    let timer, generation = 0;
    async function query(params) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch('/api/xiaotu/report_submission_status', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(params), signal: controller.signal
            });
            const data = await response.json();
            if (!response.ok || !data.success) throw new Error(data.message || '进度暂时不可用');
            return data.data;
        } finally {
            clearTimeout(timeout);
        }
    }
    function paint(node, receipt) {
        if (!receipt) return;
        const { stage, delayed } = receipt;
        const label = stages[stage] || '报告已保存';
        const previous = node.dataset.stage;
        node.dataset.stage = stage;
        node.hidden = false;
        node.dataset.state = stage === 'sent' ? 'done'
            : (!delayed && active.has(stage) ? 'busy' : 'notice');
        node.textContent = delayed ? '处理时间较长，请稍后核实进度' : label;
        if (stage === 'notify_failed' || delayed || stage === 'delivery_unknown') {
            const retry = document.createElement('button');
            retry.type = 'button';
            retry.textContent = stage === 'notify_failed' ? '重试失败通知' : '刷新进度';
            retry.onclick = async () => {
                retry.disabled = true;
                try {
                    const [next] = await query({
                        request_id: receipt.request_id, retry: stage === 'notify_failed'
                    });
                    if (next) receipts.set(next.report_id, next);
                    watch();
                } catch (error) {
                    retry.textContent = '刷新进度';
                    retry.disabled = false;
                    retry.onclick = () => watch();
                    node.firstChild.textContent = '暂时无法确认发送结果';
                }
            };
            node.append(retry);
        }
        if (previous && previous !== stage && !active.has(stage)) {
            node.dispatchEvent(new CustomEvent('report-stage-complete', { bubbles: true, detail: receipt }));
        }
    }
    function render() {
        document.querySelectorAll('[data-report-progress]').forEach(node => {
            paint(node, receipts.get(node.dataset.reportProgress));
        });
    }
    function watch(initial) {
        const version = ++generation;
        clearTimeout(timer);
        if (initial) receipts.set(initial.report_id, initial);
        render();
        let ids = [...new Set(Array.from(document.querySelectorAll('[data-report-progress]'),
            node => node.dataset.reportProgress).filter(Boolean))];
        let delay = 2000, errors = 0;
        async function poll() {
            if (version !== generation || !ids.length) return;
            if (!document.hidden) {
                try {
                    const rows = await query({ report_ids: ids });
                    if (version !== generation) return;
                    rows.forEach(row => receipts.set(row.report_id, row));
                    render();
                    ids = rows.filter(row => active.has(row.stage) && !row.delayed).map(row => row.report_id);
                    errors = 0;
                } catch {
                    if (version !== generation) return;
                    if (++errors >= 3) {
                        ids.forEach(id => {
                            const receipt = receipts.get(id);
                            if (receipt && active.has(receipt.stage)) receipt.delayed = true;
                        });
                        render();
                        return;
                    }
                }
            }
            if (ids.length) {
                timer = setTimeout(poll, delay);
                delay = Math.min(15000, delay * 1.5);
            }
        }
        if (initial) timer = setTimeout(poll, 1800);
        else poll();
    }
    return { query, watch, render };
})();
