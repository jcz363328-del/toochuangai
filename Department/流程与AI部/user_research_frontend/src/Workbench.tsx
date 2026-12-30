import { config, ownerLabel } from './api';
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Alert, App, Button, Drawer, Empty, Image, Input, Modal, Progress, Grid, Spin, Table, Tag } from 'antd';
import {
  AppstoreOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CloseOutlined,
  FilterOutlined,
  FormOutlined,
  MenuFoldOutlined,
  MenuOutlined,
  MenuUnfoldOutlined,
  PlusOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  TableOutlined,
  TeamOutlined,
  UploadOutlined,
} from '@ant-design/icons';
import { AvatarMark, clearDirectoryPages, StageLabel, useDirectory, UserDirectory } from './UserDirectory';
import { UserConstellation } from './UserConstellation';
import { numberLabel, stageTone } from './UserCharts';
import { UserImport } from './UserImport';
import { AssignTag, type DirectoryField } from './DirectorySettings';
import { api, errorText, timeLabel, safeHref, scopeLabel, type Source, type Decision, type Scope } from './api';
import { DecisionView } from './DecisionView';
import { matchesTopics, missingTopic, TopicFilters, TopicTags } from './Topics';
import { BoardCharts } from './BoardCharts';
import { HistoricalStudy, StudyControls, type Management } from './StudyManagement';
import './workbench.css';

type Dict = Record<string, string>;
type Project = {
  id: string;
  title: string;
  details: string;
  department: string;
  kind: string;
  target_count: number;
  received_count: number;
  valid_count: number;
  budget: string;
  currency: string;
  audience: string;
  due_date?: string;
  status: string;
  created_at: string;
  completed_at?: string;
  updated_at: string;
  conclusion: string;
  alerts: string[];
  source_url?: string;
  management?: Management;
  file_name?: string;
  notice_status: string;
  overlaps?: string[];
};
type LibraryStudy = Pick<Project, 'id' | 'title' | 'kind' | 'status' | 'alerts' | 'department'> & { source: Source };
type ResearchItem = Project | LibraryStudy;
type Overview = {
  directory_scope?: string;
  operator: boolean;
  can_manage_studies: boolean;
  workbench_admin: boolean;
  local_full_access: boolean;
  can_read_private: boolean;
  can_read_private_columns: boolean;
  can_view_portraits: boolean;
  can_edit_avatar?: boolean;
  can_import_users: boolean;
  can_add_tags: boolean;
  departments: string[];
  full: boolean;
  submit_departments: string[];
  can_view: boolean;
  projects: Project[];
  tags: DirectoryField[];
};
type User = {
  id: string;
  fields: Dict;
  revision?: number;
  portrait_id?: string | null;
  accounts?: { platform: string; value: string }[];
  images?: { id: string; kind: 'portrait' | 'product' }[];
  studies: Project[];
  history?: Record<string, { v: string; at: string }[]>;
};
type Study = {
  project: Project;
  metrics: { imported: number; users: number; anonymous: number; pending: number };
  history: { received_count: number; valid_count: number; note: string; recorded_at: string; event_type: string }[];
  stats: Record<string, { answered: number; values: Record<string, number> }>;
};
type Pending = { id: string; match_status: string; answers: Dict; user_id: string };
type Preview = { total: number; counts: Record<string, number>; digest: string; issues: number[]; saved: boolean };
export type Entry = { page: string; assistant?: boolean; question?: string; id?: string; scope?: Scope; intro?: boolean };
type Run = (fn: () => Promise<void>) => Promise<void>;
const stages: Dict = { queued: '排队中', active: '进行中', done: '已完成', paused: '已暂停', unknown: '状态待确认' };
const stageTones: Dict = { queued: 'amber', active: 'blue', done: 'green', paused: 'purple', unknown: 'slate' };

