(() => {
    'use strict';
    const $ = selector => document.querySelector(selector);
    const app = $('.app');
    const input = $('#question');
    const send = $('#send');
    const log = $('#messages');
    const conversation = $('#conversation');
    const library = $('#library');
    const manage = $('#manage');
    const mobile = matchMedia('(max-width: 800px)');
    const identity = document.body.dataset.historyKey;
    // Never include turns saved by the old, local-only preview in a real request.
    const storageKey = 'tc:chat:spark:' + identity;
    const endpoint = '/api/dashboard/ai-chat';
    const headers = {'X-Chat-Identity': identity};
    const connection = $('#connection');
    let checking;
    function status(state, label, detail = '') {
        connection.dataset.state = state;
        connection.querySelector('span').textContent = label;
        connection.title = detail || '重新检测模型服务';
    }
    async function checkService() {
        if (running || checking) return;
        const probe = new AbortController();
        checking = probe;
        const timeout = setTimeout(() => probe.abort(), 22000);
        status('checking', '检测中');
        try {
            const response = await fetch(endpoint + '/status', {headers, signal: probe.signal, redirect: 'error'});
            const data = await response.json();
            if (probe !== checking) return;
            if (response.ok && data.available) status('ready', '已连接');
            else {
                status('offline', '重新连接', data.message);
                notify(data.message || '模型服务暂不可用');
            }
        } catch {
            if (probe === checking) status('offline', '重新连接');
        } finally {
            clearTimeout(timeout);
            if (probe === checking) checking = null;
        }
    }
    connection.onclick = checkService;
    window.addEventListener('online', checkService);
    window.addEventListener('offline', () => status('offline', '重新连接'));
    $('#notice').onclick = () => $('#privacy').showModal();
    $('#closePrivacy').onclick = () => $('#privacy').close();

    const examples = [
        {
            label: '润色文案', title: '润色周报提交通知', icon: 'write',
            prompt: '帮我把这条通知改得简洁、友好：请各位同事在周五下班之前把本周工作进度发到群里，方便统一整理，谢谢大家。',
        },
        {
            label: '翻译文本', title: '补发商品的英文客服回复', icon: 'translate',
            prompt: '把这句客服回复翻译成自然、礼貌的英文：您好，补发的商品已寄出，我们会在物流更新后第一时间把单号发给您。',
        },
        {
            label: '数据分析', title: '店铺转化率对比分析', icon: 'chart',
            prompt: '上周店铺有 8,000 次访问、240 笔订单，本周有 10,000 次访问、260 笔订单。请对比两周的转化率，给出下一步建议。',
        },
        {
            label: '编写代码', title: '用 Python 去重商品编号', icon: 'code',
            prompt: '请写一个 Python 函数，按原顺序去掉列表里的重复商品编号，附上使用示例。',
        },
        {
            label: '整理会议纪要', title: '商品上架会议待办', icon: 'write',
            prompt: '把这段会议记录整理成待办清单：运营周三确认主推款，设计周五交付主图，商品组下周一完成上架检查。',
        },
        {
            label: '创新提案', title: '库存核对自动化提案', icon: 'chart',
            prompt: '每天都要手动核对多个表格中的商品库存。请帮我把这个问题写成一条创新提案。',
        }
    ];

    function element(tag, className, label) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (label) node.textContent = label;
        return node;
    }
    function icon(name) {
        const svg = $('#expand .icon').cloneNode(true);
        svg.querySelector('use').setAttribute('href', '#icon-' + name);
        svg.classList.add(name);
        return svg;
    }
    function tool(label, symbol) {
        const button = element('button', 'square');
        button.type = 'button';
        button.title = label;
        button.setAttribute('aria-label', label);
        button.append(icon(symbol));
        return button;
    }
    let toastTimer;
    function notify(message) {
        clearTimeout(toastTimer);
        $('#toast').textContent = message;
        toastTimer = setTimeout(() => { $('#toast').textContent = ''; }, 2400);
    }

    let threads = [];
    let current = null;
    let running = null;
    let emptyDraft = '';
    try {
        const saved = JSON.parse(sessionStorage.getItem(storageKey));
        if (Array.isArray(saved?.threads)) {
            threads = saved.threads;
            current = threads.find(item => item.id === saved.selected) || null;
        }
    } catch { /* Storage can be blocked in embedded browsers. */ }
    function save() {
        try {
            sessionStorage.setItem(storageKey, JSON.stringify({threads, selected: current?.id}));
        } catch {
            notify('无法暂存对话，请在刷新前复制重要内容。');
        }
    }
    function updateInput() {
        input.style.height = 'auto';
        input.style.height = input.scrollHeight + 'px';
        input.readOnly = !!running;
        $('#attach').disabled = !!running;
        connection.disabled = !!running;
        send.disabled = !running && !input.value.trim();
        const label = running ? '停止生成' : '发送';
        send.title = label;
        send.setAttribute('aria-label', label);
        send.querySelector('use').setAttribute('href', running ? '#icon-stop' : '#icon-send');
        $('#keyHint').textContent = running ? '正在生成' : 'Enter 发送 · Shift + Enter 换行';
    }
    function insert(text) {
        if (running) return notify('请等待回复完成或先停止生成');
        const value = input.value.trim() ? input.value + '\n' + text : text;
        if (value.length > input.maxLength) {
            notify('超过 16,000 字，请分段导入');
            return;
        }
        input.value = value;
        updateInput();
        input.focus();
        input.setSelectionRange(value.length, value.length);
    }
    function setSidebar(visible) {
        if (mobile.matches) {
            app.classList.toggle('open', visible);
            $('main').inert = visible;
        } else {
            app.classList.toggle('folded', !visible);
        }
        (visible ? $('#collapse') : $('#expand')).focus();
    }
    function closeDrawer() {
        if (app.classList.contains('open')) setSidebar(false);
    }
    $('#expand').onclick = () => setSidebar(true);
    $('#collapse').onclick = () => setSidebar(false);
    $('#scrim').onclick = closeDrawer;
    mobile.addEventListener('change', () => {
        app.classList.remove('open');
        $('main').inert = false;
    });

    function renderHistory() {
        $('#currentTitle').textContent = current?.title || '新对话';
        $('#noHistory').hidden = threads.length > 0;
        $('#threads').replaceChildren(...threads.map(thread => {
            const row = element('div', thread === current ? 'thread selected' : 'thread');
            const open = element('button');
            open.title = thread.title;
            open.append(icon('message'), element('span', '', thread.title));
            open.onclick = () => selectThread(thread);
            if (thread === current) open.setAttribute('aria-current', 'true');
            const edit = tool('管理对话', 'more');
            edit.onclick = () => editThread(thread);
            row.append(open, edit);
            return row;
        }));
    }
    function editThread(thread) {
        const name = $('#threadTitle');
        const remove = $('#remove');
        name.value = thread.title;
        remove.lastChild.textContent = '删除对话';
        remove.onclick = () => {
            if (remove.textContent !== '确认删除') {
                remove.lastChild.textContent = '确认删除';
                return;
            }
            manage.close();
            threads = threads.filter(item => item !== thread);
            if (current === thread) selectThread(null);
            else { renderHistory(); save(); }
            notify('对话已删除');
        };
        $('#manageForm').onsubmit = event => {
            event.preventDefault();
            if (!name.value.trim()) { name.focus(); return; }
            thread.title = name.value.trim();
            manage.close();
            renderHistory();
            save();
        };
        manage.showModal();
        name.select();
    }
    $('#closeManage').onclick = () => manage.close();

    function openLibrary(isPrompt) {
        const query = $('#query');
        $('#dialogTitle').textContent = isPrompt ? '提示词库' : '搜索对话';
        query.value = '';
        query.placeholder = isPrompt ? '查找提示词' : '搜索标题或消息内容';
        function results() {
            const term = query.value.trim().toLowerCase();
            const items = isPrompt ? examples : threads;
            const list = [];
            for (const item of items) {
                const title = isPrompt ? item.label : item.title;
                const preview = isPrompt ? item.prompt :
                    (item.messages.find(msg => msg.text.toLowerCase().includes(term)) || item.messages[0]).text;
                if (!(title + '\n' + preview).toLowerCase().includes(term)) continue;
                const button = element('button', 'result');
                const summary = element('span');
                summary.append(element('strong', '', title), element('small', '', preview));
                button.append(icon(item.icon || 'message'), summary);
                button.onclick = () => {
                    library.close();
                    closeDrawer();
                    if (isPrompt) insert(item.prompt);
                    else selectThread(item);
                };
                list.push(button);
            }
            if (!list.length) list.push(element('p', '', items.length ? '没有找到匹配项' : '还没有对话记录'));
            $('#results').replaceChildren(...list);
        }
        query.oninput = results;
        query.onkeydown = event => {
            if (!event.isComposing && event.key === 'Enter') {
                event.preventDefault();
                $('#results button')?.click();
            }
        };
        results();
        library.showModal();
        query.focus();
    }
    $('#prompts').onclick = () => openLibrary(true);
    $('#findChat').onclick = () => openLibrary(false);
    $('#closeLibrary').onclick = () => library.close();
    if (/Mac|iPhone|iPad/.test(navigator.platform)) $('kbd').textContent = '⌘ K';
    document.addEventListener('keydown', event => {
        if (event.isComposing || library.open || manage.open) return;
        if (event.key === 'Escape') closeDrawer();
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
            event.preventDefault();
            openLibrary(false);
        }
    });
    for (const item of examples.slice(0, 4)) {
        const button = element('button', '', item.label);
        button.prepend(icon(item.icon));
        button.onclick = () => insert(item.prompt);
        $('#suggestions').append(button);
    }
    $('#attach').onclick = () => $('#textFile').click();
    $('#textFile').onchange = async event => {
        const file = event.target.files[0];
        event.target.value = '';
        if (!file) return;
        if (!/\.(txt|md|csv)$/i.test(file.name)) return notify('请选择 TXT、Markdown 或 CSV 文本文件');
        if (file.size > 64000) return notify('文件过大，请分段粘贴文字');
        const target = current;
        try {
            const text = await file.text();
            if (target !== current) return;
            if (!text.trim()) return notify('文件内容为空');
            if (/[\0\uFFFD]/.test(text)) return notify('请使用 UTF-8 编码的文本文件');
            insert(text);
        } catch { notify('无法读取，请直接粘贴文字'); }
    };

    // Use the local lexer only. Build the allowed DOM ourselves: no remote images,
    // executable model HTML, or automatic requests to URLs found in a reply.
    const markdownOptions = {gfm: true, breaks: true};
    function answerTable(token, streaming) {
        const wrapper = element('div', 'answer-table');
        const table = element('table');
        const head = table.createTHead();
        const body = table.createTBody();
        function addRow(section, cells, partial) {
            const row = section.insertRow();
            for (const cell of cells) {
                const node = element(cell.header ? 'th' : 'td');
                if (cell.header) node.scope = 'col';
                if (cell.align) node.className = 'align-' + cell.align;
                appendTokens(node, cell.tokens, partial);
                row.append(node);
            }
        }
        addRow(head, token.header, false);
        token.rows.forEach((cells, i) => addRow(body, cells, streaming && i === token.rows.length - 1));
        wrapper.append(table);
        return wrapper;
    }

    function appendTokens(parent, tokens, streaming) {
        for (const token of tokens) {
            const partial = streaming && token === tokens.at(-1);
            let node;
            switch (token.type) {
                case 'space': continue;
                case 'paragraph': node = element('p'); break;
                case 'heading': node = element('h' + Math.min(6, token.depth + 1)); break;
                case 'strong': case 'em': case 'del': case 'blockquote':
                    node = element(token.type);
                    break;
                case 'list':
                    node = element(token.ordered ? 'ol' : 'ul');
                    if (token.ordered) node.start = token.start;
                    appendTokens(node, token.items, partial);
                    parent.append(node);
                    continue;
                case 'list_item': node = element('li'); break;
                case 'table': parent.append(answerTable(token, partial)); continue;
                case 'code': {
                    const block = element('pre');
                    block.append(element('code', '', token.text));
                    parent.append(element('div', 'language', token.lang || '代码'), block);
                    continue;
                }
                case 'codespan': parent.append(element('code', '', token.text)); continue;
                case 'hr': case 'br': parent.append(element(token.type)); continue;
                case 'html':
                    for (const part of token.raw.split(/(<br\s*\/?>)/i)) {
                        parent.append(/^<br\s*\/?>$/i.test(part) ? element('br') : part);
                    }
                    continue;
                case 'link':
                    appendTokens(parent, token.tokens, partial);
                    if (token.href !== token.text) parent.append(' (' + token.href + ')');
                    continue;
                case 'text':
                    if (token.tokens) appendTokens(parent, token.tokens, partial);
                    else {
                        // An SSE chunk can end in the middle of a bold span or a break.
                        const text = partial ? token.text.replace(/<(?:b(?:r\s*\/?)?)?$/i, '')
                            .replace(/\*\*/g, '').replace(/\*$/, '') : token.text;
                        parent.append(text);
                    }
                    continue;
                default:
                    parent.append(token.text ?? token.raw);
                    continue;
            }
            appendTokens(node, token.tokens, partial);
            parent.append(node);
        }
    }

    function answerContent(container, text, streaming = false) {
        if (!text) return;
        const fragment = document.createDocumentFragment();
        try {
            const tokens = window.marked.lexer(text, markdownOptions);
            const last = tokens.at(-1);
            // Until the divider arrives the lexer sees a pipe table as a paragraph.
            if (streaming && last?.type === 'paragraph') {
                const prefix = last.text.replace(/(?:^|\n) *\|[^\n]*(?:\n[ \t|:-]*)?$/, '');
                if (prefix !== last.text) {
                    tokens.pop();
                    if (prefix) tokens.push(...window.marked.lexer(prefix, markdownOptions));
                }
            }
            appendTokens(fragment, tokens, streaming);
        } catch {
            // A parser failure must not interrupt generation or discard the response.
            fragment.replaceChildren(element('p', '', text));
        }
        const offsets = Array.from(container.querySelectorAll('.answer-table, pre'), el => el.scrollLeft);
        container.replaceChildren(fragment);
        if (offsets.some(Boolean)) {
            container.querySelectorAll('.answer-table, pre').forEach((el, i) => { el.scrollLeft = offsets[i] || 0; });
        }
    }

    function assistantRow() {
        const article = element('article', 'assistant');
        const author = element('div', 'author');
        author.append($('.brand-row img').cloneNode(), '图创AI', element('small', '', 'GPT-OSS 120B'));
        article.append(author, element('div', 'answer'));
        return article;
    }
    function messageRow(message) {
        if (message.role === 'user') {
            const user = element('article', 'user');
            user.append(element('p', '', message.text));
            return user;
        }
        const article = assistantRow();
        completeAnswer(article, message);
        return article;
    }
    function completeAnswer(article, message) {
        const content = article.querySelector('.answer');
        if (message.interrupted) article.append(element('div', 'interrupted', message.interrupted));
        if (!message.text) {
            content.replaceChildren();
            return;
        }
        answerContent(content, message.text);
        const copy = tool('复制回复', 'copy');
        copy.onclick = async () => {
            try {
                await navigator.clipboard.writeText(content.innerText);
                copy.replaceChildren(icon('check'));
                setTimeout(() => copy.replaceChildren(icon('copy')), 1600);
                notify('已复制');
            } catch {
                const range = document.createRange();
                range.selectNodeContents(content);
                const selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                notify('文字已选中，请手动复制');
            }
        };
        article.append(copy);
    }
    function showThread() {
        $('main').classList.toggle('active', !!current);
        $('#welcome').hidden = $('#suggestions').hidden = !!current;
        conversation.hidden = !current;
        input.rows = current ? 1 : 2;
        input.placeholder = current ? '继续提问…' : '输入你的问题，或粘贴需要处理的内容…';
        log.replaceChildren(...(current?.messages || []).map(messageRow));
        renderHistory();
        updateInput();
        conversation.scrollTop = conversation.scrollHeight;
    }
    function selectThread(thread) {
        closeDrawer();
        if (thread !== current) {
            stopGeneration();
            if (current) current.draft = input.value;
            else emptyDraft = input.value;
            current = thread;
            input.value = thread ? thread.draft || '' : emptyDraft;
            showThread();
            save();
        }
        if (!mobile.matches) input.focus();
    }
    $('#newChat').onclick = () => selectThread(null);

    function requestBody(messages) {
        // Reserve one slot for the server's system message and keep whole turns.
        const encode = row => JSON.stringify({role: row.role, content: row.text});
        const pieces = [encode(messages.at(-1))];
        const encoder = new TextEncoder();
        let bytes = encoder.encode(pieces[0]).length + 16;
        for (let i = messages.length - 2; i >= 1; i -= 2) {
            if (messages[i].interrupted || !messages[i].text) continue;
            const pair = encode(messages[i - 1]) + ',' + encode(messages[i]);
            bytes += 1 + encoder.encode(pair).length;
            if (bytes > 1024 * 1024 || pieces.length >= 100) {
                notify('长对话仅发送最近的完整问答');
                break;
            }
            pieces.unshift(pair);
        }
        return '{"messages":[' + pieces.join(',') + ']}';
    }

    async function* streamReply(body, signal) {
        const response = await fetch(endpoint, {
            method: 'POST', headers: {...headers, 'Content-Type': 'application/json'},
            body, signal, redirect: 'error'
        });
        if (!response.ok) {
            const error = await response.json().catch(() => ({}));
            throw new Error(error.message || '模型请求失败，请重试。');
        }
        if (!response.headers.get('Content-Type')?.startsWith('text/event-stream')) {
            throw new Error('服务未返回有效的对话，请刷新页面后重试。');
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let pending = '';
        try {
            while (true) {
                const {value, done} = await reader.read();
                pending += decoder.decode(value, {stream: !done});
                const lines = pending.split('\n');
                pending = done ? '' : lines.pop();
                for (const line of lines) {
                    if (!line.startsWith('data:')) continue;
                    const payload = line.slice(5).trim();
                    if (payload === '[DONE]') return;
                    if (!payload) continue;
                    const event = JSON.parse(payload);
                    if (event.error) throw new Error(event.error);
                    if (typeof event.content === 'string') yield event.content;
                }
                if (done) throw new Error('模型回复中断，请重试。');
            }
        } finally {
            await reader.cancel().catch(() => {});
            reader.releaseLock();
        }
    }

    function finish(turn, reason = '') {
        if (turn !== running) return;
        clearTimeout(turn.slow);
        clearTimeout(turn.limit);
        clearTimeout(turn.paint);
        running = null;
        if (reason) {
            turn.controller.abort();
            turn.message.interrupted = reason;
            if (!turn.message.text) {
                input.value = turn.question;
                current.draft = turn.question;
            }
        } else {
            delete turn.message.interrupted;
        }
        turn.row.classList.remove('generating');
        completeAnswer(turn.row, turn.message);
        updateInput();
        save();
        if (connection.dataset.state === 'checking') checkService();
    }
    function stopGeneration() {
        if (running) finish(running, '已停止生成');
    }
    async function generate(text) {
        const body = requestBody(current.messages);
        const message = {role: 'assistant', text: '', interrupted: '生成已中断'};
        current.messages.push(message);
        save();
        checking?.abort();
        checking = null;
        const row = assistantRow();
        row.classList.add('generating');
        const content = row.querySelector('.answer');
        const paragraph = element('p', 'waiting', '正在思考…');
        content.append(paragraph);
        log.append(row);
        conversation.scrollTop = conversation.scrollHeight;
        const controller = new AbortController();
        const turn = {controller, message, row, question: text};
        running = turn;
        updateInput();
        turn.slow = setTimeout(() => {
            if (!message.text) paragraph.textContent = '正在等待 DGX Spark 响应，首次加载可能需要几十秒…';
        }, 8000);
        turn.limit = setTimeout(() => {
            status('offline', '重新连接');
            finish(turn, '生成超时，请重试。');
        }, 250000);
        function paint() {
            turn.paint = null;
            if (turn !== running) return;
            const follow = conversation.scrollHeight - conversation.clientHeight - conversation.scrollTop < 80;
            answerContent(content, message.text, true);
            if (follow) conversation.scrollTop = conversation.scrollHeight;
        }
        try {
            for await (const chunk of streamReply(body, controller.signal)) {
                if (turn !== running) return;
                if (!message.text) status('ready', '已连接');
                message.text += chunk;
                // Coalesce tokens, especially for large tables and code blocks.
                if (!turn.paint) turn.paint = setTimeout(paint, 75);
            }
            if (!message.text.trim()) throw new Error('模型未返回正文，请重试。');
            const follow = conversation.scrollHeight - conversation.clientHeight - conversation.scrollTop < 80;
            finish(turn);
            if (follow) conversation.scrollTop = conversation.scrollHeight;
        } catch (error) {
            if (turn !== running) return;
            const label = error instanceof TypeError || error instanceof SyntaxError
                ? '与模型的连接中断，请重试。' : error.message;
            status('offline', '重新连接', label);
            finish(turn, label);
        }
    }
    $('#composer').onsubmit = event => {
        event.preventDefault();
        if (running) return stopGeneration();
        const text = input.value.trim();
        if (!text) return;
        const example = examples.find(item => item.prompt === text);
        if (!current) {
            const summary = Array.from(text.replace(/\s+/g, ' '));
            const title = example?.title || summary.slice(0, 24).join('') + (summary.length > 24 ? '…' : '');
            current = {id: Date.now(), title, messages: []};
            emptyDraft = '';
        }
        threads = [current, ...threads.filter(item => item !== current)];
        current.messages.push({role: 'user', text});
        input.value = current.draft = '';
        showThread();
        generate(text);
        input.focus();
    };
    input.oninput = updateInput;
    input.onkeydown = event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
            event.preventDefault();
            if (!running) $('#composer').requestSubmit();
        }
    };
    window.addEventListener('pagehide', () => { stopGeneration(); });
    function resize() {
        if (window.visualViewport) app.style.setProperty('--viewport-height', window.visualViewport.height + 'px');
        updateInput();
    }
    window.visualViewport?.addEventListener('resize', resize);
    input.value = current?.draft || '';
    showThread();
    resize();
    checkService();
})();
