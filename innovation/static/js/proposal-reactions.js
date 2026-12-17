// Shared by the standard and compact proposal lists.
const ProposalReactions = (() => {
    const writes = new Map();
    const snapshots = new WeakMap();
    const reads = new WeakMap();

    function controls(id, openEmpty = false) {
        return `
            <button type="button" id="like-button-${id}" class="proposal-like" disabled
                    aria-pressed="false" aria-label="正在加载点赞状态">
                <span class="like-heart" aria-hidden="true">
                    <svg viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round">
                        <path d="M12 21S2 15 2 8.5C2 3 8 1 12 6c4-5 10-3 10 2.5C22 15 12 21 12 21Z"/>
                    </svg>
                </span>
                <span class="like-label">点赞</span>
                <span class="like-count" id="like-count-${id}">–</span>
            </button>
            <button type="button" class="proposal-comments-toggle" id="comment-toggle-${id}"
                    aria-expanded="false" aria-controls="comments-panel-${id}" title="展开评论"
                    onclick="ProposalReactions.toggleComments(${id})">
                <i class="bi bi-chat-dots" aria-hidden="true"></i>
                评论<b>–</b><i class="bi bi-chevron-down" aria-hidden="true"></i>
            </button>
            <div class="like-meta">
                <span class="like-feedback" role="status"></span>
                <span class="like-people" id="like-users-${id}" role="group" aria-label="点赞人"></span>
            </div>
            <div id="comments-panel-${id}" class="innovation-comment-panel" ${openEmpty ? 'data-open-empty' : ''} hidden>
                <div id="comments-${id}" class="comment-list"></div>
                <form class="comment-composer" aria-label="发表评论">
                    <textarea rows="1" id="comment-input-${id}" aria-label="评论内容" placeholder="写下你的评论…"
                              aria-keyshortcuts="Control+Enter Meta+Enter"></textarea>
                    <div class="comment-attachment" id="comment-image-preview-${id}" hidden>
                        <img alt="待发送的图片">
                        <button type="button" aria-label="移除评论图片" title="移除图片"><i class="bi bi-x-lg" aria-hidden="true"></i></button>
                    </div>
                    <div class="comment-tools">
                        <label class="comment-attach" title="添加评论图片">
                            <i class="bi bi-image" aria-hidden="true"></i>
                            <input type="file" id="comment-image-${id}" aria-label="添加评论图片" accept="image/*">
                        </label>
                        <button type="submit" class="comment-send" aria-label="提交评论" title="发送评论（Ctrl / ⌘ + Enter）" disabled>
                            <i class="bi bi-send" aria-hidden="true"></i><span>发送</span>
                        </button>
                    </div>
                </form>
                <div class="comment-feedback" role="status"></div>
            </div>`;
    }

    function paintButton(button, liked, count) {
        const label = liked ? '已点赞' : '点赞';
        button.setAttribute('aria-pressed', String(liked));
        button.setAttribute('aria-label', `${liked ? '取消点赞' : '点赞'}，${count} 人点赞`);
        button.title = liked ? '再次点击取消点赞' : '点赞';
        button.querySelector('.like-label').textContent = label;
        button.querySelector('.like-count').textContent = count;
    }

    function paintPeople(container, names) {
        const limit = 3;
        const expanded = container.querySelector('[aria-expanded="true"]') !== null;
        container.innerHTML = names.map(proposalPerson).join('');
        if (names.length <= limit) return;
        const others = Array.from(container.children).slice(limit);
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'like-more';
        function expand(open) {
            others.forEach(person => person.hidden = !open);
            more.textContent = open ? '收起' : `+${others.length}`;
            more.setAttribute('aria-expanded', String(open));
            more.setAttribute('aria-label', open ? '收起点赞人' : `查看其余 ${others.length} 位点赞人`);
        }
        expand(expanded);
        more.onclick = () => expand(more.getAttribute('aria-expanded') !== 'true');
        container.append(more);
    }

    function apply(id, button, data) {
        const snapshot = {liked: data.mine_like === true, count: Number(data.likes) || 0};
        snapshots.set(button, snapshot);
        paintButton(button, snapshot.liked, snapshot.count);
        paintPeople(document.getElementById(`like-users-${id}`), data.like_users || []);
        button.disabled = false;
        button.onclick = () => {
            if (writes.has(id)) return;
            const task = toggleLike(id, button).finally(() => writes.delete(id));
            writes.set(id, task);
        };
    }

    async function toggleLike(id, button) {
        const previous = snapshots.get(button);
        const liked = !previous.liked;
        const feedback = button.closest('.innovation-proposal-reactions').querySelector('.like-feedback');
        feedback.textContent = '';
        button.setAttribute('aria-busy', 'true');
        paintButton(button, liked, Math.max(0, previous.count + (liked ? 1 : -1)));
        if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
            button.dataset.motion = liked ? 'like' : 'undo';
        }
        try {
            const {data} = await axios.post('/innovation/api/react', {id: Number(id), like: liked}, {timeout: 10000});
            if (!data.success || typeof data.mine_like !== 'boolean') throw new Error();
            if (button.isConnected) apply(id, button, data);
        } catch {
            if (!button.isConnected) return;
            delete button.dataset.motion;
            paintButton(button, previous.liked, previous.count);
            feedback.textContent = liked ? '点赞失败，请重试' : '取消失败，请重试';
        } finally {
            button.removeAttribute('aria-busy');
        }
    }

    // Only bind editors that are opened. Collapsing a thread keeps its draft and file intact.
    function prepareComposer(id, panel) {
        const form = panel.querySelector('form');
        if (form.onsubmit) return;
        const input = form.querySelector('textarea');
        const file = form.querySelector('input[type="file"]');
        const preview = form.querySelector('.comment-attachment');
        const remove = preview.querySelector('button');
        const send = form.querySelector('.comment-send');
        const feedback = panel.querySelector('.comment-feedback');

        function update() {
            input.style.height = 'auto';
            input.style.height = input.scrollHeight + 'px';
            send.disabled = input.readOnly || !(input.value.trim() || file.files.length);
        }
        input.oninput = () => {
            feedback.textContent = '';
            update();
        };
        input.onkeydown = event => {
            if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing && !event.repeat) {
                event.preventDefault();
                if (!send.disabled) form.requestSubmit();
            }
        };
        function refreshPreview() {
            feedback.textContent = '';
            const selected = file.files[0];
            preview.hidden = !selected;
            const image = preview.querySelector('img');
            image.removeAttribute('src');
            update();
            if (!selected) return;
            const reader = new FileReader();
            reader.onload = () => {
                if (selected === file.files[0]) image.src = reader.result;
            };
            reader.readAsDataURL(selected);
        }
        file.onchange = refreshPreview;
        remove.onclick = () => {
            file.value = '';
            refreshPreview();
            input.focus({preventScroll: true});
        };
        form.onsubmit = async event => {
            event.preventDefault();
            if (send.disabled) return;
            const body = new FormData();
            body.append('id', id);
            if (input.value.trim()) body.append('comment', input.value.trim());
            if (file.files.length) body.append('image', file.files[0]);
            feedback.textContent = '';
            input.readOnly = file.disabled = remove.disabled = send.disabled = true;
            form.setAttribute('aria-busy', 'true');
            send.querySelector('span').textContent = '发送中';
            try {
                const {data} = await axios.post('/innovation/api/react', body);
                if (!form.isConnected) return;
                if (!data.success) {
                    feedback.textContent = data.message || '评论发送失败，请重试';
                    return;
                }
                form.reset();
                refreshPreview();
                await load(id, true);
            } catch (error) {
                feedback.textContent = error.response?.data?.message || '评论发送失败，请重试';
            } finally {
                input.readOnly = file.disabled = remove.disabled = false;
                form.removeAttribute('aria-busy');
                send.querySelector('span').textContent = '发送';
                update();
            }
        };
    }

    function setCommentsExpanded(id, expanded) {
        const panel = document.getElementById(`comments-panel-${id}`);
        const button = document.getElementById(`comment-toggle-${id}`);
        panel.hidden = !expanded;
        button.setAttribute('aria-expanded', String(expanded));
        button.title = expanded ? '收起评论' : '展开评论';
        if (expanded) prepareComposer(id, panel);
    }

    function toggleComments(id) {
        const panel = document.getElementById(`comments-panel-${id}`);
        panel.dataset.userToggled = 'true';
        setCommentsExpanded(id, panel.hidden);
        if (!panel.hidden && !panel.querySelector('.proposal-comment')) {
            const input = panel.querySelector('textarea');
            input.focus({preventScroll: true});
            input.closest('form').scrollIntoView({block: 'nearest', inline: 'nearest'});
        }
    }

    function renderComments(id, rows) {
        const comments = rows.filter(item =>
            item && (String(item.comment || '').trim() || String(item.image_url || '').trim())
        );
        const panel = document.getElementById(`comments-panel-${id}`);
        const list = document.getElementById(`comments-${id}`);
        document.querySelector(`#comment-toggle-${id} b`).textContent = comments.length;
        panel.querySelector('textarea').placeholder = comments.length ? '写下你的评论…' : '写下第一条评论…';
        list.replaceChildren();
        for (const item of comments) {
            const row = document.createElement('div');
            row.className = 'proposal-comment';
            row.innerHTML = proposalPerson(item.operator);
            const time = document.createElement('time');
            time.textContent = String(item.time || '').replace(/^(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d$/, '$1');
            time.title = item.time || '';
            row.append(time);
            if (item.comment) {
                const message = document.createElement('p');
                message.textContent = item.comment.trim();
                row.append(message);
            }
            if (item.image_url) {
                const link = document.createElement('a');
                link.href = item.image_url;
                link.target = '_blank';
                link.rel = 'noopener';
                const image = new Image();
                image.src = item.image_url;
                image.alt = '查看评论图片';
                link.append(image);
                row.append(link);
            }
            list.append(row);
        }
        if (panel.dataset.userToggled !== 'true') {
            setCommentsExpanded(id, comments.length > 0 || panel.hasAttribute('data-open-empty'));
        }
    }

    async function load(id, afterSend = false) {
        id = String(id);
        const button = document.getElementById(`like-button-${id}`);
        if (!button) return;
        const request = Symbol();
        reads.set(button, request);
        // A refresh during a write must read its result, not the pre-click state.
        if (writes.has(id)) await writes.get(id);
        if (!button.isConnected || reads.get(button) !== request) return;
        const before = snapshots.get(button);
        try {
            const {data} = await axios.get('/innovation/api/react/stats', {params: {id}, timeout: 10000});
            if (!button.isConnected || reads.get(button) !== request) return;
            if (!data.success) throw new Error();
            // A late comment refresh must never undo a newer like.
            if (!writes.has(id) && snapshots.get(button) === before) apply(id, button, data);
            renderComments(id, data.comments || []);
        } catch {
            if (!button.isConnected || reads.get(button) !== request) return;
            if (afterSend) {
                document.querySelector(`#comments-panel-${id} .comment-feedback`).textContent = '评论已发送，刷新列表后可查看';
                return;
            }
            if (snapshots.has(button)) return;
            button.disabled = false;
            button.setAttribute('aria-label', '重新加载点赞和评论');
            button.querySelector('.like-label').textContent = '重试';
            button.onclick = () => {
                button.disabled = true;
                load(id);
            };
        }
    }

    return {controls, load, toggleComments};
})();