function sourceStage(stage: string) {
  // A saved copy can still be collecting responses. Match terminal catalog labels including suffixes.
  const label = stage.trim().split(/[（(\s]/)[0].toLowerCase();
  if (/^(已?(完成|结束|结项|关闭|终止|归档)|done|closed|completed|finished)$/.test(label)) return 'done';
  if (['进行中', '收集中', 'active'].includes(label)) return 'active';
  if (['排队中', '待开始', 'queued'].includes(label)) return 'queued';
  if (['已暂停', '暂停', 'paused'].includes(label)) return 'paused';
  return 'unknown';
}

function libraryStudies(sources: Source[]): LibraryStudy[] {
  return sources
    .filter((s) => !s.origin?.startsWith('project:') && (s.kind === '调研' || s.kind === '深访'))
    .map((source) => ({
      id: 'source:' + source.id,
      title: source.title,
      kind: source.kind === '调研' ? '问卷' : '深访',
      status: sourceStage(source.stage),
      alerts: source.sync_error ? ['同步异常'] : !source.url && !source.local_url ? ['待补充链接']
        : source.status !== 'ready' && source.submissions?.count !== 0 ? ['待补充正文']
        : source.submissions?.stale ? ['提交数待更新'] : [],
      source, department: ownerLabel(source.departments),
    }));
}

const dateFormatter = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' });
function itemDate(item: ResearchItem) {
  return dateFormatter.format(new Date('source' in item ? item.source.updated_at : item.created_at));
}

function matches(item: ResearchItem, filters: Dict) {
  if (filters.kind && item.kind !== filters.kind) return false;
  if (filters.status && item.status !== filters.status) return false;
  if (filters.alert && !item.alerts.length) return false;
  if (filters.department && !item.department.split('、').includes(filters.department)) return false;
  if ((filters.topic || filters.subtopic) && (!('source' in item) || !matchesTopics(item.source, filters))) return false;
  if (filters.from && itemDate(item) < filters.from) return false;
  if (filters.to && itemDate(item) > filters.to) return false;
  if (!filters.q) return true;
  const fields = 'source' in item ? [item.source.topic, item.source.subtopic] : [item.details, item.conclusion, item.audience];
  return [item.title, item.id, ...fields].join(' ').toLowerCase().includes(filters.q.trim().toLowerCase());
}

function filterLabel(key: string, value: string) {
  if (key === 'status') return stages[value];
  if (key === 'alert') return '仅异常';
  if (key === 'from') return '从 ' + value;
  if (key === 'to') return '至 ' + value;
  if (key === 'topic' || key === 'subtopic') {
    const name = key === 'topic' ? '主主题' : '子主题';
    return value === missingTopic ? '未填' + name : name + ' · ' + value;
  }
  return value;
}

function submissionLabel(source: Source) {
  const stats = source.submissions;
  if (source.kind === '深访') return '访谈原文';
  if (stats?.count != null) return '已提交 ' + numberLabel(stats.count) + ' 条';
  return stats?.tables.length ? stats.tables.length + ' 张结果表' : '提交数待补充';
}

const events: Dict = {
  start: '接单',
  manual: '手动更新',
  sync: '飞书同步',
  sync_error: '同步异常',
  import: '结果导入',
  finish: '已归档',
};
const statuses: Dict = { created: '新建', matched: '补充', conflict: '待核对', anonymous: '匿名', skipped: '跳过重复' };
const notices: Dict = { pending: '等待飞书推送', sending: '飞书推送中', sent: '已通知用户体验与运营部', failed: '飞书通知未全部发出，将自动重试' };
const read = <T,>(path: string, params: Dict = {}) => api<T>('/workbench/' + path + '?' + new URLSearchParams(params));
const send = <T,>(path: string, data: unknown) =>
  api<T>('/workbench/' + path, { method: 'POST', body: data instanceof FormData ? data : JSON.stringify(data) });
const values = (form: HTMLFormElement) => Object.fromEntries(new FormData(form)) as Dict;
const options = (items: string[]) =>
  items.map((x) => (
    <option key={x} value={x}>
      {x}
    </option>
  ));
const identity = (id: string) => id.slice(0, 8).toUpperCase();
const unit = (p: Project) => (p.kind === '问卷' ? '份' : '场');
function Label({ name, children }: { name: string; children: ReactNode }) {
  return (
    <label className="wb-label">
      <span>{name}</span>
      {children}
    </label>
  );
}
function Meter({ p }: { p: Project }) {
  return (
    <div className="wb-meter">
      <span>
        {p.valid_count} / {p.target_count} {unit(p)}有效
      </span>
      <Progress
        percent={Math.min(100, Math.round((p.valid_count / p.target_count) * 100))}
        size="small"
        showInfo={false}
        strokeColor={p.status === 'done' ? '#139878' : '#436fe6'}
      />
    </div>
  );
}
function ReportHeader({ item }: { item: ResearchItem }) {
  const status = item.status === 'unknown' && 'source' in item ? item.source.stage : '';
  return (
    <small className="wb-report-head">
      <span>{'source' in item ? '资料库 · ' : ''}{item.department} · {item.kind}</span>
      <span className={'wb-stage tone-' + stageTones[item.status]}>
        <i className="wb-dot" />
        {status || stages[item.status]}
      </span>
    </small>
  );
}

function LibraryReport({ item, children, manage }: { item: LibraryStudy; children: ReactNode; manage?: () => void }) {
  const { source } = item;
  return (
    <article className="wb-report wb-source" data-stage={item.status}>
      <ReportHeader item={item} />
      <a href={safeHref(source.local_url || source.url)} target="_blank" rel="noopener noreferrer">
        <strong>{item.title}</strong>
      </a>
      {children}
      <small className="wb-row">
        <span title={source.submissions?.note}>{submissionLabel(source)}</span>
        {item.alerts.map((x) => <Tag key={x} color="warning">{x}</Tag>)}
        <span className="wb-source-date">更新于 {itemDate(item)}</span>
        {manage ? <Button className="study-manage" size="small" type="link" onClick={manage}>管理调研</Button> : <ArrowRightOutlined />}
      </small>
    </article>
  );
}

function Report({ p, open }: { p: Project; open: (id: string) => void }) {
  return (
    <button className="wb-report" data-stage={p.status} onClick={() => open(p.id)}>
      <ReportHeader item={p} />
      <strong>{p.title}</strong>
      <Meter p={p} />
      {p.conclusion && <p>{p.conclusion}</p>}
      <div className="wb-row">
        {p.alerts?.map((x) => (
          <Tag key={x} color="warning">
            {x}
          </Tag>
        ))}
        <small>{p.due_date || '待排期'}</small>
        <ArrowRightOutlined />
      </div>
    </button>
  );
}

type WorkbenchProps = {
  entry: Entry;
  onNavigate?: (entry: Entry) => void;
  renderHistory?: (onSelect: () => void) => ReactNode;
  conversationTitle?: string;
  children?: ReactNode;
  management?: ReactNode;
  onImport?: () => void;
  onClose: () => void;
  sources: Source[];
  libraryLoading: boolean;
  libraryError: boolean;
  reloadLibrary: () => Promise<unknown>;
};

export default function Workbench({ entry, onNavigate, renderHistory, conversationTitle, children, onClose, management, onImport, sources, libraryLoading, libraryError, reloadLibrary }: WorkbenchProps) {
  const { message } = App.useApp();
  const [data, setData] = useState<Overview>();
  // Preserve the page and its filters when switching to the assistant.
  const { page, assistant } = entry;
  const currentPage = assistant ? '用研助手' : page;
  function setPage(title: string) {
    onNavigate?.(title === '用研助手' ? { ...entry, assistant: true }
      : title === page ? { ...entry, assistant: false } : { page: title });
    setMenu(false);
  }
  const [intro, setIntro] = useState(!!entry.intro);
  const [boardView, setBoardView] = useState<'cards' | 'table'>('cards');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [overviewError, setOverviewError] = useState('');
  const [pid, setPid] = useState(entry.id || '');
  const [historyId, setHistoryId] = useState('');
  const [receipt, setReceipt] = useState('');
  const [revision, bump] = useState(0);
  const [upload, setUpload] = useState<string>();
  const [filters, setFilters] = useState<Dict>({});
  const [filtersOpen, setFiltersOpen] = useState(false);
  const mobile = Grid.useBreakpoint().md === false;
  const [folded, setFolded] = useState(false);
  const [menu, setMenu] = useState(false);
  const [uid, setUid] = useState('');
  const content = useRef<HTMLDivElement>(null);
  const filterBar = useRef<HTMLDivElement>(null);
  const board = useRef<HTMLElement>(null);
  const peopleActive = page === '用户管理';
  const boardActive = page === '调研看板';
  const managing = page === '权限管理';
  const directory = useDirectory(peopleActive && !!data?.can_view, revision, data?.directory_scope, data?.tags);
  useEffect(() => {
    if (boardActive && !libraryLoading) void reloadLibrary();
  }, [boardActive, libraryLoading, reloadLibrary]);
  useEffect(() => {
    content.current?.scrollTo(0, 0);
  }, [page]);
  useLayoutEffect(() => {
    // When filtering from deep in the grid, bring the first match back below the sticky controls.
    if (!board.current || !filterBar.current) return;
    const gap = board.current.getBoundingClientRect().top - filterBar.current.getBoundingClientRect().bottom;
    if (gap < 0) content.current?.scrollBy(0, gap - 12);
  }, [filters]);
  const refresh = useCallback(async () => {
    try {
      setData(await read<Overview>('overview'));
    } catch (error) {
      clearDirectoryPages();
      setData(undefined);
      throw error;
    }
    setOverviewError('');
    bump((x) => x + 1);
  }, []);
  const run: Run = useCallback(
    async (fn) => {
      setBusy(true);
      setErr('');
      try {
        await fn();
      } catch (e) {
        if (fn === refresh) {
          setOverviewError(errorText(e));
        } else {
          setErr(errorText(e));
          void message.error(errorText(e));
        }
      } finally {
        setBusy(false);
      }
    },
    [message, refresh],
  );
  useEffect(() => {
    void run(refresh);
    function onPermissionsSaved() {
      clearDirectoryPages();
      void run(refresh);
    }
    window.addEventListener('research-controls-saved', onPermissionsSaved);
    return () => window.removeEventListener('research-controls-saved', onPermissionsSaved);
  }, [refresh, run]);
  useEffect(() => {
    let live = true;
    async function check() {
      try {
        const latest = await read<Overview>('overview');
        if (!live) return;
        if (
          data &&
          (data.directory_scope !== latest.directory_scope ||
            data.operator !== latest.operator ||
            data.can_manage_studies !== latest.can_manage_studies ||
            data.workbench_admin !== latest.workbench_admin ||
            data.local_full_access !== latest.local_full_access ||
            data.can_read_private !== latest.can_read_private ||
            data.can_read_private_columns !== latest.can_read_private_columns ||
            data.can_view_portraits !== latest.can_view_portraits ||
            data.can_edit_avatar !== latest.can_edit_avatar ||
            data.can_import_users !== latest.can_import_users ||
            data.can_add_tags !== latest.can_add_tags ||
            data.full !== latest.full ||
            String(data.submit_departments) !== String(latest.submit_departments) ||
            String(data.departments) !== String(latest.departments))
        ) {
          clearDirectoryPages();
          setData(undefined);
          location.reload();
        } else {
          setData(latest);
          setOverviewError('');
          if (boardActive) void reloadLibrary();
        }
      } catch (error) {
        if (!live) return;
        clearDirectoryPages();
        if (data) onClose();
        else setOverviewError(errorText(error));
      }
    }
    const t = setInterval(check, 60000);
    window.addEventListener('focus', check);
    return () => {
      live = false;
      clearInterval(t);
      window.removeEventListener('focus', check);
    };
  }, [data, onClose, boardActive, reloadLibrary]);
  const projects = data?.projects || [];
  const manageStudies = data?.can_manage_studies ?? config.access.can_manage_studies;
  const historical = manageStudies && historyId ? sources.find(s => s.id === historyId) : undefined;
  const libraryItems = libraryError ? [] : libraryStudies(sources);
  const studies: ResearchItem[] = [...projects, ...libraryItems];
  const filtered = studies.filter((item) => matches(item, filters));
  const attentionCount = studies.filter((p) => p.alerts.length).length;
  const activeFilters = Object.entries(filters).filter(([key, value]) => key !== 'q' && value);
  const isFiltered = activeFilters.length > 0 || !!filters.q?.trim();
  const stageOptions = Object.entries(stages).filter(
    ([key]) => !['paused', 'unknown'].includes(key) || filters.status === key || studies.some((p) => p.status === key),
  );
  const dateLabel = !libraryItems.length ? '提报日期' : projects.length ? '提报 / 资料更新日期' : '资料更新日期';
  const topicControls = {
    selection: filters,
    onChange: (topic: string, subtopic: string) => setFilters((prev) => ({ ...prev, topic, subtopic })),
  };
  const showTopics = !!(libraryItems.length || filters.topic || filters.subtopic);
  // Each chart keeps its own alternatives available while following the other filters.
  const stageItems = boardActive ? studies.filter((item) => matches(item, { ...filters, status: '' })) : [];
  const topicItems = boardActive ? libraryItems.filter((item) => matches(item, { ...filters, topic: '', subtopic: '' })) : [];
  const update = (k: string, v: string) => setFilters((x) => ({ ...x, [k]: v }));
  const canSubmit = !!data?.submit_departments.length;
  const modules = [
    { title: '用户管理', icon: <TeamOutlined /> },
    { title: '用研助手', icon: <RobotOutlined /> },
    { title: '调研看板', icon: <AppstoreOutlined /> },
    ...(canSubmit ? [{ title: '提报需求', icon: <FormOutlined /> }] : []),
    ...(management ? [{ title: '权限管理', icon: <SafetyCertificateOutlined /> }] : []),
  ];
  const phase = directory.query.filters.BT;
  const statusRows = peopleActive
    ? [
        { name: '全部阶段', key: '', count: directory.result?.summary?.all, tone: 'slate' },
        ...(directory.result?.facets?.BT || []).map(([key, count]) => ({
          name: key,
          key,
          count,
          tone: stageTone(key),
        })),
      ]
    : [
        { name: '全部调研', key: '', count: studies.length, tone: 'slate' },
        ...stageOptions.map(([key, name]) => ({
          name,
          key,
          count: studies.filter((p) => p.status === key).length,
          tone: stageTones[key],
        })),
        { name: '异常预警', key: 'alert', count: attentionCount, tone: 'red' },
      ];
  const currentStatus = peopleActive ? (phase === undefined ? '' : phase) : filters.alert ? 'alert' : filters.status || '';
  const scopeLabel = data && (
    <span className="wb-scope">
      <SafetyCertificateOutlined />
      {data.local_full_access ? '本地开发管理员 · 全部权限' : data.workbench_admin
        ? canSubmit ? '用研管理员 · 可提报' : '用研管理员 · 无提报权限'
        : data.operator
          ? '用户部经办人'
          : data.can_read_private
            ? '本地管理员 · 全部可见'
            : data.can_view_portraits
              ? '本地测试 · 可预览客户照片'
              : data.can_read_private_columns
                ? '用户保密列只读'
                : data.full
                  ? '全部调研 · 保密信息隐藏'
                  : '按部门授权'}
    </span>
  );
  if ((data && !data.can_view) || (!data && config.access.group === 'NONE' && config.access.can_submit)) {
    return <main className="wb-layout" style={{ height: '100dvh' }}>
      <div className="wb-main">
        <header className="wb-toolbar">
          <Button type="text" icon={<ArrowLeftOutlined />} onClick={onClose}>返回工作台</Button>
          <span className="wb-current">调研需求</span>
          {management}
        </header>
        <div className="wb-scroll">
          <div className="wb wb-content wb-stack" style={{ maxWidth: 824 }}>
            {(overviewError || err) && <Alert type="error" title={overviewError || err} showIcon
              action={overviewError && <Button onClick={() => void run(refresh)}>重试</Button>} />}
            {!data ? (busy && <Spin />) : receipt ? <div className="wb-box wb-stack">
              <Alert type="success" showIcon title={'提报成功 · ' + identity(receipt)}
                description="需求已进入用户体验与运营部的待办，飞书通知已排队。请保留编号以便跟进。" />
              <div><Button type="primary" onClick={() => setReceipt('')}>继续提报</Button></div>
            </div> : <Spin spinning={busy}>
              <RequestForm data={data} initial="" run={run} open={setPid}
                submitted={async id => setReceipt(id)} />
            </Spin>}
          </div>
        </div>
      </div>
    </main>;
  }
  if (intro) {
    return (
      <main className="research-intro">
        <UserConstellation
          directory={directory.result}
          fields={data?.tags || []}
          loading={!overviewError && directory.loading}
          onEnter={() => setIntro(false)}
        />
      </main>
    );
  }
  const sidebar = (
    <aside className={'wb-side' + (folded && !mobile ? ' is-folded' : '')}>
      <div className="wb-logo">
        <img src="/static/branding/replenishment-mark.png" alt="" width={34} height={34} />
        <strong>用户调研工作台</strong>
        {mobile && <Button type="text" aria-label="关闭导航" icon={<CloseOutlined />} onClick={() => setMenu(false)} />}
      </div>
      <div className="wb-side-scroll">
        <nav className="wb-nav" aria-label="工作台导航">
          {modules.map(({ title, icon }) => (
            <button
              key={title}
              title={title}
              aria-label={title}
              aria-current={currentPage === title ? 'page' : undefined}
              onClick={() => setPage(title)}
            >
              {icon}
              <span>{title}</span>
            </button>
          ))}
        </nav>
        {assistant ? renderHistory?.(() => setMenu(false)) : data && !managing && (
          <section className="wb-status">
            <h3>{peopleActive ? '用户阶段' : '调研状态'}</h3>
            {statusRows.map(({ name, key, count, tone }) => (
              <button
                key={key}
                className={'tone-' + tone}
                title={name}
                aria-pressed={(peopleActive || boardActive) && currentStatus === key}
                onClick={() => {
                  if (peopleActive) directory.filter('BT', key || undefined);
                  else if (boardActive) {
                    setFilters((prev) => key ? {
                      ...prev,
                      status: key === 'alert' ? '' : key,
                      alert: key === 'alert' ? '1' : '',
                    } : {});
                  } else {
                    setFilters(key === 'alert' ? { alert: '1' } : { status: key });
                  }
                  setPage(peopleActive ? '用户管理' : '调研看板');
                  content.current?.scrollTo(0, 0);
                }}
              >
                <i className="wb-dot" />
                <span>{name}</span>
                <b>{count === undefined ? '—' : numberLabel(count)}</b>
              </button>
            ))}
          </section>
        )}
      </div>
      {mobile && scopeLabel}
      <button className="wb-return" title="返回工作台" aria-label="返回工作台" onClick={() => location.assign(config.backUrl)}>
        <ArrowLeftOutlined />
        <span>返回工作台</span>
      </button>
    </aside>
  );
  return (
    <Drawer
      open
      onClose={onClose}
      size="100vw"
      push={false}
      closable={false}
      aria-label="用户调研工作台"
      rootClassName="wb-shell"
      styles={{ body: { padding: 0, overflow: 'hidden' } }}
    >
      <div className="wb-layout">
        {mobile ? (
          <Drawer
            open={menu}
            placement="left"
            size="min(275px,90vw)"
            rootClassName="wb-menu"
            aria-label="工作台菜单"
            closable={false}
            onClose={() => setMenu(false)}
          >
            {sidebar}
          </Drawer>
        ) : (
          sidebar
        )}
        <div className="wb-main">
          <div className="wb-toolbar">
            <Button
              type="text"
              aria-label={mobile ? '打开导航' : folded ? '展开导航' : '收起导航'}
              icon={mobile ? <MenuOutlined /> : folded ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
              onClick={() => (mobile ? setMenu(true) : setFolded(!folded))}
            />
            <span className="wb-crumb">调研工作台</span>
            <span className="wb-current">{currentPage}</span>
            <div className="wb-actions">
              {!mobile && (assistant && conversationTitle
                ? <span className="wb-conversation-title" title={conversationTitle}>{conversationTitle}</span>
                : scopeLabel)}
              <Button
                aria-label="刷新"
                icon={<ReloadOutlined />}
                type="text"
                disabled={busy}
                onClick={() => {
                  void run(refresh);
                  void reloadLibrary();
                }}
              >
                {!mobile && '刷新'}
              </Button>
              <Button
                type="text"
                aria-label="关闭工作台"
                title="关闭工作台"
                icon={<CloseOutlined />}
                onClick={onClose}
              />
            </div>
          </div>
          {children}
          <div className="wb-scroll" ref={content} hidden={assistant}>
            <div className={'wb wb-content' + (boardActive ? ' wb-board-page' : peopleActive ? ' wb-directory-page' : '')}>
              {(overviewError || err) && <Alert type="error" title={overviewError || err} showIcon />}
              {(boardActive || managing) && libraryError && (
                <Alert type="warning" title={boardActive ? "研究资料加载失败，当前仅显示工作台项目。请点击刷新重试。" : "研究资料加载失败，请点击刷新重试。"} showIcon />
              )}
              {managing && management}
              <Spin spinning={busy || (boardActive && libraryLoading)}>
                {data && boardActive && !libraryLoading && (
                  <>
                    <div className="wb-row wb-title">
                      <div>
                        <h2>{page}</h2>
                        <small>
                          共 {studies.length} 项调研 · 问卷 {studies.filter((p) => p.kind === '问卷').length} · 深访{' '}
                          {studies.filter((p) => p.kind === '深访').length}
                          {attentionCount > 0 && <span> · {attentionCount} 项需要关注</span>}
                        </small>
                      </div>
                      {(onImport || canSubmit) && (
                        <div className="wb-row">
                          {onImport && <Button icon={<UploadOutlined />} onClick={onImport}
                            title="添加资料到共享研究库" aria-label="添加资料到共享研究库">
                            添加资料
                          </Button>}
                          {canSubmit && <Button
                            type="primary"
                            icon={<PlusOutlined />}
                            onClick={() => setPage('提报需求')}
                          >
                            提报调研
                          </Button>}
                        </div>
                      )}
                    </div>
                    <BoardCharts
                      stages={stageOptions.map(([key, name]) => ({
                        key, name, tone: stageTones[key], count: stageItems.filter((p) => p.status === key).length,
                      }))}
                      sources={topicItems.map((p) => p.source)}
                      filters={filters}
                      onStatus={(key) => update('status', key)}
                      onTopics={topicControls.onChange}
                    />
                    <div ref={filterBar} className={'wb-filters' + (mobile && !filtersOpen ? ' is-compact' : '')}>
                      <Input.Search
                        allowClear
                        placeholder="搜索主题、需求或结论"
                        value={filters.q || ''}
                        onChange={(e) => update('q', e.target.value)}
                      />
                      {mobile && (
                        <Button className="wb-filter-toggle" icon={<FilterOutlined />} aria-expanded={filtersOpen}
                          aria-label={filtersOpen ? '收起筛选' : '展开筛选'}
                          onClick={() => setFiltersOpen(!filtersOpen)}>
                          {filtersOpen ? '收起' : '筛选'}{activeFilters.length ? ' · ' + activeFilters.length : ''}
                        </Button>
                      )}
                      {showTopics && <TopicFilters sources={libraryItems.map((p) => p.source)} {...topicControls} />}
                      {(
                        [
                          ['kind', '全部形式', ['问卷', '深访']],
                          ['department', '全部部门', [...new Set(studies.flatMap((p) => p.department.split('、')))]],
                        ] as [string, string, string[]][]
                      ).map(([k, label, opts]) => (opts.length > 0 || filters[k]) && (
                        <select
                          key={k}
                          aria-label={label}
                          value={filters[k] || ''}
                          onChange={(e) => update(k, e.target.value)}
                        >
                          <option value="">{label}</option>
                          {options(opts)}
                        </select>
                      ))}
                      <select
                        value={filters.status || ''}
                        aria-label="状态"
                        onChange={(e) => update('status', e.target.value)}
                      >
                        <option value="">全部状态</option>
                        {stageOptions.map(([k, v]) => (
                          <option value={k} key={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                      <div className="wb-dates">
                        {['from', 'to'].map((k, i) => (
                          <input
                            key={k}
                            aria-label={dateLabel + (i ? '截至' : '起始')}
                            title={dateLabel + (i ? '截至' : '起始')}
                            type="date"
                            value={filters[k] || ''}
                            onChange={(e) => update(k, e.target.value)}
                          />
                        ))}
                      </div>
                      <div className="wb-filter-actions">
                        <label>
                          <input
                            type="checkbox"
                            checked={!!filters.alert}
                            onChange={(e) => update('alert', e.target.checked ? '1' : '')}
                          />{' '}
                          仅异常
                        </label>
                        <Button type="text" onClick={() => setFilters({})}>
                          清空
                        </Button>
                      </div>
                    </div>
                    <section ref={board} className="wb-board" aria-label="调研明细">
                      <div className="wb-board-heading">
                        <div className="wb-board-meta">
                          <h3>调研明细 <small aria-live="polite">
                            {isFiltered && <b>匹配 {filtered.length} 项 · </b>}共 {studies.length} 项
                          </small></h3>
                          {activeFilters.map(([key, value]) => {
                            const label = filterLabel(key, value);
                            return (
                              <button key={key} type="button" aria-label={'取消筛选 ' + label}
                                onClick={() => update(key, '')}>
                                {label}<CloseOutlined />
                              </button>
                            );
                          })}
                        </div>
                        <div className="wb-chart-toggle wb-view-switch" role="group" aria-label="调研视图">
                          <button type="button" aria-label="卡片视图" aria-pressed={boardView === 'cards'}
                            onClick={() => setBoardView('cards')}><AppstoreOutlined />卡片</button>
                          <button type="button" aria-label="表格视图" aria-pressed={boardView === 'table'}
                            onClick={() => setBoardView('table')}><TableOutlined />表格</button>
                        </div>
                      </div>
                      {!filtered.length ? (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
                          description={studies.length ? '没有符合筛选条件的调研' : '暂无调研'}>
                          {!!studies.length && <Button onClick={() => setFilters({})}>清空筛选</Button>}
                        </Empty>
                      ) : boardView === 'cards' ? (
                        <div className="wb-results">
                          {filtered.map((p) => 'source' in p ? (
                            <LibraryReport key={p.id} item={p} manage={manageStudies ? () => setHistoryId(p.source.id) : undefined}>
                              <TopicTags source={p.source} {...topicControls} />
                            </LibraryReport>
                          ) : <Report key={p.id} p={p} open={setPid} />)}
                        </div>
                      ) : (
                        <Table<ResearchItem>
                          size="small"
                          rowKey="id"
                          dataSource={filtered}
                          scroll={{ x: showTopics ? 990 : 815 }}
                          columns={[
                            {
                              title: '调研名称',
                              render: (_, p) => 'source' in p ? (
                                <><a href={safeHref(p.source.local_url || p.source.url)} target="_blank" rel="noopener noreferrer">
                                  <Tag>资料库</Tag>{p.title}
                                </a>{manageStudies && <Button size="small" type="link" onClick={() => setHistoryId(p.source.id)}>管理调研</Button>}</>
                              ) : (
                                <Button type="link" onClick={() => setPid(p.id)}>
                                  {p.title}
                                </Button>
                              ),
                            },
                            { title: '主题标签', hidden: !showTopics, width: 185, render: (_, p) =>
                              'source' in p ? <TopicTags source={p.source} {...topicControls} /> : '—' },
                            { title: '提报部门', dataIndex: 'department', width: 148 },
                            { title: '形式', dataIndex: 'kind' },
                            { title: '状态', render: (_, p) => 'source' in p ? p.source.stage || '未标注' : stages[p.status] },
                            { title: '进度', render: (_, p) => 'source' in p
                              ? <span title={p.source.submissions?.note}>{submissionLabel(p.source)}{p.alerts.map(a => <Tag key={a} color="warning">{a}</Tag>)}</span>
                              : <Meter p={p} /> },
                            { title: dateLabel, render: (_, p) => itemDate(p) },
                            { title: '交付日', hidden: !projects.length, render: (_, p) => 'source' in p ? '—' : p.due_date },
                          ]}
                        />
                      )}
                    </section>
                  </>
                )}
                {data && canSubmit && page === '提报需求' && (
                  <RequestForm
                    data={data}
                    key={entry.question}
                    initial={entry.question || ''}
                    scope={entry.scope}
                    run={run}
                    open={setPid}
                    submitted={async (id) => {
                      await refresh();
                      setPage('调研看板');
                      setPid(id);
                    }}
                  />
                )}
                {data && page === '用户管理' && (
                  <UserDirectory
                    directory={directory}
                    operator={data.operator}
                    canReadPrivate={data.can_read_private}
                    canReadPrivateColumns={data.can_read_private_columns}
                    canImport={data.can_import_users}
                    canAddTags={data.can_add_tags}
                    refresh={refresh}
                    tags={data.tags}
                    open={setUid}
                    upload={() => setUpload('users')}
                  />
                )}
              </Spin>
            </div>
          </div>
        </div>
      </div>
      {data && uid && (
        <UserPanel
          key={uid}
          uid={uid}
          data={data}
          run={run}
          open={setUid}
          refresh={refresh}
          openStudy={(id) => {
            setUid('');
            setPid(id);
          }}
        />
      )}
      {historical && <HistoricalStudy key={historical.id} source={historical} close={() => setHistoryId('')} reload={reloadLibrary} />}
      {data && pid && (
        <ProjectPanel
          key={pid}
          id={pid}
          run={run}
          data={data}
          close={() => setPid('')}
          refresh={async () => { await Promise.all([refresh(), reloadLibrary()]); }}
          busy={busy}
          revision={revision}
          upload={() => setUpload('results')}
        />
      )}
      {upload === 'users' && data?.can_import_users && (
        <UserImport close={() => setUpload(undefined)} refresh={refresh} />
      )}
      {upload === 'results' && data?.operator && (
        <ImportFile
          id={pid}
          close={() => setUpload(undefined)}
          refresh={refresh}
          run={run}
          busy={busy}
        />
      )}
    </Drawer>
  );
}

function RequestForm({
  data,
  initial,
  scope,
  run,
  open,
  submitted,
}: {
  data: Overview;
  initial: string;
  scope?: Scope;
  run: Run;
  open: (id: string) => void;
  submitted: (id: string) => Promise<void>;
}) {
  const [kind, setKind] = useState('问卷');
  const [title, setTitle] = useState(initial.slice(0, 80));
  const [details, setDetails] = useState(initial);
  const [audience, setAudience] = useState('');
  const [decision, setDecision] = useState<Decision>();
  const [problem, setProblem] = useState('');
  const [force, setForce] = useState(false);
  const [followups, setFollowups] = useState('');
  const scoped = !!(scope?.kind || scope?.source_ids.length);
  const resolved = decision?.status === 'sufficient' && !force;
  const [matched, setMatched] = useState<{
    rows: Project[];
    method: string;
    sources: { title: string; local_url: string }[];
    library_error?: boolean;
  }>();
  const [requestId] = useState(() => Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'));
  useEffect(() => {
    setProblem('');
    setDecision(undefined);
    setMatched(undefined);
    setForce(false);
    if (!data.can_view || !details.trim()) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      void api<Decision>('/workbench/assess', {
        method: 'POST', body: JSON.stringify({ title, details, audience, scope }), signal: abort.signal,
      }).then(d => { if (!abort.signal.aborted) setDecision(d); })
        .catch(e => { if (!abort.signal.aborted) setProblem(errorText(e)); });
    }, 420);
    return () => { abort.abort(); clearTimeout(timer); };
  }, [title, details, audience, scope, data.can_view]);
  return (
    <div className={data.can_view ? "wb-grid" : undefined}>
      <form
        className="wb-box wb-stack"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          if (resolved) return;
          form.set('request_id', requestId);
          if (scoped) form.set('scope', JSON.stringify(scope));
          if (force) form.set('new_research', '1');
          if (followups.trim()) form.set('followups', followups);
          void run(async () => {
            const result = await send<{ id: string } | { resolved: true; decision: Decision }>('submit', form);
            if ('resolved' in result) setDecision(result.decision);
            else await submitted(result.id);
          });
        }}
      >
        <h2>提报调研需求</h2>
        <Label name="需求名称">
          <input name="title" required maxLength={160} value={title} onChange={e => setTitle(e.target.value)} />
        </Label>
        <Label name="需求内容">
          <textarea
            name="details"
            rows={4}
            required
            maxLength={4000}
            value={details}
            onChange={e => setDetails(e.target.value)}
            placeholder="需要支持什么判断？请勿填写联系方式。"
          />
        </Label>
        <Label name="目标用户（选填）">
          <input name="audience" maxLength={500} value={audience} onChange={e => setAudience(e.target.value)} />
        </Label>
        {scoped && scope && <small>沿用问答范围 · {scopeLabel(scope)}</small>}
        {decision?.status === 'sufficient' && <label className="wb-row">
          <input type="checkbox" checked={force} onChange={e => setForce(e.target.checked)} />
          仍需开展新调研
        </label>}
        {resolved ? <Alert type="success" title="已给出判断，未创建新项目。可直接使用右侧结论与依据。" /> : <>
        {followups && <Label name="补充提纲（可编辑或清空）">
          <textarea value={followups} onChange={e => setFollowups(e.target.value)} rows={3} maxLength={1500} />
        </Label>}
        <div className="wb-pair">
          <Label name="提报部门">
            <select name="department" required defaultValue={data.local_full_access ? '' : undefined}>
              {data.local_full_access && <option value="" disabled>请选择实际提报部门</option>}
              {options(data.submit_departments)}
            </select>
          </Label>
          <Label name="调研形式">
            <select name="kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              {options(['问卷', '深访'])}
            </select>
          </Label>
        </div>
        <Label name={kind === '问卷' ? '问卷题目文件（必传）' : '访谈提纲（选填）'}>
          <input name="file" type="file" required={kind === '问卷'} accept=".xlsx,.docx,.pdf,.txt,.csv,.md" />
        </Label>
        <div className="wb-pair">
          <Label name="预算">
            <div className="wb-row">
              <input type="number" name="budget" required min="0" step="0.01" />
              <select name="currency">{options(['CNY', 'USD', 'EUR', 'GBP'])}</select>
            </div>
          </Label>
          <Label name={kind === '问卷' ? '目标有效份数' : '目标场次'}>
            <input name="target_count" type="number" min="1" required />
          </Label>
        </div>
        <div className="wb-pair">
          <Label name="期望交付日（选填）">
            <input type="date" name="due_date" />
          </Label>
        </div>
        <div className="wb-row">
          {data.can_view && !scoped && <Button
            onClick={(e) => {
              const f = values(e.currentTarget.closest('form')!);
              void run(async () =>
                setMatched(await send('similar', { question: [f.title, f.details, f.audience].join(' ') })),
              );
            }}
          >
            智能查重
          </Button>}
          <Button type="primary" htmlType="submit">
            提交需求
          </Button>
        </div>
        <small>提交后，系统会通过飞书通知用户体验与运营部。</small>
        </>}
      </form>
      {data.can_view && <aside className="wb-stack">
        <h3>现有资料能回答吗？</h3>
        {decision ? <>
          <DecisionView decision={decision} />
          {!resolved && <div className="wb-row">
            {!audience && decision.audience && <Button onClick={() => setAudience(decision.audience)}>采用建议人群</Button>}
            {!!decision.questions.length && !followups &&
              <Button onClick={() => setFollowups(decision.questions.join('\n'))}>补问写入提纲</Button>}
          </div>}
        </> : problem ? <Alert type="warning" title={problem} /> : details.trim() ?
          <span><Spin size="small" /> 正在核对已有证据…</span> : <small>输入需求内容后自动核对历史反馈、调研和可见画像。</small>}
        {!scoped && !resolved && <>
        <h3>可复用的研究</h3>
        {matched === undefined ? (
          <p>填写业务问题后点击智能查重，按主题、目标人群和历史结论匹配可见项目。</p>
        ) : (
          <>
            <small>{matched.method}</small>
            {matched.library_error && <Alert type="warning" title="历史资料查重暂不可用，本次仅查项目台账" />}
            {matched.rows.map((p) => (
              <div key={p.id}>
                {p.overlaps?.join(' · ')}
                <Report p={p} open={open} />
              </div>
            ))}
            {matched.sources.map((s) => (
              <a key={s.local_url} target="_blank" rel="noopener noreferrer" href={safeHref(s.local_url)}>
                研究资料 · {s.title}
              </a>
            ))}
            {!matched.rows.length && !matched.sources.length && <Empty description="暂未找到相似调研，可以继续提报" />}
          </>
        )}
        </>}
      </aside>}
    </div>
  );
}

function ProjectPanel({
  id,
  busy,
  data,
  run,
  close,
  revision,
  refresh,
  upload,
}: {
  id: string;
  busy: boolean;
  data: Overview;
  run: Run;
  close: () => void;
  revision: number;
  refresh: () => Promise<void>;
  upload: () => void;
}) {
  const [detail, setDetail] = useState<Study>();
  const [pending, setPending] = useState<Pending[]>([]);
  useEffect(() => {
    void run(async () => {
      const item = await read<Study>('project', { id });
      setDetail(item);
      if (item.metrics.pending && data.can_read_private) setPending((await read<{ rows: Pending[] }>('pending', { id })).rows);
      else setPending([]);
    });
  }, [run, id, revision, data.can_read_private]);
  const p = detail?.project;
  const [notice, setNotice] = useState('');
  useEffect(() => {
    setNotice('');
    if (!p || !['pending', 'sending', 'failed'].includes(p.notice_status)) return;
    let stopped = false;
    let timer: number;
    async function check() {
      try {
        const { notice_status } = await read<{ notice_status: string }>('notice', { id });
        if (stopped) return;
        setNotice(notice_status);
        if (notice_status !== 'sent') timer = window.setTimeout(check, notice_status === 'failed' ? 60000 : 8000);
      } catch { /* Reopening the panel reloads project permissions and delivery status. */ }
    }
    timer = window.setTimeout(check, 3000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [id, p?.notice_status]);
  const [finish, setFinish] = useState(false);
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = values(e.currentTarget);
    void run(async () => {
      await send('progress', { id, ...form, revision: p?.management?.revision,
        event: p?.status === 'queued' ? 'start' : finish ? 'finish' : 'manual' });
      setFinish(false);
      await refresh();
    });
  }
  return (
    <Drawer open title="调研详情" size="min(720px,100vw)" onClose={close}>
      {!p || !detail ? (
        <Spin />
      ) : (
        <div className="wb wb-stack">
          <div className="wb-row">
            <Tag color="blue">{stages[p.status]}</Tag>
            {p.department} · {p.kind} · {identity(p.id)} <small>{notices[notice || p.notice_status]}</small>
          </div>
          <h2>{p.title}</h2>
          <p>{p.details}</p>
          <div className="wb-box wb-stack">
            <span>目标人群　{p.audience || '未指定'}</span>
            <span>
              预算　{p.budget} {p.currency}　交付日　{p.due_date || '待排期'}
            </span>
            <Meter p={p} />
            <small>
              回收 {p.received_count} · 导入 {detail.metrics.imported} · 关联用户 {detail.metrics.users} · 匿名{' '}
              {detail.metrics.anonymous}
            </small>
            {p.file_name && (
              <a href={'/api/ai/user-research/workbench/file?id=' + id}>下载题目或提纲 · {p.file_name}</a>
            )}
            {p.source_url && safeHref(p.source_url) && (
              <a href={safeHref(p.source_url)} target="_blank" rel="noopener noreferrer">查看飞书结果表</a>
            )}
          </div>
          {p.conclusion && (
            <div className="wb-box">
              <h3>归档结论</h3>
              <p className="wb-memo">{p.conclusion}</p>
              <small>{p.department} 及授权协作团队可见</small>
            </div>
          )}
          {Object.entries(detail.stats).map(([label, stat]) => (
            <div className="wb-box" key={label}>
              <h3>
                {label} · {stat.answered} 条回答
              </h3>
              {Object.entries(stat.values).map(([v, n]) => (
                <Tag key={v}>
                  {v} · {n}
                </Tag>
              ))}
              <small>仅显示至少 5 条的选项</small>
            </div>
          ))}
          {data.can_manage_studies && p.management && <StudyControls key={p.management.revision} info={p.management}
            survey={p.kind === '问卷'} bound={!!p.source_url} disabled={busy}
            submit={(event, changes) => run(async () => {
              await send('progress', { id, event, revision: p.management?.revision, ...changes });
              setFinish(false);
              await refresh();
            })} />}
          {(data.operator || (data.can_manage_studies && p.status === 'active')) && ['active','queued'].includes(p.status) && (
            <form key={p.updated_at + revision} className="wb-stack" onSubmit={submit}>
              <h3>{p.status === 'queued' ? '接单安排' : '执行进度'}</h3>
              {data.operator && <Label name="飞书多维表格结果表（选填，进行中的问卷每日 02:00 更新）">
                <input
                  name="source_url"
                  type="url"
                  defaultValue={p.source_url || ''}
                  placeholder="粘贴结果表链接，多张结果表请指定 table"
                />
              </Label>}
              {p.status === 'active' && (
                <>
                  <div className="wb-pair">
                    <Label name="累计回收">
                      <input type="number" min={0} required name="received_count" defaultValue={p.received_count} />
                    </Label>
                    <Label name="核定有效">
                      <input type="number" required min={0} name="valid_count" defaultValue={p.valid_count} />
                    </Label>
                  </div>
                  <Label name="进度说明">
                    <input name="note" maxLength={500} />
                  </Label>
                  {finish && (
                    <>
                      {p.source_url && p.kind === '问卷' && <small>完成前将最后同步一次脱敏答卷和回收量。</small>}
                      {data.operator && p.source_url && <label className="wb-row">
                        <input name="sync_results" type="checkbox" value="1" defaultChecked={!detail.metrics.imported} />
                        归档时导入已绑定的飞书结果表并更新画像
                      </label>}
                      {p.source_url && !!detail.metrics.imported &&
                        <small>已有导入记录。跨渠道追加前请核对答卷编号，避免重复。</small>}
                      <Label name="业务结论（有答卷可留空，由系统生成）">
                        <textarea name="conclusion" rows={4} maxLength={8000} placeholder="请注明具体决策。系统将补充依据、人群、建议和局限。" />
                      </Label>
                      <small>归档后可在调研看板的项目详情中查看结论。身份冲突和待复核内容不会自动写入画像。</small>
                    </>
                  )}
                </>
              )}
              <div className="wb-row">
                {(data.operator || finish) && <Button type="primary" htmlType="submit" loading={busy}>
                  {p.status === 'queued' ? '接单并开始' : finish ? '确认完成并归档' : '更新进度'}
                </Button>}
                {p.status === 'active' && (
                  <>
                    {data.operator && <Button onClick={upload}>导入结果</Button>}
                    <Button onClick={() => setFinish(!finish)}>{finish ? '取消结项' : '完成调研'}</Button>
                  </>
                )}
              </div>
            </form>
          )}
          {data.can_read_private && p.status === 'active' && <Recruit key={revision} data={data} id={id} run={run} />}
          {pending.length > 0 && (
            <>
              <h3>待复核 · {detail.metrics.pending} 条记录</h3>
              {pending.map((x) => (
                <Review key={x.id} row={x} data={data} id={id} run={run} refresh={refresh} />
              ))}
            </>
          )}
          {!!detail.history.length && (
            <div className="wb-stack">
              <h3>进度记录</h3>
              {detail.history.map((r, i) => (
                <div key={i}>
                  <small>{timeLabel(r.recorded_at)}</small>　{events[r.event_type]} · 回收 {r.received_count}，有效{' '}
                  {r.valid_count}　{r.note}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}

function Review({
  row,
  data,
  id,
  run,
  refresh,
}: {
  row: Pending;
  data: Overview;
  id: string;
  run: Run;
  refresh: () => Promise<void>;
}) {
  const conflict = row.match_status === 'conflict';
  return (
    <div className="wb-box wb-stack">
      <strong>{conflict ? '身份冲突 · 核对档案后再关联' : '待映射 · ' + identity(row.user_id)}</strong>
      {Object.entries(row.answers).map(([q, v]) => (
        <div key={q}>
          <p>
            {q}　{v}
          </p>
          {data.operator && !conflict && (
            <form
              className="wb-row"
              onSubmit={(e) => {
                e.preventDefault();
                const f = values(e.currentTarget);
                void run(async () => {
                  await send('confirm', { ...f, id, response_id: row.id, question: q });
                  await refresh();
                });
              }}
            >
              <select name="code">
                <option value="">仅保留原答</option>
                {data.tags
                  .filter((t) => !['A', 'C', 'D', 'E', 'F'].includes(t.code))
                  .map((t) => (
                    <option key={t.code} value={t.code}>
                      {t.label}
                    </option>
                  ))}
              </select>
              <input name="value" defaultValue={v} />
              <Button htmlType="submit">确认</Button>
            </form>
          )}
        </div>
      ))}
      {data.operator && conflict && (
        <form
          className="wb-row"
          onSubmit={(e) => {
            e.preventDefault();
            const f = values(e.currentTarget);
            void run(async () => {
              await send('confirm', { id, response_id: row.id, ...f });
              await refresh();
            });
          }}
        >
          <input name="user_id" placeholder="完整档案编号，留空转匿名" />
          <Button htmlType="submit">确认身份处理</Button>
        </form>
      )}
    </div>
  );
}
function ImportFile({
  id,
  close,
  run,
  refresh,
  busy,
}: {
  id: string;
  close: () => void;
  run: Run;
  refresh: () => Promise<void>;
  busy: boolean;
}) {
  const [preview, setPreview] = useState<Preview>();
  const [file, setFile] = useState<File>();
  return (
    <Modal
      open
      title="导入问卷或深访结果"
      onCancel={close}
      confirmLoading={busy}
      okButtonProps={{ disabled: !file }}
      okText={preview?.saved ? '关闭' : preview ? '确认导入' : '只读预检'}
      onOk={() =>
        void run(async () => {
          if (!file || preview?.saved) {
            close();
            return;
          }
          const form = new FormData();
          form.set('id', id);
          form.set('file', file);
          if (preview) form.set('confirm', preview.digest);
          const result = await send<Preview>('import-results', form);
          setPreview(result);
          if (result.saved) await refresh();
        })
      }
    >
      <div className="wb wb-stack">
        <p>首行是问题，建议包含答卷编号。按同平台账号匹配，不明确的答案待复核。无联系方式仅参与统计。</p>
        <input
          type="file"
          accept=".xlsx,.csv"
          onChange={(e) => {
            setFile(e.target.files?.[0]);
            setPreview(undefined);
          }}
        />
        {preview && (
          <>
            <h3>
              {preview.saved ? '处理完成' : '预检结果'} · {preview.total} 行
            </h3>
            <div>
              {Object.entries(preview.counts).map(([k, n]) => (
                <Tag key={k}>
                  {statuses[k]} {n}
                </Tag>
              ))}
            </div>
            {!!preview.issues.length && <p>请核对原文件行号　{preview.issues.join('、')}</p>}
          </>
        )}
      </div>
    </Modal>
  );
}

function ProfileGallery({ images }: { images: NonNullable<User['images']> }) {
  return (['portrait', 'product'] as const).map((kind) => {
    const items = images.filter((image) => image.kind === kind);
    if (!items.length) return null;
    const title = kind === 'portrait' ? '客户照片' : '产品图片';
    return (
      <section className="wb-box wb-stack wb-profile-group" key={kind}>
        <h3>
          {title}
          <Tag color="orange">保密</Tag>
          <small>{items.length} 张</small>
        </h3>
        <div className="wb-row wb-photos">
          <Image.PreviewGroup>
            {items.map((item, i) => (
              <Image
                key={item.id}
                width={100}
                height={100}
                alt={title + ' ' + (i + 1)}
                src={'/api/ai/user-research/workbench/image?id=' + encodeURIComponent(item.id)}
              />
            ))}
          </Image.PreviewGroup>
        </div>
      </section>
    );
  });
}

type AvatarChange = File | 'remove' | 'default' | null;

function ProfileHeader({ person, editing, change, onChange, disabled }: {
  person?: User;
  editing: boolean;
  change: AvatarChange;
  onChange: (change: AvatarChange) => void;
  disabled: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState('');
  const [failed, setFailed] = useState('');
  const [error, setError] = useState('');
  const imported = person?.images?.find(image => image.kind === 'portrait')?.id;
  const current = person?.portrait_id === undefined ? imported : person.portrait_id;
  const shown = change === 'remove' ? null : change === 'default' ? imported : current;
  const src = preview || (shown ? '/api/ai/user-research/workbench/image?id=' + encodeURIComponent(shown) : '');
  useEffect(() => {
    if (!(change instanceof File)) { setPreview(''); return; }
    const url = URL.createObjectURL(change);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [change]);
  const update = (value: AvatarChange) => { setError(''); onChange(value); };
  return (
    <div className={'wb-profile-head' + (editing ? ' wb-avatar-edit' : '')}>
      {src && src !== failed ? <Image key={src} alt="用户头像" width={64} height={64} src={src} className="wb-profile-avatar"
        preview={editing ? false : { mask: false }}
        onError={() => {
          if (src.startsWith('blob:')) { onChange(null); setError('无法读取图片，请重新选择'); }
          else setFailed(src);
        }} /> : <AvatarMark id={person?.id || '00'} />}
      <div className="wb-avatar-info">
        {person ? <>
          <div className="wb-row">
            <h2>{person.fields.B || identity(person.id)}</h2>
            {person.fields.BT && <StageLabel stage={person.fields.BT} />}
          </div>
          <small>档案编号　<span className="wb-avatar-id">{person.id}</span></small>
        </> : <h3>用户头像</h3>}
        {editing && <>
          <input type="file" hidden ref={input} aria-label="选择头像图片" accept="image/jpeg,image/png,image/webp"
            disabled={disabled} onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (!file) return;
              if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) return setError('请选择 JPG、PNG 或 WebP 图片');
              if (file.size > 5 * 1024 * 1024) return setError('头像不能超过 5 MB');
              update(file);
            }} />
          <div className="wb-row wb-avatar-actions">
            <Button icon={<UploadOutlined />} disabled={disabled} onClick={() => input.current?.click()}>
              {src ? '更换头像' : '上传头像'}
            </Button>
            {change ? <Button type="link" disabled={disabled} onClick={() => update(null)}>撤销更改</Button> : <>
              {current && <Button type="text" danger disabled={disabled} onClick={() => update('remove')}>移除头像</Button>}
              {imported && imported !== current &&
                <Button type="link" disabled={disabled} onClick={() => update('default')}>使用客户照片</Button>}
            </>}
          </div>
          {error ? <small role="alert">{error}</small> :
            <small>{change === 'remove' ? '保存后移除头像，原客户照片保留。' :
              change ? '点击「保存资料」后生效。' : '选填 · JPG、PNG、WebP · 最大 5 MB'}</small>}
        </>}
      </div>
    </div>
  );
}

function UserPanel({
  uid,
  data,
  run,
  open,
  refresh,
  openStudy,
}: {
  uid: string;
  data: Overview;
  run: Run;
  open: (id: string) => void;
  refresh: () => Promise<void>;
  openStudy: (id: string) => void;
}) {
  const [person, setPerson] = useState<User>();
  const [assigning, setAssigning] = useState(false);
  const { message } = App.useApp();
  const [editing, edit] = useState(uid === 'new');
  const [avatar, setAvatar] = useState<AvatarChange>(null);
  const [saving, setSaving] = useState(false);
  const canEditAvatar = !!data.can_edit_avatar && data.operator && data.can_view_portraits;
  const [patch, setPatch] = useState<Dict>({});
  const [notes, setNotes] = useState('');
  const [fields, setFields] = useState<string[]>(uid === 'new' ? ['B', 'C', 'D', 'E', 'F', 'H', 'BQ', 'V'] : []);
  const [other, setOther] = useState<User>();
  const [mergeId, setMergeId] = useState('');
  const [matches, setMatches] = useState<string[]>([]);
  const duplicateNotice = useRef<HTMLDivElement>(null);
  const load = useCallback(async () => {
    if (uid === 'new') return;
    const u = await read<User>('person', { id: uid });
    setPerson(u);
    setFields(Object.keys(u.fields));
    setPatch({});
  }, [uid]);
  useEffect(() => {
    void run(load);
  }, [run, load]);
  const groups = [...new Set(data.tags.map((t) => t.section_name))];
  const available = data.tags.filter((t) => t.code !== 'A' && !fields.includes(t.code));
  const save = () =>
    void run(async () => {
      if (saving) return;
      setSaving(true);
      try {
        const profile = { id: person?.id, revision: person?.revision, fields: patch };
        let body: unknown = profile;
        if (avatar instanceof File) {
          const form = new FormData();
          if (person) {
            form.set('id', person.id);
            form.set('revision', String(person.revision));
          }
          form.set('fields', JSON.stringify(patch));
          form.set('avatar_action', 'upload');
          form.set('avatar', avatar);
          body = form;
        } else if (avatar) {
          body = { ...profile, avatar_action: avatar };
        }
        const saved = await send<{ id: string }>('save', body);
        setAvatar(null);
        if (uid === 'new') open(saved.id);
        else await load();
        edit(false);
        setMatches([]);
        await refresh();
      } catch (e) {
        const duplicates = (e as { matches?: string[] }).matches || [];
        setMatches(duplicates);
        if (!duplicates.length) throw e;
        // Keep the duplicate warning and its links inside the registration drawer.
        requestAnimationFrame(() => duplicateNotice.current?.scrollIntoView({ block: 'nearest' }));
      } finally {
        setSaving(false);
      }
    });
  return (
    <Drawer
      open
      size="min(720px,100vw)"
      rootClassName="wb-profile"
      title={uid === 'new' ? '登记用户' : '个人档案'}
      onClose={() => open('')}
      extra={
        data.operator && (
          <Button
            type="primary"
            loading={saving}
            disabled={editing ? !Object.keys(patch).length && !(person && avatar && canEditAvatar) : !person}
            onClick={() => (editing ? save() : edit(true))}
          >
            {editing ? '保存资料' : '补充 / 修改'}
          </Button>
        )
      }
    >
      <div className="wb wb-stack">
        {(person || (uid === 'new' && canEditAvatar)) &&
          <ProfileHeader person={person} editing={editing && canEditAvatar} disabled={saving}
            change={avatar} onChange={setAvatar} />}
        {person && (
          <>
            {!editing && data.can_add_tags && (
              <div className="wb-row">
                <Button aria-label="添加标签" icon={<PlusOutlined />} onClick={() => setAssigning(true)}>添加标签</Button>
                {data.tags.filter(t => !t.is_builtin && person.fields[t.code]).map(t =>
                  <Tag color="blue" key={t.code}>{t.label} · {person.fields[t.code]}</Tag>
                )}
              </div>
            )}
            {assigning && data.can_add_tags && <AssignTag tags={data.tags} fields={person.fields}
              close={() => setAssigning(false)} refresh={refresh}
              save={async (code, value) => {
                await send('save', { id: person.id, revision: person.revision, fields: { [code]: value } });
                await Promise.all([load(), refresh()]);
                void message.success('用户标签已保存');
              }} />}
            {data.can_view_portraits && !!person.images?.length && <ProfileGallery images={person.images} />}
            {person.accounts?.length ? (
              <div className="wb-box wb-stack">
                <h3>
                  身份账号
                </h3>
                {person.accounts.map((a, i) => (
                  <div key={i}>
                    {a.platform}　{a.value}　{data.tags.some(t => t.is_private &&
                      ({ A: 'legacy', C: 'instagram', D: 'tiktok', E: 'whatsapp', F: 'email' } as Record<string, string>)[t.code] === a.platform)
                      && <Tag color="orange">保密</Tag>}
                  </div>
                ))}
                <small>新增账号会与已有账号一并保留</small>
              </div>
            ) : null}
          </>
        )}
        {!!matches.length && (
          <div ref={duplicateNotice}>
            <Alert
              type="warning"
              title="账号已登记，请打开已有档案"
              description={matches.map((id) => (
                <Button type="link" key={id} onClick={() => open(id)}>
                  {identity(id)}
                </Button>
              ))}
            />
          </div>
        )}
        {editing && (
          <>
            <Label name="批量填入已知资料">
              <textarea
                rows={3}
                placeholder="每行一项，如 国家/地区：美国 或 IG：账号"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </Label>
            <div className="wb-row">
              <Button
                disabled={!notes.trim()}
                onClick={() =>
                  void run(async () => {
                    const r = await send<{ fields: Dict; unmapped: string[] }>('parse', { notes });
                    setPatch({ ...patch, ...r.fields });
                    setFields([...new Set([...fields, ...Object.keys(r.fields)])]);
                    setNotes(r.unmapped.join('\n'));
                  })
                }
              >
                识别并预填
              </Button>
              <small>未匹配的行留在上方，请核对后保存</small>
            </div>
            <select
              value=""
              aria-label="添加资料或标签"
              onChange={(e) => {
                if (e.target.value) setFields([...fields, e.target.value]);
              }}
            >
              <option value="">＋ 添加资料或标签</option>
              {available.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.section_name} · {t.label}
                </option>
              ))}
            </select>
          </>
        )}
        {groups.map((g, i) => {
          const items = data.tags.filter((t) => t.section_name === g && fields.includes(t.code));
          return items.length ? (
            <div className="wb-box wb-stack wb-profile-group" key={g}>
              <h3>
                {g}
                <small>{items.length} 项</small>
              </h3>
              {items.map((t) => {
                const value = patch[t.code] ?? person?.fields[t.code] ?? '';
                const change = (v: string) => setPatch({ ...patch, [t.code]: v });
                return (
                  <div className="wb-field" key={t.code}>
                    <span title={t.description}>
                      {t.label}
                      {t.is_private && <Tag color="orange">保密</Tag>}
                    </span>
                    {editing ? (
                      t.options.length ? (
                        <select value={value} onChange={(e) => change(e.target.value)}>
                          <option value="">移除标签</option>
                          {options(t.options)}
                        </select>
                      ) : (
                        <input value={value} maxLength={2000} onChange={(e) => change(e.target.value)} />
                      )
                    ) : (
                      <div>
                        {(['U', 'V', 'Y', 'BQ'].includes(t.code) ? value.split(/[；;]/).filter(Boolean) : [value]).map(
                          (v, j) => (
                            <Tag key={j} color={['geekblue', 'cyan', 'purple', 'green'][i % 4]}>
                              {v}
                            </Tag>
                          ),
                        )}
                        {(person?.history?.[t.code]?.length || 0) > 1 && (
                          <details>
                            <summary>历史值</summary>
                            {person?.history?.[t.code].slice(0, -1).map((x, j) => (
                              <p key={j}>
                                {x.v} · {timeLabel(x.at)}
                              </p>
                            ))}
                          </details>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : null;
        })}
        {person && !editing && (
          <>
            {!!person.studies.length && (
              <div className="wb-box">
                <h3>参与记录</h3>
                {person.studies.map((p) => (
                  <Button key={p.id} type="link" onClick={() => openStudy(p.id)}>
                    {p.title}
                  </Button>
                ))}
              </div>
            )}
            {data.operator && data.can_read_private && (
              <details className="wb-box">
                <summary>合并重复档案</summary>
                <p>当前档案作为主档案，重复字段优先保留当前值，历史值、账号和调研记录一并保留。</p>
                <div className="wb-row">
                  <input
                    placeholder="输入另一份完整档案编号"
                    value={mergeId}
                    onChange={(e) => {
                      setMergeId(e.target.value);
                      setOther(undefined);
                    }}
                  />
                  <Button
                    disabled={!mergeId || mergeId === uid}
                    onClick={() => void run(async () => setOther(await read<User>('person', { id: mergeId.trim() })))}
                  >
                    核对资料
                  </Button>
                </div>
                {other && (
                  <div className="wb-stack">
                    <p>{other.accounts?.map((a) => a.platform + ' ' + a.value).join(' / ')}</p>
                    {Object.entries(other.fields).map(([k, v]) => (
                      <span key={k}>
                        {data.tags.find((t) => t.code === k)?.label}　{v}
                      </span>
                    ))}
                    <Button
                      danger
                      onClick={() =>
                        void run(async () => {
                          await send('merge', {
                            id: uid,
                            revision: person.revision,
                            source: other.id,
                            other_revision: other.revision,
                          });
                          setOther(undefined);
                          setMergeId('');
                          await load();
                          await refresh();
                        })
                      }
                    >
                      确认合并至当前档案
                    </Button>
                  </div>
                )}
              </details>
            )}
          </>
        )}
      </div>
    </Drawer>
  );
}
function Recruit({ data, id, run }: { data: Overview; id: string; run: Run }) {
  const [pool, setPool] = useState<{
    total: number;
    recommended: number;
    questions: number;
    warning: string;
    excluded: Record<string, number>;
    rows: { id: string; matched: Dict; preferred: string[]; related_history: boolean; ask: string[]; skip: string[] }[];
  }>();
  const [code, setCode] = useState('V');
  const [value, setValue] = useState('');
  const [profile, setProfile] = useState<User>();
  const { modal } = App.useApp();
  const request = useRef(0);
  const [failed, setFailed] = useState('');
  useEffect(() => {
    const ticket = ++request.current;
    void read<NonNullable<typeof pool>>('candidates', { id })
      .then(items => { if (ticket === request.current) setPool(items); })
      .catch(e => { if (ticket === request.current) setFailed(errorText(e)); });
    return () => { ++request.current; };
  }, [id]);
  async function find() {
    const ticket = ++request.current;
    setProfile(undefined);
    setFailed('');
    const items = await read<NonNullable<typeof pool>>('candidates', { id, code, value });
    if (ticket === request.current) setPool(items);
  }
  return (
    <details className="wb-box">
      <summary>筛选调研对象{pool && ' · 推荐 ' + pool.recommended + ' 人'}</summary>
      <div className="wb-stack">
        {failed && <Alert type="warning" title={failed} />}
        <small>
          仅列有联系方式的档案。排除拒访、已参与相同主题、本项目已邀请或近 30 天受邀及参与者。联系前请核实意愿。
        </small>
        <div className="wb-row">
          <select
            value={code}
            onChange={(e) => {
              ++request.current;
              setCode(e.target.value);
              setPool(undefined);
            }}
          >
            {data.tags
              .filter((t) => !t.is_private)
              .map((t) => (
                <option key={t.code} value={t.code}>
                  {t.label}
                </option>
              ))}
          </select>
          <input
            value={value}
            onChange={(e) => {
              ++request.current;
              setValue(e.target.value);
              setPool(undefined);
            }}
            placeholder="筛选值（可选）"
          />
          <Button onClick={() => void run(find)}>筛选候选人</Button>
        </div>
        {pool && (
          <>
            <small>
              比对 {pool.questions} 道题，候选 {pool.total} 人，按匹配程度展示前 50 人。
              {Object.entries(pool.excluded)
                .map(([k, n]) => k + ' ' + n + ' 人')
                .join(' · ')}
            </small>
            {pool.warning && <Alert type="warning" title={pool.warning} />}
            {pool.rows.map((r) => (
              <div key={r.id}>
                <div className="wb-row">
                  <Button
                    type="link"
                    onClick={() => void run(async () => setProfile(await read<User>('person', { id: r.id })))}
                  >
                    {identity(r.id)}
                  </Button>
                  <span>{Object.entries(r.matched).slice(0, 3).map(([k,v]) => k + ' · ' + v).join('，') || '待人工核对'}</span>
                  {!!r.preferred.length && <Tag color="green">符合目标特征</Tag>}
                  {r.related_history && <Tag>有相关历史反馈</Tag>}
                  {data.operator && (
                    <Button
                      size="small"
                      onClick={() =>
                        modal.confirm({
                          title: '已在其他渠道联系这位用户？',
                          content: '此处仅记录邀请时间，不会发送消息。',
                          onOk: () =>
                            run(async () => {
                              await send('invited', { id, user_id: r.id, code, value });
                              await find();
                            }),
                        })
                      }
                    >
                      登记已邀请
                    </Button>
                  )}
                </div>
                {profile?.id === r.id && <p>{profile.accounts?.map((a) => a.platform + ' ' + a.value).join(' / ')}</p>}
                <details className="wb-prompts">
                  <summary>建议询问 {r.ask.length} 题 · 跳过 {r.skip.length} 题</summary>
                  <ol>{r.ask.map(q => <li key={q}>{q}</li>)}</ol>
                  {!!r.skip.length && <small>画像或以往回答已覆盖　{r.skip.join(' / ')}</small>}
                </details>
              </div>
            ))}
          </>
        )}
      </div>
    </details>
  );
}
