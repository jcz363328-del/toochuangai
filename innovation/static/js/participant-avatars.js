(() => {
    const tiers = JSON.parse(document.getElementById('innovationEmblems').textContent);
    const svgNS = 'http://www.w3.org/2000/svg';

    // Keep the two queues independent. Slow Feishu lookups must not delay ranks.
    function batchLoader(endpoint, select, render) {
        const pending = new Map();
        const cache = new Map();
        let timer;

        async function flush() {
            const keys = Array.from(pending.keys()).filter(k => !pending.get(k).loading).slice(0, 20);
            if (!keys.length) return;
            keys.forEach(k => { pending.get(k).loading = true; });
            try {
                const response = await fetch('/innovation/api/' + endpoint, {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({names: keys.filter(Boolean), me: keys.includes('')})
                });
                if (!response.ok) return;
                const data = await response.json();
                for (const key of keys) {
                    const value = select(data, key);
                    if (typeof value !== 'string' || !value) continue;
                    cache.set(key, value);
                    pending.get(key).nodes.forEach(node => render(node, value));
                }
            } catch {
                // The initials and name remain usable even if a lookup fails.
            } finally {
                keys.forEach(k => pending.delete(k));
                if (pending.size) schedule();
            }
        }

        function schedule() {
            clearTimeout(timer);
            timer = setTimeout(flush, 60);
        }

        return (key, node) => {
            if (key.length > 80) return;
            if (cache.has(key)) return render(node, cache.get(key));
            if (!pending.has(key)) pending.set(key, {nodes: new Set()});
            pending.get(key).nodes.add(node);
            schedule();
        };
    }

    function paint(node, url) {
        if (!url.startsWith('https://') || !node.isConnected) return;
        const image = new Image();
        image.alt = '';
        image.referrerPolicy = 'no-referrer';
        image.onload = () => { if (node.isConnected) node.replaceChildren(image); };
        image.src = url;
    }

    function paintEmblem(slot, key) {
        const index = tiers.findIndex(tier => tier[1] === key);
        if (!slot.isConnected || index < 0) return;
        const [upper, code, label] = tiers[index];
        const interval = !index ? '前 ' + upper + '%' : upper === 100 ? '其余成员' : tiers[index - 1][0] + '%–' + upper + '%';
        const icon = document.createElementNS(svgNS, 'svg');
        icon.setAttribute('role', 'img');
        icon.setAttribute('aria-label', label);
        const symbol = document.createElementNS(svgNS, 'use');
        symbol.setAttribute('href', '#innovation-star-' + code);
        icon.append(symbol);
        slot.title = label + ' · ' + interval;
        slot.dataset.tier = code;
        slot.replaceChildren(icon);
        const button = slot.closest('.proposal-person');
        const targetId = button?.closest('[data-person]')?.dataset.emblemTarget;
        const target = targetId && document.getElementById(targetId);
        if (target) {
            // Separate the readable tier from the contact button in tabular layouts.
            icon.setAttribute('aria-hidden', 'true');
            target.replaceChildren(slot);
            slot.append(label);
        } else if (button) {
            button.setAttribute('aria-label', button.title + '，' + label);
        } else {
            slot.append(label);
        }
    }

    const photos = batchLoader('participant-avatars', (data, key) => key ? data.avatars?.[key] : data.me, paint);
    const emblems = batchLoader('participant-emblems', (data, key) => data.emblems?.[key], paintEmblem);

    function personKey(button) {
        return button.closest('[data-self]') ? '' : button.dataset.name;
    }

    window.showParticipantEmblem = (button, container) => {
        const slot = document.createElement('span');
        slot.className = 'person-emblem';
        container.replaceChildren(slot);
        emblems(personKey(button), slot);
    };

    function enqueue(icons) {
        const key = personKey(icons.closest('.proposal-person'));
        const supplied = icons.closest('[data-person]').dataset.avatar;
        const avatar = icons.querySelector('.proposal-avatar');
        if (supplied?.startsWith('https://')) paint(avatar, supplied);
        else photos(key, avatar);
        emblems(key, icons.querySelector('.person-emblem'));
    }

    const observer = window.IntersectionObserver && new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            observer.unobserve(entry.target);
            if (entry.target.isConnected) enqueue(entry.target);
        }
    }, {rootMargin: '160px'});

    // Only fields explicitly marked as people are enhanced, never free-form text.
    function mount(holder) {
        if (holder.dataset.ready) return;
        const name = (holder.dataset.person || holder.textContent).trim();
        if (!name || ['未知', '无', '暂无', '未记录', '未填写', '未知提交人', '未登录', '-', '—'].includes(name)) return;
        holder.dataset.ready = '1';
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'proposal-person';
        button.dataset.name = name;
        button.title = '查看' + name + '的飞书名片';
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-controls', 'participantContact');
        button.setAttribute('aria-label', button.title);
        const avatar = document.createElement('span');
        avatar.className = 'proposal-avatar';
        avatar.setAttribute('aria-hidden', 'true');
        avatar.dataset.initial = Array.from(name)[0];
        const icons = document.createElement('span');
        icons.className = 'person-icons';
        const emblem = document.createElement('span');
        emblem.className = 'person-emblem';
        icons.append(avatar, emblem);
        if (!holder.hasAttribute('data-label-only')) button.append(icons);
        if (!holder.hasAttribute('data-avatar-only')) {
            const label = document.createElement('span');
            label.className = 'person-label';
            label.textContent = name;
            button.append(label);
        }
        holder.replaceChildren(button);
        if (!icons.isConnected) return;
        if (observer) observer.observe(icons);
        else enqueue(icons);
    }

    window.proposalPerson = (value, fallback = '未知') => {
        const name = String(value || '').trim();
        const holder = document.createElement('span');
        if (name) holder.dataset.person = '';
        holder.textContent = name || (typeof fallback === 'string' ? fallback : '未知');
        return holder.outerHTML;
    };

    // Only the timestamped author prefix comes from the handling form.
    // Keep user-entered notes and committee scores as plain text.
    window.proposalNotes = value => {
        const text = String(value || '');
        const parts = document.createElement('span');
        let offset = 0;
        for (const match of text.matchAll(/(\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\]\s*)([^：:;；\[\]\n]{1,50})(?=：)/g)) {
            const author = match[2].trim();
            if (!author || ['委员会打分', '委员会备注'].includes(author)) continue;
            parts.append(text.slice(offset, match.index + match[1].length));
            const person = document.createElement('span');
            person.dataset.person = '';
            person.textContent = author;
            parts.append(person);
            offset = match.index + match[0].length;
        }
        parts.append(text.slice(offset));
        return parts.innerHTML;
    };

    function field(input) {
        const wrap = document.createElement('div');
        wrap.className = 'person-field';
        input.before(wrap);
        wrap.append(input);
        const feedback = wrap.nextElementSibling;
        if (feedback?.classList.contains('invalid-feedback')) wrap.append(feedback);
        function sync() {
            const name = input.value.trim();
            if (wrap.dataset.personName === name) return;
            wrap.dataset.personName = name;
            wrap.querySelector('[data-person]')?.remove();
            if (!name) return;
            const holder = document.createElement('span');
            holder.dataset.person = name;
            holder.dataset.avatarOnly = '';
            if (input.readOnly && input.hasAttribute('data-self')) holder.dataset.self = '';
            wrap.append(holder);
            mount(holder);
        }
        input.addEventListener('input', () => {
            wrap.querySelector('[data-person]')?.remove();
            delete wrap.dataset.personName;
        });
        input.addEventListener('change', sync);
        input.form?.addEventListener('reset', () => requestAnimationFrame(sync));
        input.closest('.modal')?.addEventListener('shown.bs.modal', sync);
        sync();
    }

    function scan(root) {
        if (root.nodeType !== Node.ELEMENT_NODE) return;
        if (root.matches('[data-person]')) mount(root);
        root.querySelectorAll('[data-person]:not([data-ready])').forEach(mount);
    }
    document.querySelectorAll('[data-person-input]').forEach(field);
    scan(document.body);
    new MutationObserver(records => {
        for (const record of records) record.addedNodes.forEach(scan);
    }).observe(document.body, {subtree: true, childList: true});
})();
