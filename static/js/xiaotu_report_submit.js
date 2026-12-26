// Loaded after the editor markup, before the report center initializes.
const reportElement = id => document.getElementById(id);
const receiptDialog = reportElement('reportReceipt');
let reportBusy = false;
let draftDirty = false;
let pendingRequest = '';
let lastSubmitSucceeded = false;
let imageCollection = Promise.resolve();
const imageReads = new Set();
const compressedFiles = new WeakMap();

function showDraftState(text, state = '') {
    const node = reportElement('reportAutosaveState');
    node.textContent = text;
    node.dataset.state = state;
    node.title = text;
}

function draftTime() {
    return new Date().toTimeString().slice(0, 5);
}

function lockReport(value) {
    reportBusy = value;
    reportElement('submitReportBtn').disabled = value || (isEditMode() && lastSubmitSucceeded);
    reportElement('saveDraftBtn').disabled = value || (isEditMode() && lastSubmitSucceeded);
    document.querySelector('.report-settings').inert = value;
    document.querySelector('.report-editor-stage').inert = value;
    if (value) clearTimeout(localDraftSnapshotTimer);
}

function setReceipt(mode, title, message, percent) {
    const success = mode === 'success';
    const working = mode === 'working';
    receiptDialog.dataset.mode = mode;
    reportElement('receiptTitle').textContent = title;
    reportElement('receiptMessage').textContent = message;
    reportElement('submitMeta').textContent = title + ' · ' + message;
    const bar = reportElement('receiptBar');
    bar.hidden = !working;
    if (Number.isFinite(percent)) bar.value = percent;
    else bar.removeAttribute('value');
    reportElement('receiptInfo').hidden = !success;
    reportElement('receiptProgress').hidden = !success;
    if (!success) delete reportElement('receiptProgress').dataset.reportProgress;
    receiptDialog.querySelector('.receipt-actions').hidden = working;
    reportElement('receiptClose').textContent = success ? '完成' : '返回编辑';
    reportElement('receiptLink').hidden = !success;
    reportElement('receiptRetry').hidden = mode !== 'error';
    if (!receiptDialog.open) receiptDialog.showModal();
    if (!working) reportElement('receiptClose').focus();
}

receiptDialog.addEventListener('cancel', event => {
    if (reportBusy) event.preventDefault();
});
receiptDialog.addEventListener('close', () => {
    if (lastSubmitSucceeded && isEditMode()) location.replace(location.pathname);
});
reportElement('receiptClose').onclick = () => receiptDialog.close();
reportElement('receiptRetry').onclick = () => submitWeeklyReport();

function confirmSubmission(receipt) {
    lastSubmitSucceeded = true;
    draftDirty = false;
    pendingRequest = '';
    clearTimeout(localDraftSnapshotTimer);
    clearTimeout(notifyConfigSaveTimer);
    clearDraftFromLocal();
    REPORT_IMAGE_FILES = [];
    DRAFT_IMAGE_PATHS = [];
    reportElement('crowdTemplateRich').replaceChildren();
    editorObserver.takeRecords();
    reportElement('submitDocUrl').value = '';
    updateReportImageList();
    showDraftState('已提交 ' + receipt.submitted_at.slice(11, 16), 'saved');
    const url = '/dashboard/xiaotu-report-history?wendangid=' + encodeURIComponent(receipt.report_id);
    reportElement('receiptTime').textContent = receipt.submitted_at;
    reportElement('receiptKind').textContent = receipt.report_kind;
    reportElement('receiptImages').textContent = receipt.image_count + ' 张';
    reportElement('lastReportLink').href = reportElement('receiptLink').href = url;
    reportElement('lastReportLink').hidden = false;
    reportElement('lastReportProgress').dataset.reportProgress = receipt.report_id;
    reportElement('receiptProgress').dataset.reportProgress = receipt.report_id;
    setReceipt('success', receipt.report_kind + (isEditMode() ? '更新成功' : '提交成功'),
        receipt.cache_warning ? '报告已保存，云端草稿清理异常，无需重新提交。' : '报告已保存，可以关闭页面。');
    ReportProgress.watch(receipt);
}

