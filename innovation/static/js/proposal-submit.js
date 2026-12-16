(() => {
    'use strict';

    const form = document.getElementById('submitForm');
    const byId = id => document.getElementById(id);
    const picker = byId('department');
    const boxes = [...picker.querySelectorAll('input[name="department"]')];
    const fields = [...form.querySelectorAll('[required]:not([type="checkbox"])')];
    const deadline = byId('deadline');
    const submit = form.querySelector('[type="submit"]');
    const reset = byId('resetProposal');
    const progress = form.querySelector('.proposal-progress');
    const total = fields.length + 1; // Multiple departments count as a single required item.
    let attempted = false;

    // Use the local calendar date, even near midnight, and restore it on reset.
    const defaultDate = new Date();
    defaultDate.setDate(defaultDate.getDate() + 30);
    deadline.defaultValue = [
        defaultDate.getFullYear(),
        String(defaultDate.getMonth() + 1).padStart(2, '0'),
        String(defaultDate.getDate()).padStart(2, '0')
    ].join('-');

    function mark(field, invalid) {
        field.classList.toggle('is-invalid', invalid);
        if (invalid) field.setAttribute('aria-invalid', 'true');
        else field.removeAttribute('aria-invalid');
    }

    function updateForm() {
        const selected = boxes.filter(box => box.checked);
        if (boxes.length) boxes[0].required = !selected.length;
        byId('departmentCount').textContent = '已选 ' + selected.length + ' 个';
        for (const id of ['content', 'solution']) {
            byId(id + 'Count').textContent = Array.from(byId(id).value.trim()).length + ' 字';
        }

        const empty = fields.filter(field => !field.value.trim());
        const done = total - empty.length - Number(!selected.length);
        byId('requiredCount').textContent = '必填项 ' + done + ' / ' + total;
        progress.querySelector('.proposal-track span').style.width = (100 * done / total) + '%';
        progress.classList.toggle('is-ready', done === total);
        for (const field of fields) mark(field, attempted && empty.includes(field));
        mark(picker, attempted && !selected.length);
        mark(deadline, attempted && !deadline.validity.valid);
        return selected.map(box => box.value);
    }

    // The voice assistant uses the same input and change events as manual editing.
    form.addEventListener('input', updateForm);
    form.addEventListener('change', updateForm);
    window.addEventListener('pageshow', updateForm);
    form.addEventListener('reset', () => {
        attempted = false;
        queueMicrotask(updateForm);
    });
    updateForm();

    byId('openProposalExample').addEventListener('click', () => byId('proposalExample').showModal());
    reset.addEventListener('click', () => {
        InnovationApp.confirmAction('确定重置提案吗？已填写的内容和附件将被清空。', () => {
            InnovationApp.resetForm(form);
        });
    });

    function setupAttachments(input) {
        const {kind, label, limit, size} = input.dataset;
        const zone = input.closest('label');
        const preview = byId(kind + 'Preview');
        const files = [];

        function syncFiles() {
            const transfer = new DataTransfer();
            for (const file of files) transfer.items.add(file);
            input.files = transfer.files;
        }

        function append(incoming) {
            const warnings = new Set();
            for (const file of incoming) {
                if (files.length >= Number(limit)) {
                    warnings.add(label + '数量已达到上限，未添加剩余文件。');
                    break;
                }
                if (!file.type.startsWith(kind + '/')) {
                    warnings.add('请上传' + label + '格式的文件。');
                    continue;
                }
                if (file.size > Number(size) * 1024 * 1024) {
                    warnings.add('已跳过超过 ' + size + ' MB 的' + label + '。');
                    continue;
                }
                if (files.some(item => item.name === file.name && item.lastModified === file.lastModified && item.size === file.size)) {
                    warnings.add('已跳过重复的' + label + '。');
                    continue;
                }
                files.push(file);
                const item = document.createElement('figure');
                const media = document.createElement(kind === 'image' ? 'img' : 'video');
                media.src = URL.createObjectURL(file);
                media.title = file.name;
                if (kind === 'image') media.alt = file.name;
                else {
                    media.controls = true;
                    media.preload = 'metadata';
                }
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.textContent = '×';
                remove.setAttribute('aria-label', '移除' + label + ' ' + file.name);
                remove.addEventListener('click', () => {
                    files.splice(files.indexOf(file), 1);
                    URL.revokeObjectURL(media.src);
                    item.remove();
                    syncFiles();
                    input.focus({preventScroll: true});
                });
                item.append(media, remove);
                preview.appendChild(item);
            }
            syncFiles();
            if (warnings.size) InnovationApp.showMessage([...warnings].join(' '), 'warning');
        }

        input.addEventListener('change', () => append(input.files));
        zone.addEventListener('dragover', event => {
            event.preventDefault();
            zone.classList.add('is-dragging');
        });
        zone.addEventListener('dragleave', () => zone.classList.remove('is-dragging'));
        zone.addEventListener('drop', event => {
            event.preventDefault();
            zone.classList.remove('is-dragging');
            append(event.dataTransfer.files);
        });
        form.addEventListener('reset', () => {
            files.length = 0;
            preview.querySelectorAll('img, video').forEach(media => URL.revokeObjectURL(media.src));
            preview.replaceChildren();
        });
    }
    form.querySelectorAll('input[type="file"]').forEach(setupAttachments);

    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (submit.disabled) return;
        attempted = true;
        const selected = updateForm();
        const invalid = form.querySelector('.is-invalid');
        if (invalid) {
            const target = invalid === picker ? (boxes[0] || picker) : invalid;
            target.focus({preventScroll: true});
            target.scrollIntoView({block: 'center'});
            InnovationApp.showMessage('请检查标红的提案信息。', 'error');
            return;
        }

        const data = new FormData(form);
        data.set('department', selected.join(','));
        const original = submit.innerHTML;
        submit.disabled = reset.disabled = true;
        submit.innerHTML = '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>提交中';
        try {
            const response = await axios.post(form.action, data);
            if (!response.data.success) {
                InnovationApp.showMessage(response.data.message || '提交失败，请稍后重试', 'error');
                return;
            }
            const notify = response.data.notify || {};
            const message = notify.status === 'queued'
                ? '提案提交成功，飞书通知将在后台发送。'
                : '提案提交成功！可在“创新提案管理”中查看进度。';
            InnovationApp.showMessage(message, 'success');
            if (notify.failed > 0) {
                const failed = (notify.failed_departments || []).join('、');
                InnovationApp.showMessage(
                    '提案已提交，通知成功 ' + (notify.success || 0) + ' 个部门，失败 ' + notify.failed + ' 个部门。' +
                    (failed ? '未通知到' + failed + '。' : ''), 'warning'
                );
            }
            InnovationApp.resetForm(form);
        } catch (error) {
            InnovationApp.showMessage(error.response?.data?.message || '提交失败，请稍后重试', 'error');
        } finally {
            submit.disabled = reset.disabled = false;
            submit.innerHTML = original;
        }
    });
})();
