import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Alert, App, Button, Drawer, Empty, Image, Input, Modal, Progress, Grid, Spin, Table, Tag } from 'antd';
import {
  AppstoreOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CloseOutlined,
  FormOutlined,
  MenuFoldOutlined,
  MenuOutlined,
  MenuUnfoldOutlined,
  PlusOutlined,
  ProfileOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  TagsOutlined,
  TeamOutlined,
} from '@ant-design/icons';
import { AvatarMark, clearDirectoryPages, numberLabel, StageLabel, stageTone, useDirectory, UserDirectory } from './UserDirectory';
import { UserImport } from './UserImport';
import { AssignTag, CreateTag } from './DirectorySettings';
import { api, errorText, timeLabel, safeHref } from './api';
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
  updated_at: string;
  conclusion: string;
  alerts: string[];
  source_url?: string;
  file_name?: string;
  notice_status: string;
  overlaps?: string[];
};
type Field = {
  code: string;
  label: string;
  section_name: string;
  is_private: boolean;
  is_builtin: boolean;
  options: string[];
  aliases: string[];
  description: string;
};
type Overview = {
  directory_scope?: string;
  operator: boolean;
  workbench_admin: boolean;
  can_read_private: boolean;
  can_view_portraits: boolean;
  can_import_users: boolean;
  can_add_tags: boolean;
  departments: string[];
  full: boolean;
  notifications: boolean;
  projects: Project[];
  tags: Field[];
};
type User = {
  id: string;
  fields: Dict;
  revision?: number;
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
type Entry = { page: string; question?: string; id?: string };
type Run = (fn: () => Promise<void>) => Promise<void>;
const stages: Dict = { queued: '排队中', active: '进行中', done: '已完成' };
const events: Dict = {
  start: '接单',
  manual: '手动更新',
  sync: '飞书同步',
  sync_error: '同步异常',
  import: '结果导入',
  finish: '已归档',
};
const statuses: Dict = { created: '新建', matched: '补充', conflict: '待核对', anonymous: '匿名', skipped: '跳过重复' };
const notices: Dict = { pending: '等待通知', sending: '通知中', sent: '已通知', failed: '通知待重试' };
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
function Report({ p, open }: { p: Project; open: (id: string) => void }) {
  return (
    <button className="wb-report" onClick={() => open(p.id)}>
      <small>
        {p.department} · {p.kind}
      </small>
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

export default function Workbench({ entry, onClose }: { entry: Entry; onClose: () => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<Overview>();
  const [page, setPage] = useState(entry.page);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [overviewError, setOverviewError] = useState('');
  const [pid, setPid] = useState(entry.id || '');
  const [revision, bump] = useState(0);
  const [upload, setUpload] = useState<string>();
  const [filters, setFilters] = useState<Dict>({});
  const mobile = Grid.useBreakpoint().md === false;
  const [folded, setFolded] = useState(false);
  const [menu, setMenu] = useState(false);
  const [uid, setUid] = useState('');
  const content = useRef<HTMLDivElement>(null);
  const peopleActive = page === '用户管理';
  const directory = useDirectory(peopleActive && !!data, revision, data?.directory_scope, data?.tags);
  useEffect(() => {
    content.current?.scrollTo(0, 0);
  }, [page]);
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
            data.workbench_admin !== latest.workbench_admin ||
            data.can_read_private !== latest.can_read_private ||
            data.can_view_portraits !== latest.can_view_portraits ||
            data.can_import_users !== latest.can_import_users ||
            data.can_add_tags !== latest.can_add_tags ||
            data.full !== latest.full ||
            String(data.departments) !== String(latest.departments))
        ) {
          clearDirectoryPages();
          setData(undefined);
          location.reload();
        } else {
          setData(latest);
          setOverviewError('');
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
  }, [data, onClose]);
  const projects = data?.projects || [];
  const filtered = projects.filter((p) =>
    Object.entries(filters).every(
      ([k, v]) =>
        !v ||
        (k === 'q'
          ? [p.title, p.details, p.conclusion, p.audience, p.id].join(' ').toLowerCase().includes(v.toLowerCase())
          : k === 'from' || k === 'to'
            ? k === 'from'
              ? p.created_at.slice(0, 10) >= v
              : p.created_at.slice(0, 10) <= v
            : k === 'alert'
              ? p.alerts.length > 0
              : p[k as 'kind' | 'status' | 'department'] === v),
    ),
  );
  const update = (k: string, v: string) => setFilters((x) => ({ ...x, [k]: v }));
  const [draft, setDraft] = useState(entry.question || '');
  const modules = [
    { title: '调研看板', icon: <AppstoreOutlined /> },
    { title: '调研台账', icon: <ProfileOutlined /> },
    { title: '提报需求', icon: <FormOutlined /> },
    { title: '用户管理', icon: <TeamOutlined /> },
    ...(data?.can_read_private ? [{ title: '标签库', icon: <TagsOutlined /> }] : []),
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
        { name: '全部调研', key: '', count: projects.length, tone: 'slate' },
        ...Object.entries(stages).map(([key, name], i) => ({
          name,
          key,
          count: projects.filter((p) => p.status === key).length,
          tone: ['amber', 'blue', 'green'][i],
        })),
        { name: '异常预警', key: 'alert', count: projects.filter((p) => p.alerts.length).length, tone: 'red' },
      ];
  const currentStatus = peopleActive ? phase || '' : filters.alert ? 'alert' : filters.status || '';
  const scopeLabel = data && (
    <span className="wb-scope">
      <SafetyCertificateOutlined />
      {data.workbench_admin
        ? '用研管理员 · 全部权限'
        : data.operator
          ? '用户部经办人'
          : data.can_read_private
            ? '本地管理员 · 全部可见'
            : data.can_view_portraits
              ? '本地测试 · 可预览客户照片'
              : data.full
                ? '全部调研 · 保密信息隐藏'
                : '按部门授权'}
    </span>
  );
  const sidebar = (
    <aside className={'wb-side' + (folded && !mobile ? ' is-folded' : '')}>
      <div className="wb-logo">
        <img src="/static/branding/replenishment-mark.png" alt="" width={34} height={34} />
        <strong>用户洞察工作台</strong>
        {mobile && <Button type="text" aria-label="关闭导航" icon={<CloseOutlined />} onClick={() => setMenu(false)} />}
      </div>
      <div className="wb-side-scroll">
        <nav className="wb-nav" aria-label="工作台导航">
          {modules.map(({ title, icon }) => (
            <button
              key={title}
              title={title}
              aria-label={title}
              aria-current={page === title ? 'page' : undefined}
              onClick={() => {
                setPage(title);
                setMenu(false);
              }}
            >
              {icon}
              <span>{title}</span>
            </button>
          ))}
        </nav>
        {data && (
          <section className="wb-status">
            <h3>{peopleActive ? '用户阶段' : '调研状态'}</h3>
            {statusRows.map(({ name, key, count, tone }) => (
              <button
                key={key}
                className={'tone-' + tone}
                title={name}
                aria-pressed={(peopleActive || page === '调研台账' || page === '调研看板') && currentStatus === key}
                onClick={() => {
                  if (peopleActive) directory.filter('BT', key || undefined);
                  else {
                    setFilters(key === 'alert' ? { alert: '1' } : { status: key });
                    setPage('调研台账');
                  }
                  content.current?.scrollTo(0, 0);
                  setMenu(false);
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
      <button className="wb-return" title="返回智能问答" aria-label="返回智能问答" onClick={onClose}>
        <ArrowLeftOutlined />
        <span>返回智能问答</span>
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
      aria-label="用户洞察工作台"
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
            <span className="wb-crumb">洞察工作台</span>
            <span className="wb-current">{page}</span>
            <div className="wb-actions">
              {!mobile && scopeLabel}
              <Button
                aria-label="刷新"
                icon={<ReloadOutlined />}
                type="text"
                disabled={busy}
                onClick={() => void run(refresh)}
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
          <div className="wb-scroll" ref={content}>
            <div className="wb wb-content">
              {(overviewError || err) && <Alert type="error" title={overviewError || err} showIcon />}
              <Spin spinning={busy}>
                {data && (page === '调研看板' || page === '调研台账') && (
                  <>
                    <div className="wb-row wb-title">
                      <div>
                        <h2>{page}</h2>
                        <small>
                          共 {filtered.length} 个项目 · {filtered.filter((p) => p.alerts.length).length} 个需要关注
                        </small>
                      </div>
                      <Button
                        type="primary"
                        icon={<PlusOutlined />}
                        onClick={() => {
                          setDraft('');
                          setPage('提报需求');
                        }}
                      >
                        提报调研
                      </Button>
                    </div>
                    <div className="wb-filters">
                      <Input.Search
                        allowClear
                        placeholder="搜索主题、需求或结论"
                        value={filters.q}
                        onChange={(e) => update('q', e.target.value)}
                      />
                      {(
                        [
                          ['kind', '全部形式', ['问卷', '深访']],
                          ['department', '全部部门', [...new Set(projects.map((p) => p.department))]],
                        ] as [string, string, string[]][]
                      ).map(([k, label, opts]) => (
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
                        {Object.entries(stages).map(([k, v]) => (
                          <option value={k} key={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                      {['from', 'to'].map((k, i) => (
                        <input
                          key={k}
                          aria-label={i ? '提报截至' : '提报起始'}
                          type="date"
                          value={filters[k] || ''}
                          onChange={(e) => update(k, e.target.value)}
                        />
                      ))}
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
                    {page === '调研看板' ? (
                      <div className="wb-board">
                        {Object.entries(stages).map(([key, label], i) => {
                          const items = filtered.filter((p) => p.status === key);
                          return (
                            <section key={key} className={'wb-lane lane-' + i}>
                              <h3>
                                {label}
                                <Tag>{items.length}</Tag>
                              </h3>
                              {items.length ? (
                                items.map((p) => <Report key={p.id} p={p} open={setPid} />)
                              ) : (
                                <div className="wb-blank">暂无{label}项目</div>
                              )}
                            </section>
                          );
                        })}
                      </div>
                    ) : (
                      <Table<Project>
                        size="small"
                        rowKey="id"
                        dataSource={filtered}
                        scroll={{ x: 815 }}
                        columns={[
                          {
                            title: '需求名称',
                            render: (_, p) => (
                              <Button type="link" onClick={() => setPid(p.id)}>
                                {p.title}
                              </Button>
                            ),
                          },
                          { title: '提报部门', dataIndex: 'department' },
                          { title: '形式', dataIndex: 'kind' },
                          { title: '状态', render: (_, p) => stages[p.status] },
                          { title: '进度', render: (_, p) => <Meter p={p} /> },
                          { title: '提报日期', render: (_, p) => p.created_at.slice(0, 10) },
                          { title: '交付日', dataIndex: 'due_date' },
                        ]}
                      />
                    )}
                  </>
                )}
                {data && page === '提报需求' && (
                  <RequestForm
                    data={data}
                    initial={draft}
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
                    canImport={data.can_import_users}
                    canAddTags={data.can_add_tags}
                    refresh={refresh}
                    tags={data.tags}
                    open={setUid}
                    upload={() => setUpload('users')}
                  />
                )}
                {data?.can_read_private && page === '标签库' && <Tags data={data} run={run} refresh={refresh} />}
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
      {data && pid && (
        <ProjectPanel
          key={pid}
          id={pid}
          run={run}
          data={data}
          close={() => setPid('')}
          refresh={refresh}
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
  run,
  open,
  submitted,
}: {
  data: Overview;
  initial: string;
  run: Run;
  open: (id: string) => void;
  submitted: (id: string) => Promise<void>;
}) {
  const [kind, setKind] = useState('问卷');
  const [matched, setMatched] = useState<{
    rows: Project[];
    method: string;
    sources: { title: string; local_url: string }[];
    library_error?: boolean;
  }>();
  const [requestId] = useState(() => Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'));
  return (
    <div className="wb-grid">
      <form
        className="wb-box wb-stack"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          form.set('request_id', requestId);
          void run(async () => {
            const result = await send<{ id: string }>('submit', form);
            await submitted(result.id);
          });
        }}
      >
        <h2>提报调研需求</h2>
        <Label name="需求名称">
          <input name="title" required maxLength={160} defaultValue={initial.slice(0, 80)} />
        </Label>
        <Label name="需求内容">
          <textarea
            name="details"
            rows={4}
            required
            maxLength={4000}
            defaultValue={initial}
            placeholder="需要支持什么判断？请勿填写联系方式。"
          />
        </Label>
        <div className="wb-pair">
          <Label name="提报部门">
            <select name="department" required>
              {data.departments.length ? options(data.departments) : <option value="">请绑定飞书部门</option>}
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
          <Label name="目标用户（选填）">
            <input name="audience" maxLength={500} />
          </Label>
          <Label name="期望交付日（选填）">
            <input type="date" name="due_date" />
          </Label>
        </div>
        <div className="wb-row">
          <Button
            onClick={(e) => {
              const f = values(e.currentTarget.closest('form')!);
              void run(async () =>
                setMatched(await send('similar', { question: [f.title, f.details, f.audience].join(' ') })),
              );
            }}
          >
            智能查重
          </Button>
          <Button type="primary" htmlType="submit">
            提交需求
          </Button>
        </div>
        <small>{data.notifications ? '提交成功后通知用户部' : '提交后进入用户部待办，飞书接收群尚未配置。'}</small>
      </form>
      <aside className="wb-stack">
        <h3>可复用的研究</h3>
        {matched === undefined ? (
          <p>填写业务问题后点击智能查重，按主题、目标人群和历史结论匹配可见项目。</p>
        ) : (
          <>
            <small>{matched.method}</small>
            {matched.library_error && <Alert type="warning" title="历史资料查重暂不可用，本次仅查项目台账" />}
            {matched.rows.map((p) => (
              <div key={p.id}>
                <Tag>{stages[p.status]}</Tag>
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
      </aside>
    </div>
  );
}

function ProjectPanel({
  id,
  data,
  run,
  close,
  revision,
  refresh,
  upload,
}: {
  id: string;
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
  const [finish, setFinish] = useState(false);
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = values(e.currentTarget);
    void run(async () => {
      await send('progress', { id, ...form, event: p?.status === 'queued' ? 'start' : finish ? 'finish' : 'manual' });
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
            {p.department} · {p.kind} · {identity(p.id)} <small>{notices[p.notice_status]}</small>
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
              <p>{p.conclusion}</p>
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
          {data.operator && p.status !== 'done' && (
            <form key={p.updated_at + revision} className="wb-stack" onSubmit={submit}>
              <h3>{p.status === 'queued' ? '接单安排' : '执行进度'}</h3>
              <Label name="飞书多维表格结果表（选填，每 30 分钟核对回收量）">
                <input
                  name="source_url"
                  type="url"
                  defaultValue={p.source_url || ''}
                  placeholder="飞书结果表链接，需包含 table 参数"
                />
              </Label>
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
                    <Label name="归档结论（必填，请注明证据、适用人群和局限）">
                      <textarea name="conclusion" rows={4} required maxLength={8000} />
                    </Label>
                  )}
                </>
              )}
              <div className="wb-row">
                <Button type="primary" htmlType="submit">
                  {p.status === 'queued' ? '接单并开始' : finish ? '确认完成并归档' : '更新进度'}
                </Button>
                {p.status === 'active' && (
                  <>
                    <Button onClick={upload}>导入结果</Button>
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
      try {
        const saved = await send<{ id: string }>('save', { id: person?.id, revision: person?.revision, fields: patch });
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
            disabled={editing ? !Object.keys(patch).length : !person}
            onClick={() => (editing ? save() : edit(true))}
          >
            {editing ? '保存资料' : '补充 / 修改'}
          </Button>
        )
      }
    >
      <div className="wb wb-stack">
        {person && (
          <>
            <div className="wb-profile-head">
              <AvatarMark id={person.id} />
              <div>
                <div className="wb-row">
                  <h2>{person.fields.B || identity(person.id)}</h2>
                  {person.fields.BT && <StageLabel stage={person.fields.BT} />}
                </div>
                <small>档案编号　{person.id}</small>
              </div>
            </div>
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
                  身份账号 <Tag color="orange">保密</Tag>
                </h3>
                {person.accounts.map((a, i) => (
                  <div key={i}>
                    {a.platform}　{a.value}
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
            {data.operator && (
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
function Tags({ data, run, refresh }: { data: Overview; run: Run; refresh: () => Promise<void> }) {
  const [selected, choose] = useState('');
  const [creating, setCreating] = useState(false);
  const t = data.tags.find((x) => x.code === selected);
  if (!data.operator) {
    const field = t || data.tags[0];
    if (!field) return <Empty description="暂无标签" />;
    return (
      <section className="wb-box wb-stack">
        <div className="wb-row wb-title">
          <h2>标签库 · {data.tags.length} 个字段</h2>
          {data.can_add_tags && <Button aria-label="新增标签" onClick={() => setCreating(true)} icon={<PlusOutlined />}>新增标签</Button>}
        </div>
        {creating && data.can_add_tags && <CreateTag close={() => setCreating(false)}
          created={async code => { await refresh(); choose(code); }} />}
        <select aria-label="查看字段" value={field.code} onChange={(e) => choose(e.target.value)}>
          {data.tags.map((item) => (
            <option key={item.code} value={item.code}>{item.section_name} · {item.label}</option>
          ))}
        </select>
        <h3>{field.label} {field.is_private && <Tag color="orange">保密</Tag>}</h3>
        <p>{field.description}</p>
        {!!field.options.length && <p>标签选项　{field.options.join('、')}</p>}
        {!!field.aliases.length && <p>同义问法　{field.aliases.join('、')}</p>}
      </section>
    );
  }
  return (
    <div className="wb-grid">
      <form
        className="wb-stack wb-box"
        key={selected}
        onSubmit={(e) => {
          e.preventDefault();
          const f = values(e.currentTarget);
          void run(async () => {
            const r = await send<{ code: string }>('tag', {
              code: selected,
              label: f.label,
              options: f.options.split('\n').filter(Boolean),
              aliases: f.aliases.split('\n').filter(Boolean),
            });
            await refresh();
            choose(r.code);
          });
        }}
      >
        <h2>{t ? '维护字段' : '新增自定义标签'}</h2>
        <select value={selected} aria-label="维护字段" onChange={(e) => choose(e.target.value)}>
          <option value="">＋ 新增标签</option>
          {data.tags
            .filter((x) => !x.is_private)
            .map((x) => (
              <option key={x.code} value={x.code}>
                {x.label}
              </option>
            ))}
        </select>
        <Label name="字段名称">
          <input name="label" readOnly={!!t?.is_builtin} required defaultValue={t?.label} />
        </Label>
        <Label name="标签选项，每行一项">
          <textarea name="options" rows={5} defaultValue={t?.options.join('\n')} />
        </Label>
        <Label name="确认过的同义问法，每行一项">
          <textarea name="aliases" rows={4} defaultValue={t?.aliases.join('\n')} />
        </Label>
        <Button type="primary" htmlType="submit">
          保存字段
        </Button>
      </form>
      <aside>
        <h3>字段使用规则</h3>
        <p>{t?.description || '保存后可在档案里添加、修改和移除该标签。'}</p>
        <p>新问卷按确认过的题目和选项匹配，遇到冲突或未知回答时进入待复核。修改选项不会覆盖历史值。</p>
      </aside>
    </div>
  );
}

function Recruit({ data, id, run }: { data: Overview; id: string; run: Run }) {
  const [pool, setPool] = useState<{
    total: number;
    excluded: Record<string, number>;
    rows: { id: string; matched: Dict }[];
  }>();
  const [code, setCode] = useState('V');
  const [value, setValue] = useState('');
  const [profile, setProfile] = useState<User>();
  const { modal } = App.useApp();
  async function find() {
    setProfile(undefined);
    setPool(await read('candidates', { id, code, value }));
  }
  return (
    <details className="wb-box">
      <summary>筛选调研对象</summary>
      <div className="wb-stack">
        <small>
          仅列有联系方式的档案。排除拒访、已参与相同主题、本项目已邀请或近 30 天受邀及参与者。联系前请核实意愿。
        </small>
        <div className="wb-row">
          <select
            value={code}
            onChange={(e) => {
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
              候选 {pool.total} 人，按匹配程度展示前 50 人。
              {Object.entries(pool.excluded)
                .map(([k, n]) => k + ' ' + n + ' 人')
                .join(' · ')}
            </small>
            {pool.rows.map((r) => (
              <div key={r.id}>
                <div className="wb-row">
                  <Button
                    type="link"
                    onClick={() => void run(async () => setProfile(await read<User>('person', { id: r.id })))}
                  >
                    {identity(r.id)}
                  </Button>
                  <span>{Object.values(r.matched).slice(0, 3).join(' · ') || '待人工核对'}</span>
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
              </div>
            ))}
          </>
        )}
      </div>
    </details>
  );
}