function collectEditorInlineImages() {
    imageCollection = imageCollection.catch(() => {}).then(collectInlineImagesOnce);
    return imageCollection;
}

// Keep at most two canvas conversions running. A file is compressed only once.
const compressionQueue = [];
let runningConversions = 0;
function prepareImage(file) {
    if (!compressedFiles.has(file)) {
        compressedFiles.set(file, new Promise(resolve => {
            function run() {
                runningConversions++;
                compressReportImageFile(file).then(resolve, () => resolve(file)).finally(() => {
                    runningConversions--;
                    if (compressionQueue.length) compressionQueue.shift()();
                });
            }
            if (runningConversions < 2) run();
            else compressionQueue.push(run);
        }));
    }
    return compressedFiles.get(file);
}

async function reportForm(onProgress) {
    await Promise.all([...imageReads]);
    clearTimeout(editorInlineCollectTimer);
    await collectEditorInlineImages();
    const editor = reportElement('crowdTemplateRich');
    const copy = editor.cloneNode(true);
    const ordered = [];
    const files = new Map(REPORT_IMAGE_FILES.map(file => [file.editorId, file]));
    copy.querySelectorAll('img[data-local-image]').forEach(img => {
        const file = files.get(img.dataset.localImage);
        if (!file) {
            img.removeAttribute('data-local-image');
            return;
        }
        ordered.push(file);
        // The server maps placeholders to uploads in document order. Keep the real preview in the editor.
        img.setAttribute('src', 'about:blank');
        img.removeAttribute('srcset');
    });
    const form = new FormData();
    form.append('rich_content_html', normalizeEditorHtml(copy.innerHTML));
    form.append('notify_open_ids', JSON.stringify(Array.from(SELECTED_NOTIFY_OPEN_IDS)));
    form.append('notify_targets', JSON.stringify(getSelectedNotifyTargets()));
    form.append('notify_time', getNotifyTimeValue());
    let done = 0;
    const uploads = await Promise.all(ordered.map(async file => {
        const output = await prepareImage(file);
        if (onProgress) onProgress(++done, ordered.length);
        return output;
    }));
    uploads.forEach(file => form.append('images', file, file.name));
    return form;
}

async function saveReportDraft() {
    if (reportBusy || IS_REPORT_CENTER_INITIALIZING) return;
    const btn = reportElement('saveDraftBtn');
    const original = btn.innerHTML;
    lockReport(true);
    btn.textContent = '保存中…';
    try {
        await Promise.all([...imageReads]);
        const snapshot = captureCurrentDraftState();
        if (!snapshot.draft_html && !snapshot.doc_url) throw new Error('请先填写内容或添加图片');
        const local = saveDraftToLocal(snapshot);
        if (isEditMode() || !snapshot.draft_html) {
            if (!local) throw new Error('本机空间不足，请保留页面');
            showDraftState('已保存到本机 ' + draftTime(), 'saved');
            reportElement('submitMeta').textContent = '当前草稿仅保存在本机';
            return;
        }
        showDraftState('正在同步云端…');
        const response = await fetch('/api/xiaotu/report_draft', {
            method: 'POST', body: await reportForm(), signal: AbortSignal.timeout?.(60000)
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.message || '请稍后重试');
        applyReportCacheData(result.data);
        editorObserver.takeRecords();
        draftDirty = false;
        saveDraftToLocal(captureCurrentDraftState());
        showDraftState((snapshot.doc_url ? '正文已同步，链接仅保存在本机 ' : '已同步云端 ') + draftTime(), 'saved');
        reportElement('submitMeta').textContent = '正文和图片已同步到云端';
    } catch (error) {
        showDraftState('草稿保存失败，请重试', 'warning');
        reportElement('submitMeta').textContent = '草稿保存失败 · ' + error.message;
    } finally {
        btn.innerHTML = original;
        lockReport(false);
    }
}

function sendReport(form) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/xiaotu/report_submit');
        xhr.timeout = 90000;
        xhr.responseType = 'json';
        xhr.upload.onprogress = event => {
            if (!event.lengthComputable) return;
            const percent = Math.floor(100 * event.loaded / event.total);
            setReceipt('working', '正在上传报告', '已上传 ' + percent + '%', percent);
        };
        xhr.upload.onload = () => setReceipt('working', '正在保存报告',
            form.get('doc_url') ? '上传完成，正在读取云文档并保存。' : '上传完成，正在确认保存结果。');
        xhr.onerror = xhr.onabort = xhr.ontimeout = () => reject(new Error('网络连接中断'));
        xhr.onload = () => {
            const data = xhr.response;
            if (data && data.auth_url) {
                location.href = data.auth_url;
                return;
            }
            if (xhr.status === 200 && data?.success && data.data?.report_id && data.data.submitted_at) {
                return resolve(data.data);
            }
            const error = new Error(data?.message || (xhr.status === 413 ? '图片过大，请压缩后重试' : '未收到保存回执'));
            error.confirmed = xhr.status >= 400 && xhr.status < 500;
            reject(error);
        };
        xhr.send(form);
    });
}

