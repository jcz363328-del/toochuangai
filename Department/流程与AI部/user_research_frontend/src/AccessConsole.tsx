import { useEffect, useState } from 'react';
import { Alert, App, Button, Input, Select, Space, Table, Tabs, Tag } from 'antd';
import { BookOutlined, ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { api, config, errorText, ownerLabel, ownerOptions, timeLabel, type Library, type AccessProfile, type ResearchDepartment, type Scope } from './api';
import { ImportModal, KnowledgePanel } from './KnowledgePanel';
import { DepartmentTable, PrivacyPanel, formatRule } from './PermissionControls';

interface Source {
  id: string; title: string; kind: string; status: string; departments: string[];
  department: string; basis: string; inherited_from: string[]; shared: boolean;
}
interface Audit { sequence: number; actor: string; action: string; target: string; before_value?: Record<string, any>; after_value?: Record<string, any>; created_at: string }
interface Overview { sources: Source[]; audit: Audit[] }
interface Person { user_id: string; name: string }
interface Preview { access: AccessProfile; sources: Source[] }
const study = (row: Source) => ['调研', '深访'].includes(row.kind);
const pending = (row: Source) => row.departments.includes('');
export default function PermissionManagement({ library, loading, locked, reload, onRemoved }: {
  library: Library; loading: boolean; locked: boolean; reload: () => Promise<unknown>; onRemoved: (id: string) => void;
}) {
  const { message } = App.useApp();
  const [importing, setImporting] = useState(false);
  const [filters, setFilters] = useState<Scope>({ kind: '', source_ids: [] });
  if (!config.canAdminAccess || library.can_admin_access === false) return null;
  const ready = library.sources.filter(row => row.status === 'ready').length;
  return <section className="research-management">
    <h2>权限管理</h2>
    <Tabs destroyOnHidden items={[
      { key: 'library', label: <Space size={6}><BookOutlined />研究资料<Tag color="blue">{ready}</Tag></Space>,
        children: <KnowledgePanel open library={library} loading={loading} scope={filters} setScope={setFilters}
          locked={locked} reload={reload} management={{ onImport: () => setImporting(true), onRemoved }}
          onNotice={text => void message.warning(text)} /> },
      { key: 'permissions', label: <Space size={6}><SafetyCertificateOutlined />权限控制台</Space>,
        children: <AccessConsole onChanged={reload} /> },
    ]} />
    {importing && <ImportModal open onClose={() => setImporting(false)} onSaved={async () => {
      await reload();
      void message.success('资料已加入研究库。');
    }} />}
  </section>;
}

export function AccessConsole({ onChanged }: { onChanged: () => Promise<unknown> }) {
  const { message } = App.useApp();
  const [data, setData] = useState<Overview>({ sources: [], audit: [] });
  const [departments, setDepartments] = useState<ResearchDepartment[]>([]);
  const [version, setVersion] = useState(0);
  const [refreshKey, setRefreshKey] = useState(0);
  const [directoryOffline, setDirectoryOffline] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('studies');
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [people, setPeople] = useState<Person[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true); setError('');
    try { await action(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  async function reload() {
    setPreview(null); setPeople([]); setDrafts({});
    const [overview, result] = await Promise.all([
      api<Overview>('/access'),
      api<{ departments: ResearchDepartment[]; version: number; directory_unavailable: boolean }>('/access/departments'),
    ]);
    setData(overview);
    setDepartments(result.departments);
    setVersion(result.version);
    setDirectoryOffline(result.directory_unavailable);
  }
  useEffect(() => { void run(reload); }, []);
  function update(source: Source) {
    void run(async () => {
      await api('/access/sources/' + encodeURIComponent(source.id), {
        method: 'PATCH', body: JSON.stringify({ department: drafts[source.id] }),
      });
      await Promise.all([reload(), onChanged()]);
      void message.success('已更新资料归属');
    });
  }

  const studies = data.sources.filter(study);
  const filtered = data.sources.filter(row => (filter === 'all' || (study(row) && (filter === 'studies' || pending(row))))
    && [row.title, row.id, ownerLabel(row.departments)].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const options = ownerOptions(departments);
  function onSaved(newVersion: number) {
    setVersion(newVersion);
    setPreview(null);
    window.dispatchEvent(new Event('research-controls-saved'));
    void run(async () => { await Promise.all([reload(), onChanged()]); });
  }
  const title = (id: string) => data.sources.find(row => row.id === id)?.title || '已移除资料';

  return <section className="access-console wb-box" aria-label="权限控制台">
    <Alert type="info" showIcon title="看板、原文和智能问答按提报部门统一授权"
      description="子部门继承其上级范围。多部门账号取可见范围的并集，关联资料沿用更严格的限制。" />
    <Space wrap className="access-toolbar">
      <Button icon={<ReloadOutlined />} loading={busy} onClick={() => { setRefreshKey(k => k + 1); void run(reload); }}>刷新</Button>
      <span>资料库调研 {studies.length} 项 · 待确认 {studies.filter(pending).length} 项</span>
    </Space>
    {directoryOffline && <Alert type="warning" showIcon title="飞书通讯录暂不可用，当前显示已登记的部门名称。" />}
    {error && <Alert type="error" title={error} showIcon />}
    <Tabs items={[
      { key: 'ownership', label: '资料归属', children: <>
        <Space wrap className="access-toolbar">
          <Input.Search aria-label="搜索研究资料" placeholder="搜索名称或提报部门" value={query} allowClear onChange={e => setQuery(e.target.value)} />
          <Select aria-label="筛选资料" value={filter} onChange={setFilter} options={[
            { value: 'studies', label: '看板调研' }, { value: 'pending', label: '待确认调研' }, { value: 'all', label: '全部资料' },
          ]} />
        </Space>
        <Table<Source> size="small" rowKey="id" loading={busy} dataSource={filtered} pagination={{ pageSize: 10 }} scroll={{ x: 780 }} columns={[
          { title: '研究资料', dataIndex: 'title', render: (name, row) => <>{name}<small className="access-secondary">{row.kind} · {row.status === 'ready' ? '已保存' : '未获取正文'}</small></> },
          { title: '当前归属', width: 184, render: (_, row) => <><Tag color={pending(row) ? 'orange' : 'blue'}>{ownerLabel(row.departments)}</Tag><small className="access-secondary">{row.basis}</small></> },
          { title: '提报部门', width: 348, render: (_, row) => row.basis === '跟随系统项目' ? '由项目提报部门确定' : row.basis === '跟随原资料'
            ? row.inherited_from.map(key => <Button key={key} type="link" onClick={() => {setFilter('all'); setQuery(key);}}>核对原资料 · {title(key).slice(0, 14)}</Button>)
            : <Space><Select style={{ width: 245 }} aria-label={'提报部门 ' + row.title} disabled={busy || !departments.length}
              showSearch={{ optionFilterProp: 'keywords' }} options={options} value={drafts[row.id] ?? row.department}
              onChange={value => setDrafts(old => ({ ...old, [row.id]: value }))} />
              <Button disabled={busy || drafts[row.id] === undefined || drafts[row.id] === row.department} onClick={() => update(row)}>保存</Button></Space> },
        ]} />
      </> },
      { key: 'departments', label: '部门范围', children: <DepartmentTable departments={departments} studies={studies} busy={busy} version={version} onSaved={onSaved} /> },
      { key: 'fields', label: '保密字段', children: <PrivacyPanel kind="fields" key={'fields-' + version + '-' + refreshKey} onSaved={onSaved} /> },
      { key: 'readers', label: '可见人员', destroyOnHidden: true, children: <PrivacyPanel kind="readers" key={'readers-' + version + '-' + refreshKey} onSaved={onSaved} /> },
      { key: 'preview', label: '验证人员权限', children: <>
        <Input.Search aria-label="验证人员权限" placeholder="输入完整姓名或飞书账号 ID" enterButton="查找" loading={busy}
          onSearch={value => void run(async () => {
            setPreview(null); setPeople([]);
            const result = await api<{ people: Person[] }>('/access/people?q=' + encodeURIComponent(value.trim()));
            setPeople(result.people);
            if (!result.people.length) void message.info('未找到匹配的飞书账号');
          })} />
        <Space wrap className="access-toolbar">{people.map(person => <Button key={person.user_id} disabled={busy} onClick={() => void run(async () => {
          setPreview(null); setPreview(await api('/access/preview?user_id=' + encodeURIComponent(person.user_id)));
        })}>{person.name} · {person.user_id}</Button>)}</Space>
        {preview && <><Alert type="info" title={[preview.access.name, preview.access.label, preview.access.can_submit ? '可提报' : '不可提报', '可见调研 ' + preview.sources.filter(study).length + ' 项', preview.access.private_label].filter(Boolean).join(' · ')}
          description={preview.access.department_names.join('、') || '未匹配已授权的飞书部门'} />
          <Table<Source> size="small" rowKey="id" dataSource={preview.sources} columns={[
            { title: '可见资料', dataIndex: 'title' }, { title: '提报部门', render: (_, row) => ownerLabel(row.departments) },
          ]} /></>}
      </> },
      { key: 'permissions-log', label: '权限变更记录', children: <Table<Audit> size="small" rowKey="sequence" scroll={{ x: 800 }}
        dataSource={data.audit.filter(row => ['set_departments', 'set_readers', 'set_fields'].includes(row.action))} columns={[
          { title: '时间', dataIndex: 'created_at', render: timeLabel },
          { title: '调整对象', render: (_, row) => row.action === 'set_readers' ? <>{row.after_value?.name || row.before_value?.name}<small className="access-secondary">{row.target}</small></> : row.target },
          { title: '调整前', render: (_, row) => formatRule(row.action, row.before_value) },
          { title: '调整后', render: (_, row) => formatRule(row.action, row.after_value) },
          { title: '操作人', dataIndex: 'actor' },
        ]} /> },
      { key: 'audit', label: '归属变更记录', children: <Table<Audit> size="small" rowKey="sequence" dataSource={data.audit.filter(row => row.action === 'assign_department')} columns={[
        { title: '时间', dataIndex: 'created_at', render: timeLabel },
        { title: '资料名称', render: (_, row) => title(row.target) },
        { title: '归属变更', render: (_, row) => (row.before_value?.department || '待确认') + ' → ' + (row.after_value?.department || '待确认') },
        { title: '依据', render: (_, row) => row.after_value?.basis },
        { title: '操作人', render: (_, row) => ({ 'research-dept-migration': '历史归属核对', 'feishu-sync': '飞书同步' }[row.actor] || row.actor) },
      ]} /> },
    ]} />
  </section>;
}
