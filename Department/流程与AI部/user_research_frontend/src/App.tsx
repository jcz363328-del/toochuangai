import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Alert, App as AntApp, Avatar, Button, Drawer, Dropdown, Empty, Grid, Input, Modal, Space, Spin, Tag, Tooltip } from 'antd';
import { Bubble, Conversations, Prompts, Sender, Welcome } from '@ant-design/x';
import type { SenderRef } from '@ant-design/x/es/sender';
import { ArrowLeftOutlined, BulbOutlined, CheckCircleFilled, DeleteOutlined, EditOutlined, ExperimentOutlined, FileSearchOutlined, FolderOpenOutlined, HistoryOutlined, LinkOutlined, MenuOutlined, MessageOutlined, MoreOutlined, PaperClipOutlined, PlusOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons';
import { CheckOutlined, DownOutlined, RobotOutlined } from '@ant-design/icons';
import { api, config, errorText, modelLabels, scopeLabel, timeLabel, type AccessProfile, type Conversation, type Evidence, type Turn } from './api';
import { useWorkspace } from './useWorkspace';
import { AnswerView, EvidenceDrawer } from './AnswerView';
import { CopyButton } from './CopyButton';
import type { Entry } from './Workbench';

const KnowledgePanel = lazy(() => import('./KnowledgePanel').then(module => ({ default: module.KnowledgePanel })));
const ImportModal = lazy(() => import('./KnowledgePanel').then(module => ({ default: module.ImportModal })));
const AccessConsole = lazy(() => import('./AccessConsole').then(module => ({ default: module.AccessConsole })));
const PermissionManagement = lazy(() => import('./AccessConsole'));
const Workbench = lazy(() => import('./Workbench'));

const answerModes = [
  { key: 'quick', label: '快速回答', short: '快速', hint: '优先给出简短结论。模型未及时返回时直接展示可核对的资料。' },
  { key: 'deep', label: '深入分析', short: '深入', hint: '聚焦关键反馈，分析可能的原因并给出验证建议。' },
  { key: 'detailed', label: '详细模式', short: '详细', hint: '先看总体判断，再精读相关原文和统计，逐项核对结论与数据支撑。' },
] as const;

function answerLabel({ scope, answer }: Turn) {
  const mode = scope.detailed ? '详细模式' : scope.quick ? '快速回答' : '深入分析';
  if (answer?.phase) return mode + ' · ' + modelLabels[scope.model || 'default'] +
    (answer.first_finding_ms != null && !answer.reused ? ' · 首条回答 ' + (answer.first_finding_ms / 1000).toFixed(1) + ' 秒' : '');
  if (answer?.mode === 'review_required') return mode + ' · 历史回答待复核';
  if (answer?.expanded) return mode + ' · ' + modelLabels[scope.model || 'default'];
  if (answer?.mode === 'extractive') return '原文与统计速答';
  if (answer?.mode === 'local_analysis') return (scope.detailed ? '详细模式 · ' : '') + '本地整理 · 推断与验证建议来自预设规则';
  if (answer?.mode === 'no_evidence') return mode + ' · 仅检索';
  if (answer?.mode === 'evidence_only') return mode + ' · 仅原文';
  return mode + ' · ' + modelLabels[scope.model || 'default'];
}

const prompts = [
  { key: 'product', icon: <BulbOutlined />, label: '发现产品机会', description: '棕毛用户最在意什么？', question: '根据已有问卷和深访，棕毛用户最关注哪些产品特点？有哪些证据和待验证的问题？' },
  { key: 'experience', icon: <FileSearchOutlined />, label: '理解使用体验', description: '弯弧梗的佩戴痛点有哪些？', question: '弯弧梗睫毛的深访中，用户提到哪些佩戴体验和使用痛点？请区分原始反馈与推断。' },
  { key: 'validate', icon: <ExperimentOutlined />, label: '验证优化方向', description: '胶水产品应该优先优化什么？', question: '如果要优化睫毛胶水，现有调研支持优先解决哪些需求？请给出依据、建议与证据局限。' },
];
export default function ResearchApp() {
  const [permissions, showPermissions] = useState(false);
  if (config.access.group === 'NONE' && (!config.access.can_submit || permissions)) {
    return <main style={{ height: '100dvh', overflow: 'auto', padding: '24px' }}>
      <Space wrap style={{ marginBottom: 20 }}>
        <Button onClick={() => location.assign(config.backUrl)}>返回工作台</Button>
        {config.access.can_submit && <Button onClick={() => showPermissions(false)}>提报需求</Button>}
        <span>当前部门没有调研查看权限</span>
      </Space>
      {config.canAdminAccess && <Suspense fallback={<Spin />}>
        <AccessConsole onChanged={async () => {
          const result = await api<{ access: AccessProfile }>('/access/me');
          if (result.access.group !== 'NONE' || config.access.can_submit !== result.access.can_submit) location.reload();
        }} />
      </Suspense>}
    </main>;
  }
  if (config.access.group === 'NONE' && config.access.can_submit) {
    return <Suspense fallback={<Spin fullscreen />}>
      <Workbench entry={{ page: '提报需求' }} onClose={() => location.assign(config.backUrl)}
        management={config.canAdminAccess && <Button onClick={() => showPermissions(true)}>权限管理</Button>}
        sources={[]} libraryLoading={false} libraryError={false} reloadLibrary={async () => {}} />
    </Suspense>;
  }
  return <ResearchWorkspace />;
}

function initialEntry(): Entry | null {
  const params = new URLSearchParams(location.search);
  const study = params.get('study');
  if (study && /^[a-f0-9]{32}$/.test(study)) return { page: '调研看板', id: study };
  const assistant = !!params.get('conversation') || params.get('view') === 'assistant';
  if (study === 'people' || study === 'board') return { page: study === 'board' ? '调研看板' : '用户管理', assistant };
  if (assistant) return null;
  return { page: '用户管理', intro: true };
}

function ResearchWorkspace() {
  const [entry, setEntry] = useState<Entry | null>(initialEntry);
  const [assistantOpened, setAssistantOpened] = useState(!entry || !!entry.assistant);
  const workspace = useWorkspace(assistantOpened);
  const { modal, message } = AntApp.useApp();
  const senderRef = useRef<SenderRef>(null);
  const canSend = !workspace.locked && !workspace.running && !workspace.modelUnavailable && workspace.question.trim().length >= 2;
  function submitQuestion() {
    if (canSend) void workspace.send();
  }
  const screens = Grid.useBreakpoint();
  const mobile = screens.md === false;
  const [historyOpen, setHistoryOpen] = useState(false);
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const canManage = config.canAdminAccess && workspace.library.can_admin_access !== false;
  // Older servers only accept imports from library administrators.
  const canImport = (workspace.library.access ?? config.access).can_import_sources ?? canManage;
  const [evidence, setEvidence] = useState<Evidence[] | null>(null);
  const [rename, setRename] = useState<Conversation | null>(null);
  const [name, setName] = useState('');
  const [renaming, setRenaming] = useState(false);
  const [renameError, setRenameError] = useState('');
  const ready = workspace.library.sources.filter(source => source.status === 'ready').length;
  useEffect(() => {
    const check = async () => {
      try {
        const { access, can_admin_access } = await api<{ access: AccessProfile; can_admin_access: boolean }>('/access/me');
        if (access.can_submit !== config.access.can_submit || access.group !== config.access.group || can_admin_access !== config.canAdminAccess ||
            access.can_import_sources !== config.access.can_import_sources ||
            access.primary_department !== config.access.primary_department || String(access.department_names) !== String(config.access.department_names) ||
            (access.group !== 'FULL' && access.revision !== config.access.revision)) location.reload();
      } catch { /* Data endpoints still enforce the current policy on every request. */ }
    };
    const timer = setInterval(() => void check(), 30000);
    window.addEventListener('focus', check);
    return () => { clearInterval(timer); window.removeEventListener('focus', check); };
  }, []);
  function fresh() { workspace.newConversation(); senderRef.current?.focus(); }
  function renameDialog(row: Conversation) { setRename(row); setName(row.title); setRenameError(''); }
  function deleteDialog(row: Conversation) {
    modal.confirm({ title: '删除这个会话？', content: `“${row.title}”及其中的分析记录将被删除，研究资料不受影响。`,
      okText: '删除会话', cancelText: '取消', okButtonProps: { danger: true },
      onOk: async () => { try { await workspace.remove(row.id); } catch (error) { void message.error(errorText(error)); throw error; } },
    });
  }
  function navigate(next: Entry) {
    if (next.assistant || entry?.assistant) {
      const url = new URL(location.href);
      url.searchParams.set('study', next.page === '调研看板' ? 'board' : 'people');
      url.searchParams.delete('conversation');
      url.searchParams.delete('view');
      if (next.assistant) {
        setAssistantOpened(true);
        if (workspace.activeId) url.searchParams.set('conversation', workspace.activeId);
        else url.searchParams.set('view', 'assistant');
      }
      history.replaceState(history.state, '', url);
    }
    setEntry(next);
  }
  function closeWorkbench() {
    const url = new URL(location.href);
    url.searchParams.delete('study');
    if (workspace.activeId) url.searchParams.set('conversation', workspace.activeId);
    else url.searchParams.set('view', 'assistant');
    history.replaceState(history.state, '', url);
    setAssistantOpened(true);
    setEntry(null);
  }
  const openImport = () => setImportOpen(true);
  const importDialog = canImport && importOpen && <Suspense fallback={<Spin fullscreen />}>
    <ImportModal open onClose={() => setImportOpen(false)} onSaved={async () => {
      await workspace.loadLibrary();
      void message.success(entry ? '资料已加入共享研究库。' : '资料已加入研究库，可以开始分析。');
    }} />
  </Suspense>;
  const renderHistory = (onSelect: () => void) => <div className={entry ? 'wb-history' : 'sidebar-inner'}>
    {!entry && <a className="brand" href={config.backUrl} title="返回工作台"><img className="brand-mark" src="/static/branding/replenishment-mark.png" alt="" width={44} height={44} /><span><strong>用研智能体</strong><small>图创 · 用户研究</small></span></a>}
    <div className="sidebar-new"><Button icon={<PlusOutlined />} onClick={() => { onSelect(); fresh(); }} disabled={workspace.locked}>新会话</Button></div>
    <Input className="history-search" aria-label="搜索历史会话" prefix={<SearchOutlined />} value={workspace.query} onChange={event => workspace.setQuery(event.target.value)} placeholder="搜索会话" allowClear maxLength={100} />
    <div className="history-caption"><span>历史会话</span><Tooltip title="刷新历史记录"><Button aria-label="刷新历史记录" type="text" size="small" loading={workspace.historyLoading} icon={<ReloadOutlined />} onClick={() => void workspace.loadHistory()} /></Tooltip></div>
    <div className="history-scroll">
      <Conversations rootClassName="research-conversations" activeKey={workspace.activeId || ''} onActiveChange={id => { onSelect(); void workspace.openConversation(id); }}
        items={workspace.conversations.map(row => ({ key: row.id, disabled: workspace.locked, icon: entry ? undefined : <MessageOutlined />,
          label: <div className="history-label" data-conversation-id={row.id}><strong title={row.title}>{row.title}</strong><span>{timeLabel(row.updated_at)} · {row.running ? '分析中' : `${row.turn_count} 次分析`}</span></div> }))}
        menu={item => ({ trigger: <Button aria-label={`会话操作：${workspace.conversations.find(row => row.id === item.key)?.title || ''}`} type="text" size="small" icon={<MoreOutlined />} disabled={workspace.locked} />,
          items: [{ key: 'rename', label: '重命名', icon: <EditOutlined />, disabled: workspace.locked }, { key: 'delete', label: '删除会话', icon: <DeleteOutlined />, danger: true, disabled: workspace.locked }],
          onClick: ({ key }) => { const row = workspace.conversations.find(row => row.id === item.key); if (row) { if (key === 'rename') renameDialog(row); else deleteDialog(row); } },
        })} />
      {!workspace.conversations.length && (workspace.historyLoading ? <div className="sidebar-loading"><Spin size="small" /></div> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={workspace.query ? '没有匹配的会话' : <span>还没有历史会话<br />开始提问后会自动保存</span>} />)}
      {workspace.historyMore && <Button block type="text" loading={workspace.historyLoading} onClick={() => void workspace.loadHistory(true)}>加载更多会话</Button>}
    </div>
    {!entry && <div className="sidebar-bottom"><span><CheckCircleFilled /> 自动保存 · 仅自己可见</span><a href={config.backUrl}><ArrowLeftOutlined /> 返回工作台</a></div>}
  </div>;

  const sidebar = !entry && renderHistory(() => setHistoryOpen(false));
  // Keep chat drafts and the conversation scroll position when switching workbench tabs.
  const chat = assistantOpened && <main className="chat-workspace" hidden={!!entry && !entry.assistant}>
      {!entry && <header className="workspace-header">
        <div className="workspace-heading">{mobile && <Button type="text" icon={<MenuOutlined />} aria-label="打开历史会话" onClick={() => setHistoryOpen(true)} />}<div><h1>{workspace.activeId ? workspace.title : '用研智能体'}</h1><span>{workspace.activeId ? '问题与分析已保存到当前会话' : '每一个洞察，都有据可查'}</span></div><Tag className="pilot-tag" bordered={false}>试运行</Tag></div>
        {mobile && <Button type="text" icon={<PlusOutlined />} aria-label="新会话" disabled={workspace.locked} onClick={fresh} />}
      </header>}
      <div className="chat-scroll" ref={workspace.scrollRef} aria-busy={workspace.opening}>
        <div className={`chat-content${workspace.turns.length ? '' : ' is-welcome'}`}>
          {workspace.opening && <div className="opening-indicator"><Spin size="small" />正在读取历史记录…</div>}
          {!workspace.turns.length && !workspace.opening && <div className="welcome-panel">
            <div className="welcome-overline"><span /> USER RESEARCH</div>
            <Welcome variant="borderless" icon={<div className="welcome-mark"><FileSearchOutlined /></div>}
              title={<span>从用户的声音里，<br className="mobile-break" />找到下一步方向</span>}
              description={<span>连接过去的问卷与深访，理解真实需求。<br />提出一个问题，让洞察和原文依据一起呈现。</span>} />
            <div className="welcome-capabilities"><span><FolderOpenOutlined />{workspace.libraryLoading ? '正在加载研究资料' : `${ready} 份研究资料`}</span><span><HistoryOutlined />历史会话自动保存</span><span><LinkOutlined />结论可追溯原文</span></div>
            <div className="prompts-heading">从一个具体的问题开始<span>试试这样问</span></div>
            <Prompts rootClassName="research-prompts" items={prompts} wrap onItemClick={({ data }) => { const prompt = prompts.find(item => item.key === data.key); if (prompt) { workspace.setQuestion(prompt.question); senderRef.current?.focus(); } }} />
            <div className="welcome-footnote">已有的研究，是每一次新探索的起点。</div>
          </div>}
          {workspace.turnsMore && <div className="older-action"><Button size="small" loading={workspace.opening} disabled={workspace.locked} onClick={() => void workspace.older()}>查看更早的分析</Button></div>}
          <div className="turn-list" aria-live="polite">
            {workspace.turns.map(turn => <article className="research-turn" key={turn.id} data-turn-id={turn.id}>
              <Bubble placement="end" shape="corner" content={turn.question} rootClassName="question-bubble"
                footer={<div className="question-footer">
                  <span className="turn-meta">{timeLabel(turn.created_at)} · {scopeLabel(turn.scope)}</span>
                  <CopyButton label="复制问题" getText={() => turn.question} />
                </div>} />
              <Bubble placement="start" variant="borderless" rootClassName="answer-bubble" avatar={<Avatar className="answer-avatar" src="/static/branding/research-owl.png" alt="用研助手" />}
                header={<span className="answer-author">用研智能体 <span title={turn.answer?.retrieval_ms != null
                  ? ['检索与准备 ' + turn.answer.retrieval_ms + ' 毫秒',
                    turn.answer.first_finding_ms != null && '首条发现 ' + (turn.answer.first_finding_ms / 1000).toFixed(1) + ' 秒',
                    turn.answer.generation_ms != null && '模型生成 ' + (turn.answer.generation_ms / 1000).toFixed(1) + ' 秒']
                    .filter(Boolean).join(' · ') : undefined}>
                  {answerLabel(turn)}
                  {turn.answer?.reused && ' · 已复用近期分析'}
                  {turn.status === 'running' ? ' · 正在分析' : turn.answer?.elapsed_ms != null &&
                    (turn.answer.expanding || turn.answer.expanded ? ' · 首版 ' : ' · ') + (turn.answer.elapsed_ms / 1000).toFixed(1) + ' 秒'}
                </span></span>}
                loading={turn.status === 'running' && !turn.answer} loadingRender={() => <div className="analysis-loading"><Spin size="small" /><span>正在检索研究资料和用户反馈…<small>完成后会自动保存到历史会话</small></span></div>}
                content={turn.answer ? <AnswerView answer={turn.answer} detailed={turn.scope.detailed} onEvidence={setEvidence}
                  onRetry={() => void workspace.send(turn, turn.scope.detailed ? 'detailed' : turn.scope.quick ? 'quick' : 'deep')}
                  onDeepen={turn.scope.quick && turn.status === 'complete' && turn.answer.mode !== 'access_changed'
                    ? () => void workspace.send(turn, 'deep') : undefined}
                  onDetail={!turn.scope.detailed && turn.status === 'complete' && turn.answer.mode !== 'access_changed'
                    ? () => void workspace.send(turn, 'detailed') : undefined}
                  disabled={workspace.locked || workspace.running || workspace.modelUnavailable}
                  onRequest={config.access.can_submit && turn.status === 'complete' && turn.answer.mode !== 'access_changed'
                    ? () => navigate({ page: '提报需求', question: turn.question, scope: turn.scope }) : undefined} />
                  : turn.status === 'failed' ? <div className="failed-answer"><Alert type="warning" showIcon title={turn.error || '分析未完成，请重新提交问题。'} /><Button type="link" disabled={workspace.locked} onClick={() => { workspace.setQuestion(turn.question); senderRef.current?.focus(); }}>重新填写此问题</Button></div> : null} />
            </article>)}
          </div>
        </div>
      </div>
      <div className="composer-area">
        {workspace.notice && <Alert type="warning" showIcon closable onClose={() => workspace.setNotice('')} title={workspace.notice} className="page-notice" />}
        {workspace.modelUnavailable && <Alert className="page-notice" type="warning" showIcon title="当前服务未配置 DGX Spark，请切回系统默认模型或联系管理员。" />}
        <div className="composer-scope">
          <Button className="knowledge-button" type="text" size="small" title={scopeLabel(workspace.scope)} icon={<FolderOpenOutlined />} onClick={() => setKnowledgeOpen(true)}>
            {mobile && !workspace.scope.kind && !workspace.scope.source_ids.length ? '全部资料' : scopeLabel(workspace.scope)}
          </Button>
          <div className="research-speed" role="group" aria-label="回答模式">
            {answerModes.map(option => <button key={option.key} type="button" aria-label={option.label}
              aria-pressed={workspace.answerMode === option.key} disabled={workspace.locked || workspace.running}
              onClick={() => workspace.setAnswerMode(option.key)} title={option.hint}>
              {mobile ? option.short : option.label}
            </button>)}
          </div>
          <Dropdown trigger={['click']} placement="topRight" disabled={workspace.locked || workspace.running}
            menu={{ selectable: true, selectedKeys: [workspace.model],
              items: (['default', 'spark'] as const).map(key => ({
                key, disabled: key === 'spark' && !config.sparkConfigured,
                label: <span className="model-option">
                  <span>{modelLabels[key]}<small>{key === 'default' ? '沿用原有用研模型' : config.sparkConfigured ? '公司部署 · 低推理强度' : '当前服务未配置'}</small></span>
                  {workspace.model === key && <CheckOutlined />}
                </span>,
                onClick: () => workspace.chooseModel(key),
              })),
            }}>
            <Button className="model-switch" icon={<RobotOutlined />} size="small" aria-label="切换分析模型"
              title={modelLabels[workspace.model]} disabled={workspace.locked || workspace.running}>
              {mobile && workspace.model === 'spark' ? 'DGX Spark' : modelLabels[workspace.model]}<DownOutlined />
            </Button>
          </Dropdown>
        </div>
        <Sender ref={senderRef} rootClassName="research-sender" value={workspace.question} onChange={value => workspace.setQuestion(value.slice(0, 3000))}
          submitType="enter" onSubmit={submitQuestion} disabled={workspace.locked || workspace.running} loading={workspace.busy}
          autoSize={{ minRows: 2, maxRows: 6 }} placeholder="描述你想分析的需求，例如：新手希望睫毛更容易佩戴，已有研究支持哪些改进方向？"
          onKeyDown={event => {
            if (event.key !== 'Enter') return;
            if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return false;
            if (event.shiftKey || event.altKey) return;
            if (event.repeat || event.ctrlKey || event.metaKey) {
              event.preventDefault();
              if (!event.repeat) submitQuestion();
              return false;
            }
          }}
          prefix={canImport ? <Tooltip title="添加资料到共享研究库"><Button aria-label="添加研究资料" type="text" icon={<PaperClipOutlined />} onClick={openImport} /></Tooltip> : <FileSearchOutlined className="sender-prefix" />}
          suffix={(_, { components: { SendButton } }) =>
            <SendButton aria-label="开始分析" title="发送问题（Enter）" loading={workspace.busy} disabled={!canSend} />}
          footer={<div className="sender-footer"><span><CheckCircleFilled /> 自动保存到当前会话</span>
            <span>{workspace.running ? '正在分析，完成后可继续提问' : <>{workspace.question.length > 0 && `${workspace.question.length} / 3000 · `}Enter 发送 · Shift + Enter 换行</>}</span>
          </div>} />
        <p className="composer-note">结论仅适用于当前研究样本；点击蓝色出处查看已保存原文。</p>
      </div>
    </main>;
  return <div className={entry ? undefined : 'research-app'}>
    {entry ? <Suspense fallback={entry.intro ? <div className="research-intro" aria-busy="true" /> : <Spin fullscreen/>}>
      <Workbench entry={entry} onClose={closeWorkbench} onNavigate={navigate}
        renderHistory={renderHistory} conversationTitle={workspace.activeId ? workspace.title : undefined}
        onImport={canImport ? openImport : undefined}
        management={canManage && <Suspense fallback={<Spin />}>
          <PermissionManagement library={workspace.library} loading={workspace.libraryLoading}
            locked={workspace.locked || workspace.running} reload={workspace.loadLibrary}
            onRemoved={id => workspace.setScope(prev => ({ ...prev, source_ids: prev.source_ids.filter(key => key !== id) }))} />
        </Suspense>}
        sources={workspace.library.sources} libraryLoading={workspace.libraryLoading}
        libraryError={workspace.libraryError} reloadLibrary={workspace.loadLibrary}>
        {chat}
      </Workbench>
    </Suspense> : <>
      {!mobile && <aside className="history-sidebar" aria-label="历史会话">{sidebar}</aside>}
      {chat}
    </>}
    {!entry && mobile && <Drawer placement="left" title="历史会话" open={historyOpen} onClose={() => setHistoryOpen(false)} size="min(340px, 90vw)" className="history-drawer" styles={{ body: { padding: 0 } }}>{sidebar}</Drawer>}
    <Suspense fallback={null}>{knowledgeOpen && <KnowledgePanel open={knowledgeOpen} onClose={() => setKnowledgeOpen(false)} library={workspace.library} loading={workspace.libraryLoading}
      scope={workspace.scope} setScope={workspace.setScope} locked={workspace.locked} reload={workspace.loadLibrary} onNotice={text => void message.warning(text)} />}
    </Suspense>
    <EvidenceDrawer sources={evidence} onClose={() => setEvidence(null)} />
    {importDialog}
    <Modal title="重命名会话" open={!!rename} onCancel={() => !renaming && setRename(null)} okText="保存名称" cancelText="取消" confirmLoading={renaming} okButtonProps={{ disabled: !name.trim() }}
      onOk={async () => { if (!rename || !name.trim()) return; setRenaming(true); try { await workspace.rename(rename.id, name.trim()); setRename(null); } catch (error) { setRenameError(errorText(error)); } finally { setRenaming(false); } }}>
      <label className="rename-label" htmlFor="conversation-name">会话名称</label><Input id="conversation-name" value={name} maxLength={80} onChange={event => setName(event.target.value)} disabled={renaming} />
      {renameError && <Alert type="error" title={renameError} className="form-error" />}
    </Modal>
  </div>;
}