async function lookUpReceipt(key) {
    const [receipt] = await ReportProgress.query({ request_id: key });
    return receipt;
}

async function submitWeeklyReport() {
    if (reportBusy || IS_REPORT_CENTER_INITIALIZING) return;
    const editor = reportElement('crowdTemplateRich');
    const doc = reportElement('submitDocUrl').value.trim();
    if (!doc && !editor.textContent.trim() && !editor.querySelector('img,canvas') && !imageReads.size) {
        reportElement('submitMeta').textContent = '请填写正文、云文档链接或添加图片';
        showDraftState('请先填写报告内容', 'warning');
        editor.focus();
        return;
    }
    const btn = reportElement('submitReportBtn');
    const original = btn.innerHTML;
    lockReport(true);
    btn.textContent = '提交中…';
    setReceipt('working', '正在准备报告', '整理正文和图片…');
    let sent = false;
    try {
        if (pendingRequest) {
            // The server also enforces this key atomically if the lookup endpoint is unavailable.
            const existing = await lookUpReceipt(pendingRequest).catch(() => null);
            if (existing) return confirmSubmission(existing);
        }
        const form = await reportForm((done, total) =>
            setReceipt('working', '正在处理图片', '已准备 ' + done + ' / ' + total + ' 张', 100 * done / total));
        if (!pendingRequest) {
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            pendingRequest = [...bytes].map(n => n.toString(16).padStart(2, '0')).join('');
        }
        saveDraftToLocal(captureCurrentDraftState());
        form.append('request_id', pendingRequest);
        form.append('doc_url', doc);
        form.append('report_type', document.querySelector('input[name="submitReportType"]:checked').value);
        form.append('renyuanleixing', reportElement('crowdTemplateType').value);
        form.append('redirect_endpoint', 'dashboard_xiaotu_report_center');
        form.append('notify_mode', 'selected_only');
        if (isEditMode()) form.append('edit_wendangid', EDIT_WENDANGID);
        sent = true;
        confirmSubmission(await sendReport(form));
    } catch (error) {
        if (sent && !error.confirmed) {
            setReceipt('working', '正在核实提交结果', '暂未收到回执，请勿重复提交。');
            try {
                const existing = await lookUpReceipt(pendingRequest);
                if (existing) return confirmSubmission(existing);
            } catch { /* Retry with the same key even if the status endpoint is offline. */ }
            setReceipt('error', '尚未确认提交结果', '内容仍在编辑器中。重试时会先核实原提交，避免重复发送。');
        } else {
            setReceipt('error', '提交未完成', error.message || '请检查网络后重试。');
        }
    } finally {
        btn.innerHTML = original;
        lockReport(false);
    }
}
