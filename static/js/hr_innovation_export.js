(() => {
    'use strict';

    // 提报明细包含以下处理类型，统计报告按日期汇总。
    const operationTypes = [
        '采纳，立即执行', '采纳，计划执行', '采纳，长期规划',
        '部分采纳', '不予采纳', '重复提案', '需要补充信息'
    ];
    const dateFormat = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Shanghai'});

    class InnovationExport extends HTMLElement {
        showModal() {
            if (!this.querySelector('dialog')) this.createDialog();
            const dialog = this.querySelector('dialog');
            if (!dialog.querySelector('button[type="submit"]').disabled) {
                dialog.querySelector('output').textContent = '';
            }
            dialog.showModal();
        }

        createDialog() {
            this.innerHTML = `
                <dialog aria-labelledby="hrExportTitle">
                    <div class="export-body">
                        <header>
                            <i class="fas fa-file-export" aria-hidden="true"></i>
                            <h2 id="hrExportTitle">创新快捷导出</h2>
                            <button type="button" aria-label="关闭"><i class="fas fa-xmark" aria-hidden="true"></i></button>
                        </header>
                        <form aria-label="创新提案快捷导出">
                            <label>开始日期<input type="date" name="start_date" required autofocus></label>
                            <label>结束日期<input type="date" name="end_date" required></label>
                            <output role="status" aria-live="polite"></output>
                            <div class="export-actions">
                                <button type="submit" value="innovations">
                                    <i class="fas fa-file-excel" aria-hidden="true"></i> 导出提报
                                </button>
                                <button type="submit" value="statistics">
                                    <i class="fas fa-chart-column" aria-hidden="true"></i> 导出统计
                                </button>
                            </div>
                        </form>
                    </div>
                </dialog>`;
            const dialog = this.querySelector('dialog');
            dialog.querySelector('header button').addEventListener('click', () => dialog.close());
            dialog.addEventListener('click', event => {
                if (event.target === dialog) dialog.close();
            });
            const form = this.querySelector('form');
            const now = Date.now();
            form.elements.start_date.value = dateFormat.format(now - 7 * 86400000);
            form.elements.end_date.value = dateFormat.format(now);
            form.addEventListener('input', () => { form.querySelector('output').textContent = ''; });
            form.addEventListener('submit', event => {
                event.preventDefault();
                if (event.submitter) this.download(form, event.submitter.value);
            });
        }

        async download(form, type) {
            const start = form.elements.start_date.value;
            const end = form.elements.end_date.value;
            const status = form.querySelector('output');
            status.classList.remove('error');
            if (!start || !end || start > end) {
                status.classList.add('error');
                status.textContent = !start || !end ? '请填写起止日期' : '开始日期不能晚于结束日期';
                return;
            }
            const proposals = type === 'innovations';
            const params = new URLSearchParams({start_date: start, end_date: end});
            if (proposals) {
                operationTypes.forEach(value => params.append('operation_types', value));
            }
            const controls = form.querySelectorAll('input, button');
            controls.forEach(control => { control.disabled = true; });
            status.textContent = proposals ? '正在导出提报…' : '正在导出统计…';
            try {
                const endpoint = proposals ? '/innovation/api/export_innovations' : '/innovation/api/export_statistics';
                const response = await fetch(endpoint + '?' + params, {cache: 'no-store'});
                const mime = response.headers.get('Content-Type') || '';
                if (!response.ok || !mime.includes('spreadsheetml.sheet')) {
                    status.classList.add('error');
                    if (response.status === 404 && mime.includes('application/json')) {
                        status.textContent = '所选日期内没有可导出的提报。';
                    } else if ([401, 403].includes(response.status) || response.redirected) {
                        status.textContent = '请重新登录或确认导出权限。';
                    } else {
                        status.textContent = '导出失败，请稍后重试。';
                    }
                    return;
                }
                const link = document.createElement('a');
                link.href = URL.createObjectURL(await response.blob());
                link.download = (proposals ? '创新提案' : '创新提案统计报告') + '_' + start + '_to_' + end + '.xlsx';
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 10000);
                status.textContent = proposals ? '提报文件已开始下载。' : '统计文件已开始下载。';
            } catch {
                status.classList.add('error');
                status.textContent = '导出失败，请检查网络后重试。';
            } finally {
                controls.forEach(control => { control.disabled = false; });
            }
        }
    }

    customElements.define('hr-innovation-export', InnovationExport);
})();
