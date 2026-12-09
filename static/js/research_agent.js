(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const canManage = document.body.dataset.canManage === 'true';
  const state = {sources: [], kind: '', selected: new Set(), busy: false, polling: null, importing: false,
    conversations: [], activeId: null, turns: [], historyMore: false, turnsMore: false,
    opening: false, historyRequest: 0, viewRequest: 0, conversationPoll: null, renameId: null};
  const csrf = document.querySelector('meta[name="research-csrf"]').content;
  const endpoint = '/api/ai/user-research';
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function link(title, href, className) {
    const node = el('a', className, title);
    try {
      const url = new URL(href, location.origin);
      const localSnapshot = url.origin === location.origin && url.pathname.startsWith('/ai/user-research/sources/');
      if (url.protocol === 'https:' || localSnapshot) node.href = url.href;
    } catch (_) { /* invalid sources stay text */ }
    node.target = '_blank'; node.rel = 'noopener noreferrer';
    return node;
  }
  function notice(message) { $('page-notice').textContent = message; $('page-notice').hidden = !message; }
  async function api(path, options = {}) {
    const headers = {'X-Research-CSRF': csrf, ...options.headers};
    if (options.body && !(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
    const response = await fetch(endpoint + path, {...options, headers});
    let data;
    try { data = await response.json(); } catch (_) { throw new Error('登录状态失效或服务暂不可用，请刷新页面重试。'); }
    if (!response.ok) { const error = new Error(data.message || '操作失败，请稍后重试。'); error.status = response.status; throw error; }
    return data;
  }
  function sidebar(name) {
    for (const key of ['history', 'library']) {
      $(`${key}-panel`).hidden = key !== name;
      $(`${key}-tab`).classList.toggle('selected', key === name);
      $(`${key}-tab`).setAttribute('aria-pressed', String(key === name));
    }
  }
  function setActive(id) {
    state.activeId = id;
    const url = new URL(location.href);
    if (id) url.searchParams.set('conversation', id); else url.searchParams.delete('conversation');
    window.history.replaceState(null, '', url);
    renderHistory();
  }
  function controls() {
    const locked = state.busy || state.opening;
    $('analyze').disabled = locked || state.turns.some(turn => turn.status === 'running');
    $('new-analysis').disabled = locked;
    $('older-turns').disabled = locked;
    $('question').disabled = locked;
    document.querySelectorAll('.history-item button, [data-kind], #clear-selection').forEach(button => { button.disabled = locked; });
    document.querySelectorAll('#source-list input').forEach(box => { box.disabled = locked || box.dataset.ready !== 'true'; });
  }
  function formatTime(value) {
    return new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
  }
  function renderHistory() {
    const list = $('history-list'); list.replaceChildren();
    if (!state.conversations.length) list.append(el('p', 'empty-list', $('history-search').value.trim() ? '没有匹配的会话' : '还没有历史会话。提交第一个问题后，会自动保存在这里。'));
    for (const conversation of state.conversations) {
      const item = el('div', `history-item${conversation.id === state.activeId ? ' active' : ''}`);
      const open = el('button', 'history-open'); open.type = 'button'; open.title = conversation.title;
      open.setAttribute('aria-current', String(conversation.id === state.activeId));
      open.append(el('strong', '', conversation.title), el('span', '', `${formatTime(conversation.updated_at)} · ${conversation.running ? '分析中' : conversation.turn_count + ' 次分析'}`));
      open.addEventListener('click', () => openConversation(conversation.id));
      const actions = el('div', 'history-actions');
      const rename = el('button', '', '改名'); rename.type = 'button'; rename.setAttribute('aria-label', `重命名：${conversation.title}`);
      rename.addEventListener('click', () => {
        state.renameId = conversation.id; $('conversation-name').value = conversation.title; $('rename-message').textContent = '';
        $('rename-dialog').showModal(); $('conversation-name').select();
      });
      const remove = el('button', '', '删除'); remove.type = 'button'; remove.setAttribute('aria-label', `删除：${conversation.title}`);
      remove.addEventListener('click', async () => {
        if (state.busy || state.opening || !window.confirm(`删除会话“${conversation.title}”及其中的分析记录？研究资料不受影响。`)) return;
        remove.disabled = true;
        try {
          await api(`/conversations/${encodeURIComponent(conversation.id)}`, {method:'DELETE'});
          if (state.activeId === conversation.id) newConversation();
          await loadHistory();
        } catch (error) { notice(error.message); remove.disabled = false; }
      });
      actions.append(rename, remove); item.append(open, actions); list.append(item);
    }
    $('more-history').hidden = !state.historyMore;
    controls();
  }
  async function loadHistory(more = false) {
    const sequence = ++state.historyRequest;
    const offset = more ? state.conversations.length : 0;
    $('more-history').disabled = true;
    try {
      const data = await api(`/conversations?offset=${offset}&q=${encodeURIComponent($('history-search').value.trim())}`);
      if (sequence !== state.historyRequest) return;
      state.conversations = more ? [...state.conversations, ...data.conversations.filter(c => !state.conversations.some(existing => existing.id === c.id))] : data.conversations;
      state.historyMore = data.has_more; renderHistory();
    } catch (error) {
      if (sequence !== state.historyRequest) return;
      notice(error.message);
      if (!state.conversations.length) $('history-list').replaceChildren(el('p', 'empty-list', '历史记录加载失败，点击“刷新”重试。'));
    } finally { if (sequence === state.historyRequest) $('more-history').disabled = false; }
  }
  function renderTurn(saved) {
    const turn = el('article', 'turn'); turn.dataset.turnId = saved.id;
    turn.append(el('div', 'user-question', saved.question));
    const scopeText = `${saved.scope.kind || '全部类型'} · ${saved.scope.source_ids.length ? saved.scope.source_ids.length + ' 份指定资料' : '全部可用资料'}`;
    turn.append(el('p', 'turn-meta', `${formatTime(saved.created_at)} · ${scopeText}`));
    if (saved.answer) {
      turn.append(renderAnswer(saved.answer));
      if (saved.answer.sources.length) {
        const evidence = el('button', 'text-button turn-evidence', '查看本次参考原文');
        evidence.addEventListener('click', () => showEvidence(saved.answer.sources)); turn.append(evidence);
      }
    } else if (saved.status === 'running') {
      const loading = el('div', 'loading'); loading.append(el('span', 'spinner'), el('span', '', '正在分析，完成后会自动保存…')); turn.append(loading);
    } else {
      turn.append(el('p', 'page-notice', saved.error || '本次分析未完成，请重新提交问题。'));
      const retry = el('button', 'text-button turn-evidence', '重新填写此问题');
      retry.addEventListener('click', () => { $('question').value = saved.question; $('question').focus(); }); turn.append(retry);
    }
    return turn;
  }
  function renderConversation() {
    $('conversation').querySelectorAll('.turn').forEach(turn => turn.remove());
    $('welcome').hidden = !!state.turns.length;
    $('older-turns').hidden = !state.turnsMore;
    for (const turn of state.turns) $('conversation').append(renderTurn(turn));
    const latest = [...state.turns].reverse().find(turn => turn.answer);
    showEvidence(latest?.answer.sources || []); controls();
  }
  function restoreScope(savedScope) {
    state.kind = savedScope?.kind || '';
    const valid = new Set(state.sources.filter(s => s.status === 'ready').map(s => s.id));
    state.selected = new Set((savedScope?.source_ids || []).filter(id => valid.has(id)));
    document.querySelectorAll('[data-kind]').forEach(button => {
      const selected = button.dataset.kind === state.kind;
      button.classList.toggle('selected', selected); button.setAttribute('aria-pressed', String(selected));
    });
    renderLibrary();
  }
  function pollConversation() {
    clearTimeout(state.conversationPoll);
    if (!state.turns.some(turn => turn.status === 'running')) return;
    const id = state.activeId, version = state.viewRequest;
    state.conversationPoll = setTimeout(async () => {
      if (state.activeId !== id || state.busy || state.opening) return;
      try {
        const data = await api(`/conversations/${encodeURIComponent(id)}`);
        if (state.activeId !== id || version !== state.viewRequest || state.busy || state.opening) return;
        const incoming = new Map(data.turns.map(turn => [turn.id, turn]));
        state.turns = [...state.turns.filter(turn => !incoming.has(turn.id)), ...data.turns];
        renderConversation(); pollConversation();
        if (!state.turns.some(turn => turn.status === 'running')) await loadHistory();
      } catch (error) { notice(error.message); if (error.status === 404) newConversation(); else pollConversation(); }
    }, 3000);
  }
  async function openConversation(id) {
    if (state.busy || state.opening) return;
    state.opening = true; controls(); notice(''); clearTimeout(state.conversationPoll);
    const version = ++state.viewRequest;
    try {
      const data = await api(`/conversations/${encodeURIComponent(id)}`);
      if (version !== state.viewRequest) return;
      state.turns = data.turns; state.turnsMore = data.has_more; setActive(id);
      $('conversation-title').textContent = data.conversation.title; $('question').value = '';
      renderConversation(); restoreScope(state.turns.at(-1)?.scope);
      $('conversation').scrollTop = $('conversation').scrollHeight; pollConversation();
    } catch (error) { notice(error.message); if (error.status === 404) { newConversation(); notice('会话不存在或已删除。'); await loadHistory(); } }
    finally { state.opening = false; controls(); }
  }
  function newConversation() {
    clearTimeout(state.conversationPoll); ++state.viewRequest;
    state.turns = []; state.turnsMore = false; setActive(null);
    $('conversation-title').textContent = '新会话'; $('question').value = ''; renderConversation(); restoreScope(null);
    notice(''); $('question').focus();
  }
  function scope() {
    $('scope-label').textContent = state.selected.size ? `已选择 ${state.selected.size} 份资料` : '分析全部可用资料';
    $('clear-selection').hidden = !state.selected.size;
    $('active-scope').textContent = [state.kind || '全部类型', state.selected.size ? `${state.selected.size} 份指定资料` : '全部可用资料'].join(' · ');
  }
  function renderLibrary() {
    const list = $('source-list'); list.replaceChildren();
    const keyword = $('source-search').value.trim().toLowerCase();
    const rows = state.sources.filter(s => (!state.kind || s.kind === state.kind) && `${s.title} ${s.topic}`.toLowerCase().includes(keyword));
    $('source-count').textContent = state.sources.filter(s => s.status === 'ready').length;
    if (!rows.length) list.append(el('p', 'empty-list', state.sources.length ? '没有匹配的资料' : '资料库还没有内容。同步飞书目录，或添加已有的研究资料。'));
    for (const source of rows) {
      const item = el('div', 'source-item'); const box = el('input'); box.type = 'checkbox';
      box.dataset.ready = String(source.status === 'ready');
      box.disabled = source.status !== 'ready' || state.busy || state.opening; box.checked = state.selected.has(source.id);
      box.setAttribute('aria-label', `选择资料：${source.title}`);
      box.addEventListener('change', () => { if (box.checked) state.selected.add(source.id); else state.selected.delete(source.id); scope(); });
      const body = el('div'); body.append(link(source.title, source.local_url || source.url));
      const meta = el('div', 'source-meta');
      meta.append(el('span', 'source-kind', source.kind === '调研' ? '问卷' : source.kind));
      const ready = source.status === 'ready';
      if (source.local_url) meta.append(el('span', 'source-state', '已存档'));
      meta.append(el('span', `source-state${ready ? '' : ' warning'}`, ready ? (source.stage || '可分析') : ({empty:'无正文',removed:'已移除'}[source.status] || '待补充 / 授权')));
      if (canManage && source.origin === 'manual') {
        const remove = el('button', 'remove-source', '移除'); remove.type = 'button';
        remove.addEventListener('click', async () => {
          if (!window.confirm(`从资料库移除“${source.title}”？飞书原文不会删除。`)) return;
          try { await api(`/sources/${encodeURIComponent(source.id)}`, {method:'DELETE'}); state.selected.delete(source.id); await loadLibrary(); }
          catch (error) { notice(error.message); }
        }); meta.append(remove);
      }
      body.append(meta);
      if (source.local_url) {
        const origin = link('来源页面 ↗', source.url, 'source-origin');
        origin.title = '打开飞书等原始来源页面'; body.append(origin);
      }
      if (source.detail) body.append(el('p', 'source-detail', source.detail));
      item.append(box, body); list.append(item);
    }
    scope();
  }
  async function loadLibrary() {
    try {
      const data = await api('/library'); state.sources = data.sources;
      const valid = new Set(state.sources.filter(s => s.status === 'ready').map(s => s.id));
      for (const id of state.selected) if (!valid.has(id)) state.selected.delete(id);
      renderLibrary();
      const job = data.job;
      const updated = state.sources.map(s => s.updated_at).sort().at(-1);
      const formatted = updated ? new Date(updated).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}) : '';
      $('sync-status').textContent = job?.state === 'running' ? `${job.progress}/${job.total || '…'} · ${job.message}` : (job?.message || `${valid.size} 份可用资料${formatted ? ` · 更新于 ${formatted}` : ''}`);
      if ($('sync-library')) $('sync-library').disabled = job?.state === 'running';
      clearTimeout(state.polling);
      if (job?.state === 'running') state.polling = setTimeout(loadLibrary, 2500);
    } catch (error) { $('sync-status').textContent = error.message; $('sync-status').classList.add('error'); }
  }
  function showEvidence(sources) {
    $('evidence-pane').hidden = !sources.length;
    $('evidence-count').textContent = sources.length; const list = $('evidence-list'); list.replaceChildren();
    for (const source of sources) {
      const card = el('article', 'evidence-card');
      card.append(link(`[${source.evidence_id.slice(1)}] ${source.title} ↗`, source.local_url || source.url));
      card.append(el('p', 'muted', `${source.kind} · 原文片段 ${source.position}${source.stage ? ' · ' + source.stage : ''}`));
      const details = el('details'); details.append(el('summary', '', '展开原文片段'));
      details.append(el('blockquote', '', source.content)); card.append(details); list.append(card);
    }
  }
  function renderAnswer(data) {
    const answer = el('div', 'answer'); const header = el('div', 'answer-header');
    header.append(el('span', 'mini-mark', '研'), el('span', '', data.mode === 'analysis' ? '用研分析' : '资料检索结果'));
    answer.append(header);
    const references = new Map(data.sources.map(s => [s.evidence_id, s]));
    for (const [key, title] of [['findings','需求洞察'], ['actions','建议与验证方向']]) {
      if (!data[key]?.length) continue;
      answer.append(el('h3', '', title));
      for (const point of data[key]) {
        const paragraph = el('div', 'answer-point');
        paragraph.append(el('span', `point-label${point.kind === 'fact' ? '' : ' inference'}`, point.kind === 'fact' ? '研究依据' : '分析建议'));
        paragraph.append(document.createTextNode(point.text));
        const citations = el('div');
        for (const id of point.evidence_ids) {
          const source = references.get(id);
          if (source) citations.append(link(`[${id.slice(1)}] ${source.title} ↗`, source.local_url || source.url, 'citation'));
        }
        paragraph.append(citations); answer.append(paragraph);
      }
    }
    if (data.gaps?.length) {
      const gaps = el('div', 'gaps'); gaps.append(el('strong', '', '证据边界'));
      data.gaps.forEach(gap => gaps.append(el('p', '', gap))); answer.append(gaps);
    }
    if (data.mode !== 'analysis' && data.sources.length) {
      answer.append(el('h3', '', '相关资料'));
      data.sources.slice(0, 5).forEach(s => answer.append(link(`[${s.evidence_id.slice(1)}] ${s.title} ↗`, s.local_url || s.url, 'citation')));
    }
    return answer;
  }
  $('question-form').addEventListener('submit', async event => {
    event.preventDefault(); if (state.busy || state.opening || state.turns.some(turn => turn.status === 'running')) return;
    const question = $('question').value.trim();
    if (question.length < 2) { notice('请再具体描述一下你想分析的需求。'); return; }
    if (!state.sources.some(s => s.status === 'ready')) { notice('请先同步飞书资料或添加可分析的研究内容。'); return; }
    state.busy = true; controls(); notice('');
    $('welcome').hidden = true;
    const turn = el('article', 'turn'); turn.append(el('div', 'user-question', question));
    const loading = el('div', 'loading'); loading.append(el('span', 'spinner'), el('span', '', '正在查找相关原文并分析需求…'));
    turn.append(loading); $('conversation').append(turn); turn.scrollIntoView({block:'end'});
    const requestedKind = state.kind; const requestedIds = [...state.selected]; renderLibrary();
    try {
      const data = await api('/analyze', {method:'POST', body:JSON.stringify({question,kind:requestedKind,source_ids:requestedIds,
        conversation_id:state.activeId, request_id:Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')})});
      loading.replaceWith(renderAnswer(data)); showEvidence(data.sources); $('question').value = '';
      setActive(data.conversation_id); sidebar('history');
      const detail = await api(`/conversations/${encodeURIComponent(data.conversation_id)}`);
      state.turns = detail.turns; state.turnsMore = detail.has_more;
      $('conversation-title').textContent = detail.conversation.title; renderConversation();
      $('history-search').value = '';
      await loadHistory();
      $('conversation').querySelector('.turn:last-child')?.scrollIntoView({block:'start'});
    } catch (error) { loading.replaceWith(el('p', 'page-notice', error.message)); notice(error.message + ' 可在历史会话中刷新查看保存状态。'); await loadHistory(); }
    finally { state.busy = false; controls(); renderLibrary(); }
  });
  $('question').addEventListener('keydown', event => { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.isComposing) $('question-form').requestSubmit(); });
  document.querySelectorAll('[data-question]').forEach(button => button.addEventListener('click', () => { $('question').value = button.dataset.question; $('question').focus(); }));
  document.querySelectorAll('[data-kind]').forEach(button => button.addEventListener('click', () => {
    state.kind = button.dataset.kind; state.selected.clear();
    document.querySelectorAll('[data-kind]').forEach(b => { b.classList.toggle('selected', b === button); b.setAttribute('aria-pressed', String(b === button)); });
    renderLibrary();
  }));
  $('source-search').addEventListener('input', renderLibrary);
  $('clear-selection').addEventListener('click', () => { state.selected.clear(); renderLibrary(); });
  $('new-analysis').addEventListener('click', newConversation);
  $('history-tab').addEventListener('click', () => sidebar('history'));
  $('library-tab').addEventListener('click', () => sidebar('library'));
  $('refresh-history').addEventListener('click', () => loadHistory());
  $('more-history').addEventListener('click', () => loadHistory(true));
  let searchTimer;
  $('history-search').addEventListener('input', () => { clearTimeout(searchTimer); ++state.historyRequest; searchTimer = setTimeout(() => loadHistory(), 250); });
  $('older-turns').addEventListener('click', async () => {
    if (state.busy || state.opening || !state.turns.length) return;
    state.opening = true; controls();
    const id = state.activeId, viewport = $('conversation'), oldHeight = viewport.scrollHeight, oldTop = viewport.scrollTop;
    try {
      const data = await api(`/conversations/${encodeURIComponent(id)}?before=${state.turns[0].sequence}`);
      state.turns = [...data.turns, ...state.turns]; state.turnsMore = data.has_more; renderConversation();
      viewport.scrollTop = oldTop + viewport.scrollHeight - oldHeight;
    } catch (error) { notice(error.message); }
    finally { state.opening = false; controls(); pollConversation(); }
  });
  ['close-rename', 'cancel-rename'].forEach(id => $(id).addEventListener('click', () => $('rename-dialog').close()));
  $('rename-form').addEventListener('submit', async event => {
    event.preventDefault(); const id = state.renameId, title = $('conversation-name').value.trim();
    if (!title) { $('rename-message').textContent = '请输入会话名称。'; return; }
    $('save-name').disabled = true;
    try {
      await api(`/conversations/${encodeURIComponent(id)}`, {method:'PATCH',body:JSON.stringify({title})});
      if (state.activeId === id) $('conversation-title').textContent = title;
      $('rename-dialog').close(); await loadHistory();
    } catch (error) { $('rename-message').textContent = error.message; }
    finally { $('save-name').disabled = false; }
  });
  if (canManage) {
    $('sync-library').addEventListener('click', async () => {
      $('sync-library').disabled = true; $('sync-status').textContent = '正在开始同步…';
      try { await api('/sync', {method:'POST',body:'{}'}); await loadLibrary(); }
      catch (error) { notice(error.message); $('sync-library').disabled = false; }
    });
    $('add-source').addEventListener('click', () => $('import-dialog').showModal());
    ['close-import','cancel-import'].forEach(id => $(id).addEventListener('click', () => { if (!state.importing) $('import-dialog').close(); }));
    $('import-dialog').addEventListener('cancel', event => { if (state.importing) event.preventDefault(); });
    $('import-mode').addEventListener('change', () => {
      const mode = $('import-mode').value; $('text-field').hidden = mode !== 'text'; $('file-field').hidden = mode !== 'file';
      $('import-form').elements.file.required = mode === 'file'; $('import-form').elements.content.required = mode === 'text';
    });
    $('import-form').addEventListener('submit', async event => {
      event.preventDefault(); if (state.importing) return;
      state.importing = true; $('confirm-import').disabled = true; $('import-message').textContent = '正在读取资料并建立索引…';
      const form = new FormData(event.target); let body;
      if (form.get('mode') === 'file') body = form;
      else body = JSON.stringify({title:form.get('title'),url:form.get('url'),kind:form.get('kind'),mode:form.get('mode'),content:form.get('content')});
      try {
        await api('/import', {method:'POST',body}); $('import-dialog').close(); event.target.reset(); $('import-mode').dispatchEvent(new Event('change'));
        $('import-message').textContent = '导入后，拥有用研智能体权限的同事可以检索该资料。'; await loadLibrary(); notice('资料已导入，可以开始分析。');
      } catch (error) { $('import-message').textContent = error.message; }
      finally { state.importing = false; $('confirm-import').disabled = false; }
    });
  }
  (async () => {
    await Promise.all([loadLibrary(), loadHistory()]);
    const id = new URL(location.href).searchParams.get('conversation');
    if (id) await openConversation(id);
  })();
})();
