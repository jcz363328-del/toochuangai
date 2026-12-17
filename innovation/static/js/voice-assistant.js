(() => {
    'use strict';
    const root = document.getElementById('innovationVoice');
    if (!root) return;
    const el = (name) => document.getElementById(`iv${name}`);
    const dialog = el('Dialog');
    // The submit form and leaderboard already use a compact toolbar button.
    const dock = el('Dock');
    if (dock) {
        const toggle = el('Fold');
        const key = `innovation-voice-collapsed:${root.dataset.user || 'anonymous'}`;
        function setCollapsed(collapsed) {
            el('Launch').hidden = collapsed;
            toggle.setAttribute('aria-expanded', String(!collapsed));
            toggle.title = collapsed ? '展开语音提案助手' : '收起语音提案助手';
            toggle.setAttribute('aria-label', toggle.title);
        }
        let saved = false;
        try { saved = localStorage.getItem(key) === '1'; } catch (_) {}
        setCollapsed(saved);
        dock.hidden = false;
        toggle.addEventListener('click', () => {
            const collapsed = !el('Launch').hidden;
            setCollapsed(collapsed);
            try { localStorage.setItem(key, collapsed ? '1' : '0'); } catch (_) {}
            if (!collapsed) el('Launch').focus({preventScroll: true});
        });
    }
    const storageKey = `innovation-voice-draft-v1:${root.dataset.user || 'anonymous'}`;
    let config = null, phase = 'idle', generation = 0, controller = null;
    let recorder = null, stream = null, timer = null, startedAt = 0, audioBlob = null;
    let reviewing = false, nativeRecording = null, useFeishu = false;
    const fields = {title: el('DraftTitle'), problem: el('DraftProblem'), solution: el('DraftSolution')};
    let routing = {departments: [], category: ''};
    let routingTouched = {departments: false, category: false};
    function fullDraft() { return {...values(), departments: [...routing.departments], category: routing.category}; }
    function renderRouting() {
        for (const [name, options, type] of [['Departments', config?.departments || [], 'checkbox'], ['Categories', config?.categories || [], 'radio']]) {
            el(name).replaceChildren();
            for (const value of options) {
                const label = document.createElement('label'); label.className = 'department-option';
                const input = document.createElement('input'); input.type = type; input.value = value;
                input.name = `iv${name}`; input.disabled = phase !== 'idle';
                input.checked = type === 'checkbox' ? routing.departments.includes(value) : routing.category === value;
                input.addEventListener('change', () => {
                    if (type === 'checkbox') routing.departments = Array.from(el(name).querySelectorAll('input:checked'), (item) => item.value);
                    else routing.category = input.value;
                    routingTouched[type === 'checkbox' ? 'departments' : 'category'] = true;
                    el('Confirmed').checked = false; save(); updateControls();
                });
                const text = document.createElement('span'); text.textContent = value;
                label.append(input, text); el(name).append(label);
            }
        }
        el('RoutingSummary').textContent = [...routing.departments, routing.category].join('、') || '可选择或语音填写';
    }
    const feishu = window.InnovationFeishuRecorder;
    const browserRecordingSupported = Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
    let recordingSupported = browserRecordingSupported;

    function status(message = '', error = false) {
        el('Status').textContent = message;
        el('Status').hidden = !message;
        el('Status').classList.toggle('is-error', error);
    }
    function values() {
        return Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value.trim()]));
    }
    function save(ready = false) {
        try {
            sessionStorage.setItem(storageKey, JSON.stringify({version: 1, at: Date.now(),
                text: el('Transcript').value, draft: fullDraft(), routingTouched, reviewing, ready}));
            return true;
        } catch (_) { return false; }
    }
    function restore() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(storageKey));
            if (!saved || saved.version !== 1 || Date.now() - saved.at > 86400000) return null;
            if (typeof saved.text !== 'string' || saved.text.length > 8000) return null;
            for (const [key, limit] of [['title', 100], ['problem', 3000], ['solution', 3000]]) {
                if (typeof saved.draft?.[key] !== 'string' || saved.draft[key].length > limit) return null;
            }
            el('Transcript').value = saved.text;
            for (const key of Object.keys(fields)) fields[key].value = saved.draft[key];
            routing = {departments: Array.isArray(saved.draft.departments) ? saved.draft.departments.filter((name) => typeof name === 'string' && name.length <= 100).slice(0, 50) : [],
                category: typeof saved.draft.category === 'string' && saved.draft.category.length <= 100 ? saved.draft.category : ''};
            routingTouched = {departments: saved.routingTouched?.departments === true, category: saved.routingTouched?.category === true};
            reviewing = Boolean(saved.reviewing && Object.values(saved.draft).some(Boolean));
            return saved;
        } catch (_) { return null; }
    }
    function updateControls() {
        const busy = phase !== 'idle';
        const recording = phase === 'recording';
        dialog.classList.toggle('is-recording', recording);
        dialog.setAttribute('aria-busy', String(busy && !recording));
        el('Record').disabled = (!recording && busy) || !recordingSupported || !config?.audio_available;
        el('Record').setAttribute('aria-label', recording ? '结束录音并整理' : '开始录音');
        el('Record').innerHTML = `<i class="bi bi-${recording ? 'stop-fill' : 'mic-fill'}" aria-hidden="true"></i>`;
        el('RecordLabel').textContent = recording ? '正在听，点击结束' : busy ? '正在处理你的想法…' : '点击开始录音';
        el('Generate').disabled = busy || !config?.draft_available || el('Transcript').value.trim().length < 5;
        el('Generate').textContent = phase === 'drafting' ? '正在整理…' : '整理成提案';
        ['Clear', 'Back', 'Retry', 'Transcript'].forEach((name) => { el(name).disabled = busy; });
        el('Retry').hidden = !audioBlob;
        for (const field of Object.values(fields)) field.disabled = busy;
        el('Routing').querySelectorAll('input, button').forEach((input) => { input.disabled = busy; });
        el('RoutingSummary').textContent = [...routing.departments, routing.category].join('、') || '可选择或语音填写';
        el('Confirmed').disabled = busy;
        el('Transfer').disabled = busy || !el('Confirmed').checked || Object.values(values()).some((value) => !value);
        el('CharacterCount').textContent = `${el('Transcript').value.length} / 8000`;
    }
    function showReview(show) {
        reviewing = show;
        el('InputView').hidden = show;
        el('ReviewView').hidden = !show;
        el('StepInput').classList.toggle('is-current', !show);
        el('StepReview').classList.toggle('is-current', show);
        el('Confirmed').checked = false;
        updateControls();
    }
    async function api(path, options = {}) {
        const active = new AbortController();
        controller = active;
        const timeout = setTimeout(() => active.abort(), 90000);
        try {
            const response = await fetch(`/innovation/api/voice/${path}`, {
                ...options, signal: active.signal, credentials: 'same-origin', cache: 'no-store',
                headers: {...options.headers, ...(config?.csrf ? {'X-Voice-CSRF': config.csrf} : {})}
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) throw new Error(result.message || '暂时无法连接助手，请稍后重试。');
            return result;
        } catch (error) {
            if (error.name === 'AbortError') throw new Error('处理已中断或超时，已有草稿会保留。');
            throw error;
        } finally {
            clearTimeout(timeout);
            if (controller === active) controller = null;
        }
    }
    async function open() {
        if (dialog.open) return;
        const operation = ++generation;
        config = null;
        phase = 'loading';
        showReview(reviewing);
        status('正在连接语音助手…');
        dialog.showModal();
        el('Close').focus();
        try {
            config = await api('config');
            if (operation !== generation) return;
            renderRouting();
            el('HttpsLink').hidden = true;
            if (!window.isSecureContext && (!feishu?.isClient || feishu.isDesktop) && config.https_origin) {
                try {
                    const secure = new URL(config.https_origin);
                    if (secure.protocol === 'https:' && secure.hostname === location.hostname && !secure.username && !secure.password) {
                        el('HttpsLink').href = secure.origin + location.pathname + location.search + location.hash;
                        el('HttpsLink').hidden = false;
                    }
                } catch (_) {}
            }
            if (feishu?.isClient && config.audio_available && !browserRecordingSupported) {
                status('正在连接飞书录音…');
                try {
                    await feishu.prepare(api, (diagnostic) => {
                        // Only a numeric error code and stage; never forward SDK messages or tickets.
                        fetch('/innovation/api/voice/feishu-diagnostic', {
                            method: 'POST', credentials: 'same-origin', keepalive: true,
                            headers: {'Content-Type': 'application/json', 'X-Voice-CSRF': config.csrf},
                            body: JSON.stringify(diagnostic),
                        }).catch(() => {});
                    });
                    if (operation !== generation) return;
                    useFeishu = true; recordingSupported = true;
                } catch (error) {
                    if (operation !== generation) return;
                    useFeishu = false; recordingSupported = browserRecordingSupported;
                    if (!recordingSupported) { status(error.message, true); return; }
                }
            }
            if (!config.draft_available) status('提案整理服务尚未配置，请联系管理员。你可以先在这里记录想法。', true);
            else if (!recordingSupported) status(window.isSecureContext
                ? '当前浏览器不支持录音，请使用新版浏览器，也可以直接输入文字。'
                : '当前网页连接不支持浏览器录音，请从飞书工作台打开应用，或使用系统的 HTTPS 地址。也可以直接输入文字。', true);
            else if (!config.audio_available) status('语音识别尚未配置，可以直接输入文字整理提案。', true);
            else status(useFeishu ? '已连接飞书录音，点击麦克风开始说出想法。' : '');
        } catch (error) {
            if (operation === generation) status(error.message, true);
        } finally {
            if (operation === generation) { phase = 'idle'; updateControls(); }
        }
    }
    function releaseMicrophone() {
        clearInterval(timer); timer = null;
        if (stream) stream.getTracks().forEach((track) => track.stop());
        stream = null;
    }
    function cleanup() {
        ++generation;
        controller?.abort(); controller = null;
        nativeRecording?.cancel(); nativeRecording = null;
        if (recorder && recorder.state !== 'inactive') recorder.stop();
        recorder = null;
        releaseMicrophone();
        audioBlob = null;
        phase = 'idle';
        el('Timer').textContent = '每次最多 2 分钟';
        save(); updateControls();
    }
    function close() { cleanup(); dialog.close(); el('Launch').focus(); }

    async function encodeWav(blob) {
        const Audio = window.AudioContext || window.webkitAudioContext;
        const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
        if (!Audio || !Offline) throw new Error('此浏览器无法处理录音，请换用新版浏览器或输入文字。');
        const context = new Audio();
        let decoded;
        try { decoded = await context.decodeAudioData(await blob.arrayBuffer()); }
        catch (_) { throw new Error('录音读取失败，请重新录音或输入文字。'); }
        finally { await context.close(); }
        const seconds = Math.min(decoded.duration, 120);
        if (seconds < 0.4) throw new Error('录音太短，请说出完整的想法后再结束。');
        const offline = new Offline(1, Math.floor(seconds * 16000), 16000);
        const source = offline.createBufferSource();
        source.buffer = decoded; source.connect(offline.destination); source.start();
        const rendered = await offline.startRendering();
        const samples = rendered.getChannelData(0);
        const buffer = new ArrayBuffer(44 + samples.length * 2);
        const view = new DataView(buffer);
        const write = (offset, value) => [...value].forEach((char, i) => view.setUint8(offset + i, char.charCodeAt(0)));
        write(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); write(8, 'WAVE'); write(12, 'fmt ');
        view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
        view.setUint32(24, 16000, true); view.setUint32(28, 32000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
        write(36, 'data'); view.setUint32(40, samples.length * 2, true);
        let energy = 0;
        for (let i = 0; i < samples.length; i++) {
            const value = Math.max(-1, Math.min(1, samples[i])); energy += value * value;
            view.setInt16(44 + i * 2, value * (value < 0 ? 32768 : 32767), true);
        }
        if (energy / samples.length < 1e-8) throw new Error('没有录到声音，请检查麦克风后重试。');
        return new Blob([buffer], {type: 'audio/wav'});
    }
    async function generate(operation = generation) {
        if (el('Transcript').value.trim().length < 5) { status('请再补充一些想法，至少输入 5 个字。', true); return; }
        phase = 'drafting'; status('正在提取标题、解决的问题和处理方案…'); updateControls();
        try {
            const result = await api('draft', {method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({text: el('Transcript').value.trim()})});
            if (operation !== generation) return;
            for (const key of Object.keys(fields)) fields[key].value = result.draft[key];
            if (!routingTouched.departments) {
                routing.departments = (Array.isArray(result.draft.departments) ? result.draft.departments : []).filter((name) => config.departments?.includes(name));
            }
            if (!routingTouched.category) routing.category = config.categories?.includes(result.draft.category) ? result.draft.category : '';
            renderRouting(); el('Routing').open = false;
            showReview(true);
            const missing = Object.entries(values()).filter(([, value]) => !value).map(([key]) => ({title: '标题', problem: '解决的问题', solution: '处理方案'}[key]));
            status(missing.length ? `还需要补充${missing.join('、')}，请填写后再确认。` : '草稿已整理好，请核对事实、数字和方案后再确认。', Boolean(missing.length));
            save(); dialog.scrollTop = 0;
        } catch (error) {
            if (operation === generation) status(error.message, true);
        } finally {
            if (operation === generation) {
                phase = 'idle'; updateControls();
                if (reviewing) el('DraftTitle').focus({preventScroll: true});
            }
        }
    }
    async function transcribe(operation = generation) {
        if (!audioBlob) return;
        phase = 'transcribing'; status('正在识别语音，请稍等…'); updateControls();
        try {
            const wav = await encodeWav(audioBlob);
            if (operation !== generation) return;
            const data = new FormData(); data.append('audio', wav, 'proposal.wav');
            const result = await api('transcribe', {method: 'POST', body: data});
            if (operation !== generation) return;
            const combined = [el('Transcript').value.trim(), result.text.trim()].filter(Boolean).join('\n');
            if (combined.length > 8000) throw new Error('累计文字超过 8000 字，请先精简已有内容再重新识别这段录音。');
            el('Transcript').value = combined;
            audioBlob = null; save();
            if (config.draft_available) await generate(operation);
            else status('语音已识别，提案整理服务尚未配置，请联系管理员。', true);
        } catch (error) {
            if (operation === generation) status(error.message, true);
        } finally {
            if (operation === generation) { phase = 'idle'; updateControls(); }
        }
    }
    async function startRecording() {
        if (phase !== 'idle' || !recordingSupported || !config?.audio_available) return;
        const operation = ++generation;
        phase = 'requesting'; status('请允许使用麦克风，然后说出你的想法。'); updateControls();
        try {
            if (useFeishu) {
                nativeRecording = feishu.start({
                    onStart: () => { if (operation === generation) recordingStarted(); },
                    onStop: (blob) => {
                        if (operation !== generation) return;
                        releaseMicrophone(); nativeRecording = null; audioBlob = blob;
                        el('Timer').textContent = '录音已结束'; transcribe(operation);
                    },
                    onError: (error) => {
                        if (operation !== generation) return;
                        releaseMicrophone(); nativeRecording = null; phase = 'idle';
                        status(error.message, true); updateControls();
                    }
                });
                return;
            }
            const captured = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}, video: false});
            if (operation !== generation) { captured.getTracks().forEach((track) => track.stop()); return; }
            stream = captured;
            const mime = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'].find((type) => MediaRecorder.isTypeSupported(type));
            const active = new MediaRecorder(stream, mime ? {mimeType: mime} : {});
            recorder = active;
            const chunks = [];
            active.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
            active.onstop = () => {
                if (operation !== generation) return;
                releaseMicrophone(); recorder = null;
                audioBlob = new Blob(chunks, {type: active.mimeType || mime || 'audio/webm'});
                el('Timer').textContent = '录音已结束';
                transcribe(operation);
            };
            active.onerror = () => {
                if (operation !== generation) return;
                ++generation; releaseMicrophone(); phase = 'idle'; recorder = null;
                status('录音被中断，请检查麦克风后重新录制。', true); updateControls();
            };
            active.start(1000); recordingStarted();
        } catch (error) {
            if (operation !== generation) return;
            releaseMicrophone(); phase = 'idle';
            const messages = {NotAllowedError: '麦克风权限未开启，请在浏览器中允许使用麦克风，也可以直接输入文字。', NotFoundError: '没有找到麦克风，请连接麦克风或输入文字。', NotReadableError: '麦克风被其他程序占用，请稍后再试。'};
            status((useFeishu ? error.message : messages[error.name]) || '无法开始录音，请检查麦克风或直接输入文字。', true); updateControls();
        }
    }
    function recordingStarted() {
        audioBlob = null; startedAt = Date.now(); phase = 'recording';
        status('说完后点击停止，我会自动整理草稿。'); updateControls();
        clearInterval(timer);
        const tick = () => {
            const elapsed = Math.min(120, Math.floor((Date.now() - startedAt) / 1000));
            el('Timer').textContent = `${String(Math.floor(elapsed / 60)).padStart(2, '0')}:${String(elapsed % 60).padStart(2, '0')} / 02:00`;
            if (Date.now() - startedAt >= 120000) stopRecording();
        };
        tick(); timer = setInterval(tick, 250);
    }
    function stopRecording() {
        if (phase !== 'recording') return;
        phase = 'transcribing';
        if (nativeRecording) nativeRecording.stop();
        else if (recorder?.state !== 'inactive') recorder?.stop();
        releaseMicrophone(); updateControls();
    }
    function applyToForm(draft) {
        const form = document.getElementById('submitForm');
        if (!form) return false;
        const targets = {title: form.querySelector('#title'), problem: form.querySelector('#content'), solution: form.querySelector('#solution')};
        if (Object.values(targets).some((field) => !field)) return false;
        const departmentInputs = Array.from(form.querySelectorAll('#department input[name="department"]'));
        const selectedDepartments = (Array.isArray(draft.departments) ? draft.departments : []).filter((name) => departmentInputs.some((input) => input.value === name));
        const category = form.querySelector('#category');
        const selectedCategory = Array.from(category?.options || []).some((option) => option.value && option.value === draft.category) ? draft.category : '';
        const hasRouting = selectedDepartments.length || selectedCategory;
        const routingConflict = (selectedDepartments.length && departmentInputs.some((input) => input.checked)) || (selectedCategory && category.value);
        if ((Object.values(targets).some((field) => field.value.trim()) || routingConflict) && !window.confirm(hasRouting
            ? '表单中已有内容，是否用已审核的草稿替换提案内容和草稿中已选择的承接部门、创新类别？未选择的字段保留。'
            : '表单中已有内容，是否用已审核的语音草稿替换标题、提案内容和解决方案？其他字段保留。')) return false;
        for (const key of Object.keys(targets)) {
            targets[key].value = draft[key];
            targets[key].dispatchEvent(new Event('input', {bubbles: true}));
            targets[key].dispatchEvent(new Event('change', {bubbles: true}));
        }
        if (selectedDepartments.length) {
            for (const input of departmentInputs) input.checked = selectedDepartments.includes(input.value);
            departmentInputs[0]?.dispatchEvent(new Event('change', {bubbles: true}));
        }
        if (selectedCategory) { category.value = selectedCategory; category.dispatchEvent(new Event('change', {bubbles: true})); }
        let banner = document.getElementById('ivFormBanner');
        if (!banner) { banner = document.createElement('div'); banner.id = 'ivFormBanner'; banner.className = 'iv-form-banner'; form.prepend(banner); }
        banner.textContent = '语音草稿已填入，已选的承接部门和创新类别也已带入。请核对内容、补齐未选项，再点击“提交创新”。';
        banner.setAttribute('role', 'status');
        form.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'start'});
        save(false);
        return true;
    }

    el('Launch').addEventListener('click', open);
    el('Close').addEventListener('click', close);
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); close(); });
    el('Record').addEventListener('click', () => phase === 'recording' ? stopRecording() : startRecording());
    el('Generate').addEventListener('click', () => generate());
    el('Retry').addEventListener('click', () => transcribe());
    el('Back').addEventListener('click', () => { showReview(false); status(); save(); });
    el('RoutingDone').addEventListener('click', () => { el('Routing').open = false; });
    el('Transcript').addEventListener('input', () => { save(); updateControls(); });
    for (const field of Object.values(fields)) field.addEventListener('input', () => { el('Confirmed').checked = false; save(); updateControls(); });
    el('Confirmed').addEventListener('change', updateControls);
    el('Clear').addEventListener('click', () => {
        if ((el('Transcript').value || Object.values(values()).some(Boolean)) && !window.confirm('清空当前文字和提案草稿？')) return;
        el('Transcript').value = ''; for (const field of Object.values(fields)) field.value = '';
        routing = {departments: [], category: ''}; renderRouting();
        routingTouched = {departments: false, category: false};
        audioBlob = null; showReview(false); status(); save();
    });
    el('ReviewView').addEventListener('submit', (event) => {
        event.preventDefault();
        if (phase !== 'idle' || !el('Confirmed').checked || !el('ReviewView').reportValidity()) return;
        if (document.getElementById('submitForm')) {
            if (applyToForm(fullDraft())) close();
        } else if (save(true)) {
            // This navigates to a form. It intentionally never calls submit_innovation.
            window.location.assign(root.dataset.submitUrl);
        } else status('浏览器无法暂存草稿，请复制内容后到“新建提案”填写。', true);
    });
    window.addEventListener('pagehide', () => {
        // Preserve ready=true when navigating to the proposal form.
        ++generation; controller?.abort();
        nativeRecording?.cancel(); nativeRecording = null;
        if (recorder?.state !== 'inactive') recorder?.stop();
        releaseMicrophone(); audioBlob = null;
    });
    const saved = restore();
    showReview(reviewing);
    if (saved?.ready && document.getElementById('submitForm')) {
        if (!applyToForm(saved.draft)) {
            const notice = document.createElement('div'); notice.className = 'iv-form-banner'; notice.id = 'ivFormBanner';
            notice.textContent = '你有一份已审核的语音草稿。';
            const button = document.createElement('button'); button.type = 'button'; button.textContent = '填入草稿';
            button.addEventListener('click', () => applyToForm(saved.draft)); notice.append(button);
            document.getElementById('submitForm').prepend(notice);
        }
    }
    document.getElementById('submitForm')?.addEventListener('reset', () => {
        try { sessionStorage.removeItem(storageKey); } catch (_) {}
        el('Transcript').value = ''; for (const field of Object.values(fields)) field.value = '';
        routing = {departments: [], category: ''}; renderRouting();
        routingTouched = {departments: false, category: false};
        reviewing = false; document.getElementById('ivFormBanner')?.remove(); showReview(false);
    });
})();
