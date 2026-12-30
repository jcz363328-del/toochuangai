import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { api, ApiError, config, errorText, type AnalysisModel, type Answer, type AnswerMode, type Conversation, type Detail, type HistoryPage, type Library, type Scope, type Turn } from './api';

const emptyScope = (): Scope => ({ kind: '', source_ids: [] });
const modelKey = 'research:model:' + config.access.user_id;
function savedModel(): AnalysisModel {
  try { return localStorage.getItem(modelKey) === 'spark' ? 'spark' : 'default'; }
  catch { return 'default'; }
}
export function useWorkspace(assistantOpened: boolean) {
  const [answerMode, setAnswerMode] = useState<AnswerMode>('detailed');
  const [model, setModel] = useState<AnalysisModel>(savedModel);
  const modelUnavailable = model === 'spark' && !config.sparkConfigured;
  function chooseModel(next: AnalysisModel) {
    setModel(next);
    try { localStorage.setItem(modelKey, next); }
    catch { setNotice('浏览器未允许保存偏好，本次切换仅对当前页面生效。'); }
  }
  const [library, setLibrary] = useState<Library>({ sources: [] });
  const [libraryLoading, setLibraryLoading] = useState(true);
  const [libraryError, setLibraryError] = useState(false);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [historyMore, setHistoryMore] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [query, setQuery] = useState('');
  const [activeId, setActiveId] = useState<string | null>(null);
  const [title, setTitle] = useState('新会话');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [turnsMore, setTurnsMore] = useState(false);
  const [scope, setScope] = useState<Scope>(emptyScope);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [opening, setOpening] = useState(false);
  const [notice, setNotice] = useState('');
  const activeRef = useRef<string | null>(null);
  const actionLock = useRef(false);
  const librarySequence = useRef(0);
  const historySequence = useRef(0);
  const viewSequence = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const scrollToTurn = useRef('');
  const running = turns.some(turn => turn.status === 'running');

  // A cache hit can finish before the optimistic bubble is painted. Scroll
  // after React commits the matching turn, without a pending smooth animation.
  useLayoutEffect(() => {
    const latest = turns[turns.length - 1];
    const viewport = scrollRef.current;
    if (!viewport || !latest || latest.id !== scrollToTurn.current) return;
    scrollToTurn.current = '';
    const answer = viewport.querySelector('.research-turn:last-child :is(.answer-content, .research-preview)');
    if (answer) answer.scrollIntoView({ block: answer.clientHeight > viewport.clientHeight ? 'start' : 'nearest' });
    else viewport.scrollTop = viewport.scrollHeight;
  }, [turns]);

  const select = useCallback((id: string | null) => {
    activeRef.current = id; setActiveId(id);
    const url = new URL(location.href);
    if (id) {
      url.searchParams.set('conversation', id);
      url.searchParams.delete('view');
    } else {
      url.searchParams.delete('conversation');
      url.searchParams.set('view', 'assistant');
    }
    history.replaceState(history.state, '', url);
  }, []);
  const loadLibrary = useCallback(async () => {
    const version = ++librarySequence.current;
    try {
      const result = await api<Library>('/library?compact=1');
      if (version === librarySequence.current) { setLibrary(result); setLibraryError(false); return result; }
    } catch (error) {
      if (version === librarySequence.current) { setLibraryError(true); setNotice(errorText(error)); }
    }
    finally { if (version === librarySequence.current) setLibraryLoading(false); }
  }, []);
  const loadHistory = useCallback(async (more = false) => {
    const version = ++historySequence.current;
    setHistoryLoading(true);
    try {
      const data = await api<HistoryPage>(`/conversations?offset=${more ? conversations.length : 0}&q=${encodeURIComponent(query.trim())}`);
      if (version !== historySequence.current) return;
      setConversations(previous => more ? [...previous, ...data.conversations.filter(row => !previous.some(old => old.id === row.id))] : data.conversations);
      setHistoryMore(data.has_more);
    } catch (error) { if (version === historySequence.current) setNotice(errorText(error)); }
    finally { if (version === historySequence.current) setHistoryLoading(false); }
  }, [conversations.length, query]);
  const historyLoader = useRef(loadHistory); historyLoader.current = loadHistory;
  useEffect(() => {
    if (!assistantOpened) return;
    ++historySequence.current;
    const timer = setTimeout(() => void historyLoader.current(), query ? 250 : 0);
    return () => clearTimeout(timer);
  }, [assistantOpened, query]);

  const applyDetail = useCallback((data: Detail) => {
    select(data.conversation.id); setTitle(data.conversation.title);
    setTurns(data.turns); setTurnsMore(data.has_more);
  }, [select]);
  const newConversation = useCallback(() => {
    if (actionLock.current) return;
    ++viewSequence.current; select(null); setTitle('新会话'); setTurns([]); setTurnsMore(false);
    setScope(emptyScope()); setQuestion(''); setNotice('');
  }, [select]);
  const openConversation = useCallback(async (id: string, available = library.sources) => {
    if (actionLock.current) return;
    actionLock.current = true; setOpening(true); setNotice('');
    const version = ++viewSequence.current;
    try {
      const data = await api<Detail>(`/conversations/${encodeURIComponent(id)}`);
      if (version !== viewSequence.current) return;
      applyDetail(data); setQuestion('');
      const savedScope = data.turns.at(-1)?.scope || emptyScope();
      const valid = new Set(available.filter(source => source.status === 'ready').map(source => source.id));
      // Keep unavailable selections explicit; silently broadening the scope would change the question.
      setScope({ kind: savedScope.kind, source_ids: savedScope.source_ids });
      if (savedScope.source_ids.some(key => !valid.has(key))) setNotice('上次选用的部分资料已不可用，请在研究资料中调整分析范围。');
      requestAnimationFrame(() => scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight }));
    } catch (error) {
      setNotice(errorText(error));
      if (error instanceof ApiError && error.status === 404) { select(null); setTurns([]); setTurnsMore(false); setTitle('新会话'); }
    } finally { actionLock.current = false; setOpening(false); }
  }, [applyDetail, library.sources, select]);
  const openRef = useRef(openConversation); openRef.current = openConversation;
  useEffect(() => {
    let mounted = true;
    void loadLibrary().then(data => {
      const id = new URL(location.href).searchParams.get('conversation');
      if (mounted && id && data) void openRef.current(id, data.sources);
    });
    return () => { mounted = false; };
  }, [loadLibrary]);
  useEffect(() => {
    if (library.job?.state !== 'running') return;
    let stopped = false;
    async function poll() {
      const result = await loadLibrary();
      if (!stopped && !result) timer = setTimeout(poll, 3500);
    }
    let timer = setTimeout(poll, library.job.stats?.phase === 'content' ? 2500 : 700);
    return () => { stopped = true; clearTimeout(timer); };
  }, [library.job, loadLibrary]);
  useEffect(() => {
    if (!running || busy || opening || !activeId) return;
    let disposed = false;
    const id = activeId, version = viewSequence.current;
    const stage = turns.find(turn => turn.status === 'running' && turn.answer?.phase);
    const timer = setTimeout(async () => {
      try {
        if (stage) {
          const data = await api<Pick<Turn, 'status' | 'error' | 'answer'>>(
            '/analysis-stage/' + encodeURIComponent(stage.id) + '?seen=' + (stage.answer?.revision ?? -1));
          if (disposed || activeRef.current !== id || version !== viewSequence.current) return;
          const viewport = scrollRef.current;
          if (data.answer && viewport && viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 100)
            scrollToTurn.current = stage.id;
          setTurns(previous => previous.map(turn => turn.id === stage.id ? {
            ...turn, ...data, answer: data.status === 'failed' ? null : data.answer ?? turn.answer,
          } : turn));
          if (data.status !== 'running') void historyLoader.current();
          return;
        }
        const data = await api<Detail>(`/conversations/${encodeURIComponent(id)}`);
        if (disposed || activeRef.current !== id || version !== viewSequence.current) return;
        setTurns(previous => [...previous.filter(turn => !data.turns.some(next => next.id === turn.id)), ...data.turns]);
        setTitle(data.conversation.title);
        if (!data.turns.some(turn => turn.status === 'running')) void historyLoader.current();
      } catch (error) {
        if (disposed) return;
        setNotice(errorText(error));
        if (error instanceof ApiError && error.status === 404) newConversation();
        else setTurns(previous => [...previous]);
      }
    }, stage ? 450 : 3000);
    return () => { disposed = true; clearTimeout(timer); };
  }, [activeId, turns, running, busy, opening, newConversation]);

  // Completed first answers never lock the composer while the same stream finishes.
  const pendingDetails = turns.filter(turn => turn.answer?.expanding).map(turn => turn.id).join(',');
  useEffect(() => {
    if (!pendingDetails) return;
    const controller = new AbortController();
    const timers = new Set<number>();
    function schedule(id: string) {
      const timer = window.setTimeout(async () => {
        timers.delete(timer);
        try {
          const result = await api<{ pending: boolean; answer?: Answer }>('/analysis-detail/' + encodeURIComponent(id),
            { signal: controller.signal });
          if (controller.signal.aborted) return;
          if (result.pending) return schedule(id);
          setTurns(previous => previous.map(turn => turn.id === id && turn.answer
            ? { ...turn, answer: result.answer || { ...turn.answer, expanding: false } } : turn));
        } catch {
          if (!controller.signal.aborted) setTurns(previous => previous.map(turn => turn.id === id && turn.answer
            ? { ...turn, answer: { ...turn.answer, expanding: false } } : turn));
        }
      }, 1200);
      timers.add(timer);
    }
    pendingDetails.split(',').forEach(schedule);
    return () => {
      controller.abort();
      timers.forEach(timer => window.clearTimeout(timer));
    };
  }, [pendingDetails]);

  async function send(previousTurn?: Turn, mode: AnswerMode = answerMode) {
    const text = (previousTurn?.question || question).trim();
    if (actionLock.current || running || modelUnavailable) return;
    if (text.length < 2 || text.length > 3000) { setNotice('请输入 2–3000 字的需求或问题。'); return; }
    actionLock.current = true; setBusy(true); setNotice('');
    const selectedScope = previousTurn?.scope || scope;
    const fast = mode === 'quick';
    const requestedScope = { kind: selectedScope.kind, source_ids: [...selectedScope.source_ids], model, quick: fast,
      detailed: mode === 'detailed' || undefined };
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
    const optimistic: Turn = { id: requestId, sequence: 0, question: text, scope: requestedScope,
      status: 'running', answer: null, error: '', created_at: new Date().toISOString() };
    scrollToTurn.current = requestId;
    setTurns(previous => [...previous, optimistic]);
    const controller = new AbortController();
    let seen = -1;
    let timer = fast ? undefined : window.setTimeout(showPreview, mode === 'detailed' ? 200 : 300);
    function followIfAtEnd(id: string) {
      const viewport = scrollRef.current;
      if (viewport && (scrollToTurn.current === requestId ||
        viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 120)) scrollToTurn.current = id;
    }
    async function showPreview() {
      try {
        const { preview } = await api<{ preview: Answer | null }>('/analysis-preview/' + requestId + '?seen=' + seen, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (preview) {
          seen = preview.findings.length;
          followIfAtEnd(requestId);
          setTurns(previous => previous.map(turn => turn.id === requestId && turn.status === 'running'
            ? { ...turn, answer: preview } : turn));
          if (!preview.streaming || seen >= 5) return;
        }
        timer = window.setTimeout(showPreview, seen < 0 || mode === 'detailed' ? 450 : 1200);
      } catch { /* The main answer does not depend on preview availability. */ }
    }
    try {
      const data = await api<Answer & { conversation_id: string; turn_id: string }>('/analyze', {
        method: 'POST', body: JSON.stringify({ question: text, ...requestedScope, conversation_id: activeRef.current, request_id: requestId, preview: !fast, staged: true }),
      });
      const isNew = !activeRef.current;
      followIfAtEnd(data.turn_id);
      select(data.conversation_id);
      if (!previousTurn) setQuestion('');
      if (isNew) setTitle(Array.from(text.replace(/\s+/g, ' ')).slice(0, 60).join(''));
      setTurns(previous => previous.map(turn => turn.id === requestId ? { ...turn, id: data.turn_id, status: data.processing ? 'running' : 'complete', answer: data } : turn));
      if (query) setQuery(''); else void loadHistory();
    } catch (error) {
      const description = errorText(error);
      setTurns(previous => previous.map(turn => turn.id === requestId ? { ...turn, status: 'failed', answer: null, error: description } : turn));
      setNotice(description + ' 可刷新历史列表确认保存状态。'); await loadHistory();
    } finally {
      controller.abort();
      window.clearTimeout(timer);
      actionLock.current = false;
      setBusy(false);
    }
  }
  async function older() {
    if (actionLock.current || !activeId || !turns.length) return;
    actionLock.current = true; setOpening(true);
    const viewport = scrollRef.current, height = viewport?.scrollHeight || 0, top = viewport?.scrollTop || 0;
    try {
      const data = await api<Detail>(`/conversations/${encodeURIComponent(activeId)}?before=${turns[0].sequence}`);
      setTurns(previous => [...data.turns, ...previous]); setTurnsMore(data.has_more);
      requestAnimationFrame(() => { if (viewport) viewport.scrollTop = top + viewport.scrollHeight - height; });
    } catch (error) { setNotice(errorText(error)); }
    finally { actionLock.current = false; setOpening(false); }
  }
  async function rename(id: string, name: string) {
    await api(`/conversations/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ title: name }) });
    if (activeRef.current === id) setTitle(name);
    await loadHistory();
  }
  async function remove(id: string) {
    if (actionLock.current) return;
    await api(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (activeRef.current === id) newConversation();
    await loadHistory();
  }
  return { library, libraryLoading, libraryError, loadLibrary, conversations, historyMore, historyLoading, loadHistory, query, setQuery,
    activeId, title, turns, turnsMore, scope, setScope, question, setQuestion, busy, opening, locked: busy || opening,
    answerMode, setAnswerMode, model, chooseModel, modelUnavailable, running, notice, setNotice, scrollRef, newConversation, openConversation, send, older, rename, remove };
}
