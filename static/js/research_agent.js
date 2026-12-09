(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const canManage = document.body.dataset.canManage === 'true';
  const state = {sources: [], kind: '', selected: new Set(), busy: false, polling: null, importing: false};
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
    if (!response.ok) throw new Error(data.message || '操作失败，请稍后重试。');
    return data;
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
      box.disabled = source.status !== 'ready' || state.busy; box.checked = state.selected.has(source.id);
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
    event.preventDefault(); if (state.busy) return;
    const question = $('question').value.trim();
    if (question.length < 2) { notice('请再具体描述一下你想分析的需求。'); return; }
    if (!state.sources.some(s => s.status === 'ready')) { notice('请先同步飞书资料或添加可分析的研究内容。'); return; }
    state.busy = true; $('analyze').disabled = true; $('new-analysis').disabled = true; notice('');
    $('welcome').hidden = true;
    const turn = el('article', 'turn'); turn.append(el('div', 'user-question', question));
    const loading = el('div', 'loading'); loading.append(el('span', 'spinner'), el('span', '', '正在查找相关原文并分析需求…'));
    turn.append(loading); $('conversation').append(turn); turn.scrollIntoView({block:'end'});
    const requestedKind = state.kind; const requestedIds = [...state.selected]; renderLibrary();
    try {
      const data = await api('/analyze', {method:'POST', body:JSON.stringify({question,kind:requestedKind,source_ids:requestedIds})});
      loading.replaceWith(renderAnswer(data)); showEvidence(data.sources); $('question').value = '';
      turn.scrollIntoView({block:'start'});
    } catch (error) { loading.replaceWith(el('p', 'page-notice', error.message)); }
    finally { state.busy = false; $('analyze').disabled = false; $('new-analysis').disabled = false; renderLibrary(); }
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
  $('new-analysis').addEventListener('click', () => { document.querySelectorAll('.turn').forEach(t => t.remove()); $('welcome').hidden = false; $('question').value = ''; showEvidence([]); notice(''); $('question').focus(); });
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
  loadLibrary();
})();
