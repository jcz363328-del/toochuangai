(() => {
    const dialog = document.getElementById('participantContact');
    const find = selector => dialog.querySelector(selector);
    const content = find('#contactContent');
    const avatar = find('#contactAvatar');
    const name = find('#contactName');
    const status = find('#contactStatus');
    const note = find('#contactNote');
    const hint = find('#contactNoteHint');
    const call = find('#contactCall');
    const calendar = find('#contactCalendar');
    const busy = find('#contactBusy');
    const contacts = new Map();
    let active;
    let hoverTimer;
    let chatAccess = 'idle';
    let preconnected = false;

    const targetOf = button => button.closest('[data-self]') ? {me: true} : {name: button.dataset.name};

    function loadContact(target) {
        const key = target.me ? 'me' : 'name:' + target.name;
        const cached = contacts.get(key);
        if (cached && cached.expires > performance.now()) return cached.promise;
        const entry = {expires: Infinity};
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 12000);
        const discard = () => { if (contacts.get(key) === entry) contacts.delete(key); };
        entry.promise = post('participant-contact', target, controller.signal).then(data => {
            if (data.success) entry.expires = performance.now() + 60000;
            else discard();
            return data;
        }, error => { discard(); throw error; }).finally(() => clearTimeout(timeout));
        contacts.set(key, entry);
        if (contacts.size > 64) contacts.delete(contacts.keys().next().value);
        return entry.promise;
    }

    async function post(endpoint, body, signal) {
        const response = await fetch('/innovation/api/' + endpoint, {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), signal
        });
        return response.json();
    }

    function position() {
        if (!dialog.open || !active) return;
        const anchor = active.button.getBoundingClientRect();
        const {offsetWidth: w, offsetHeight: h} = dialog;
        const space = innerWidth - anchor.right;
        const left = space > w + 20 ? anchor.right + 8 : anchor.left - w - 8;
        const center = innerWidth <= 520 || left < 12;
        dialog.style.left = (center ? (innerWidth - w) / 2 : left) + 'px';
        dialog.style.top = Math.max(12, Math.min(innerHeight - h - 12,
            center ? (innerHeight - h) / 2 : anchor.top - 96)) + 'px';
    }

    function prepareChat(appID) {
        const tt = window.tt;
        if (chatAccess !== 'idle' || !appID || !tt?.enterChat) return;
        chatAccess = 'pending';
        const success = () => { chatAccess = 'ready'; };
        const fail = () => { chatAccess = 'unavailable'; };
        const legacy = () => {
            if (!tt.requestAuthCode) return fail();
            try { tt.requestAuthCode({appId: appID, success, fail}); } catch { fail(); }
        };
        if (!tt.requestAccess) return legacy();
        try {
            // No extra scopes or code exchange. Only an unsupported API (103)
            // may fall back to the old login API, never a denial.
            tt.requestAccess({
                appID, scopeList: [], success,
                fail: error => error?.errno === 103 ? legacy() : fail()
            });
        } catch { fail(); }
    }

    async function prepareNative() {
        const bridge = window.InnovationFeishuRecorder;
        if (!bridge?.isClient) return false;
        try {
            return await bridge.authorize(async (endpoint, options) => {
                const config = await (await fetch('/innovation/api/voice/config')).json();
                options.headers['X-Voice-CSRF'] = config.csrf;
                const result = await (await fetch('/innovation/api/voice/' + endpoint, options)).json();
                if (!result.success) throw new Error();
                return result;
            });
        } catch { return false; }
    }

    async function openNative(contact, authorization) {
        try {
            // A cold SDK must not hold up the card or open a native popup much later.
            let timer;
            let ready;
            try {
                ready = await Promise.race([
                    authorization.then(appID => {
                        if (appID === false || active !== contact || !dialog.open || contact.chat) return false;
                        prepareChat(appID);
                        return true;
                    }),
                    new Promise(resolve => { timer = setTimeout(() => resolve(false), 1200); })
                ]);
            } finally { clearTimeout(timer); }
            if (!ready) return false;
            if (active !== contact || !dialog.open || contact.chat || !window.tt?.enterProfile) return false;
            const rect = contact.button.getBoundingClientRect();
            return await new Promise(resolve => {
                const timeout = setTimeout(() => resolve(false), 3000);
                const done = ok => { clearTimeout(timeout); resolve(ok); };
                window.tt.enterProfile({
                    openid: contact.open_id, left: Math.round(Math.max(0, Math.min(innerWidth - 320, rect.right + 6))),
                    top: Math.round(Math.max(0, Math.min(innerHeight - 520, rect.top))),
                    success: () => done(true), fail: () => done(false)
                });
            });
        } catch { return false; }
    }

    function openChat(event) {
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
            event.shiftKey || event.altKey) return;
        const contact = active;
        if (!dialog.open || !contact?.open_id || contact.chat === 'opening') {
            event.preventDefault();
            return;
        }
        // Preserve the original, user-initiated link when the bridge is cold or unavailable.
        if (chatAccess !== 'ready' || !window.tt?.enterChat || contact.chat === 'link') {
            contact.chat = 'link';
            dialog.close();
            return;
        }
        event.preventDefault();
        contact.chat = 'opening';
        const url = event.currentTarget.href;
        status.textContent = '正在打开飞书会话…';
        const finish = result => {
            clearTimeout(timer);
            if (active !== contact || !dialog.open || contact.chat !== 'opening') return;
            contact.chat = 'link';
            if (result === 'success') {
                dialog.close();
            } else if (result === 'fail' && navigator.userActivation?.isActive) {
                window.open(url, '_blank', 'noopener,noreferrer');
                dialog.close();
            } else {
                // A missing callback is ambiguous. Never launch a second window on a timer.
                status.textContent = '若会话未打开，请再点一次「消息」使用飞书链接。';
            }
        };
        const timer = setTimeout(() => finish('timeout'), 3000);
        try {
            window.tt.enterChat({
                openid: contact.open_id,
                success: () => finish('success'), fail: () => finish('fail')
            });
        } catch { finish('fail'); }
    }

    function showDetails(contact, data) {
        name.textContent = data.nickname && !data.name.includes(data.nickname)
            ? data.nickname + '（' + data.name + '）' : data.name;
        if (data.avatar) {
            const photo = new Image();
            photo.alt = '';
            photo.referrerPolicy = 'no-referrer';
            photo.onload = () => { if (active === contact) avatar.replaceChildren(photo); };
            photo.src = data.avatar;
        }
        dialog.querySelectorAll('a').forEach(link => { link.href = data.chat_url; });
        if (!preconnected && chatAccess !== 'ready') {
            // Warm only the AppLink origin. Never prefetch a person's chat URL.
            const link = document.createElement('link');
            link.rel = 'preconnect';
            link.href = new URL(data.chat_url).origin;
            document.head.append(link);
            preconnected = true;
        }
        find('#contactDepartment').textContent = data.department || '未填写';
        find('#contactCity').textContent = data.city || '未填写';
        const leader = find('#contactLeader');
        leader.replaceChildren();
        if (data.leader) {
            const holder = document.createElement('span');
            holder.dataset.person = data.leader;
            holder.dataset.avatar = data.leader_avatar;
            leader.append(holder);
        } else leader.textContent = '未设置';
        contact.noteKey = 'innovation:note:' + dialog.dataset.viewer + ':' + data.open_id;
        note.value = '';
        hint.hidden = true;
        try { note.value = localStorage.getItem(contact.noteKey) || ''; } catch {}
        call.hidden = busy.hidden = true;
        calendar.textContent = '查看日程';
        calendar.setAttribute('aria-expanded', 'false');
        status.textContent = '';
        content.hidden = false;
        position();
    }

    async function show(button) {
        const target = targetOf(button);
        const contact = {button: dialog.contains(button) ? active.button : button, target};
        active = contact;
        content.hidden = true;
        avatar.replaceChildren();
        avatar.dataset.initial = Array.from(button.dataset.name)[0];
        const thumbnail = button.querySelector('.proposal-avatar img');
        if (thumbnail) avatar.append(thumbnail.cloneNode());
        window.showParticipantEmblem(button, find('#contactEmblem'));
        name.textContent = button.dataset.name;
        status.textContent = '正在加载飞书名片…';
        if (!dialog.open) {
            // Keep keyboard focus inside an existing Bootstrap modal.
            (button.closest('.modal.show, dialog[open]') || document.body).append(dialog);
            dialog.showModal();
        }
        position();
        try {
            const authorization = prepareNative();
            const data = await loadContact(target);
            if (active !== contact || !dialog.open) return;
            if (!data.success) {
                status.textContent = data.message || '暂时无法查看名片。';
                return;
            }
            contact.open_id = data.open_id;
            showDetails(contact, data);
            const opened = await openNative(contact, authorization);
            if (active !== contact || !dialog.open || contact.chat) return;
            if (opened) dialog.close();
        } catch {
            if (active === contact) status.textContent = '暂时无法加载飞书名片，请稍后重试。';
        } finally { position(); }
    }

    document.addEventListener('click', event => {
        const button = event.target.closest('button.proposal-person');
        if (!button) return;
        event.stopPropagation();
        show(button);
    }, true);
    document.addEventListener('pointerover', event => {
        if (event.pointerType !== 'mouse') return;
        const button = event.target.closest('button.proposal-person');
        if (!button || button.contains(event.relatedTarget)) return;
        clearTimeout(hoverTimer);
        hoverTimer = setTimeout(() => loadContact(targetOf(button)).catch(() => {}), 160);
    });
    document.addEventListener('pointerout', event => {
        const button = event.target.closest('button.proposal-person');
        if (button && !button.contains(event.relatedTarget)) clearTimeout(hoverTimer);
    });
    document.addEventListener('focusin', event => {
        const button = event.target.closest('button.proposal-person');
        if (button) loadContact(targetOf(button)).catch(() => {});
    });
    dialog.querySelectorAll('a').forEach(link => link.addEventListener('click', openChat));
    find('.person-close').addEventListener('click', () => dialog.close());
    dialog.addEventListener('keydown', event => event.stopPropagation());
    dialog.addEventListener('click', event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        active?.button.focus({preventScroll: true});
        active = null;
        document.body.append(dialog);
    });
    window.addEventListener('resize', position);
    if (window.ResizeObserver) new ResizeObserver(position).observe(dialog);
    dialog.querySelectorAll('[data-call]').forEach(button => button.addEventListener('click', () => {
        const type = button.dataset.call;
        call.hidden = !call.hidden && call.dataset.type === type;
        call.dataset.type = type;
        call.querySelector('span').textContent = '进入飞书会话后，在右上角选择「' + type + '通话」。';
        position();
    }));
    calendar.addEventListener('click', async () => {
        const contact = active;
        busy.hidden = !busy.hidden;
        calendar.setAttribute('aria-expanded', String(!busy.hidden));
        calendar.textContent = busy.hidden ? '查看日程' : '收起日程';
        if (busy.hidden) return;
        busy.textContent = '正在查询今日忙闲…';
        try {
            const data = await post('participant-schedule', {...contact.target, open_id: contact.open_id});
            if (contact !== active) return;
            busy.textContent = !data.success ? data.message : data.busy.length
                ? '今日忙碌（北京时间） ' + data.busy.join('、') : '今日暂无忙碌时段（北京时间）';
        } catch {
            if (contact === active) busy.textContent = '暂时无法读取日程。';
        }
    });
    note.addEventListener('focus', () => {
        hint.textContent = '仅保存在此浏览器';
        hint.hidden = false;
    });
    note.addEventListener('input', () => {
        try {
            if (note.value.trim()) localStorage.setItem(active.noteKey, note.value);
            else localStorage.removeItem(active.noteKey);
            hint.textContent = '已保存到此浏览器';
        } catch { hint.textContent = '浏览器未允许保存备注'; }
    });
})();
