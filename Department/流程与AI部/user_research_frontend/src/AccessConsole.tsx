import { useEffect, useState } from 'react';
import { Alert, App, Button, Drawer, Input, Select, Space, Table, Tabs, Tag } from 'antd';
import { ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { api, errorText, ownerLabel, ownerOptions, timeLabel, type AccessProfile, type ResearchDepartment } from './api';

interface Source {
  id: string; title: string; kind: string; status: string; departments: string[];
  department: string; basis: string; inherited_from: string[]; shared: boolean;
}
interface Audit { sequence: number; actor: string; action: string; target: string; before_value?: { department?: string }; after_value?: { department?: string; basis?: string }; created_at: string }
interface Overview { sources: Source[]; audit: Audit[] }
interface Person { user_id: string; name: string }
interface Preview { access: AccessProfile; sources: Source[] }
const study = (row: Source) => row.status === 'ready' && ['调研', '深访'].includes(row.kind);
const pending = (row: Source) => row.departments.includes('');
const scopeTag = (all: boolean) => <Tag color={all ? 'blue' : 'default'}>{all ? '全部调研' : '排除彩妆、新业务及待确认'}</Tag>;

export default function AccessConsole({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => Promise<unknown> }) {
  const { message } = App.useApp();
  const [data, setData] = useState<Overview>({ sources: [], audit: [] });
  const [departments, setDepartments] = useState<ResearchDepartment[]>([]);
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
    setData(await api<Overview>('/access'));
    const result = await api<{ departments: ResearchDepartment[] }>('/access/departments');
    setDepartments(result.departments);
  }
  useEffect(() => { if (open) void run(reload); }, [open]);
  function update(source?: Source) {
    void run(async () => {
      await api(source ? '/access/sources/' + encodeURIComponent(source.id) : '/access/sync', {
        method: source ? 'PATCH' : 'POST', body: JSON.stringify(source ? { department: drafts[source.id] } : {}),
      });
      await Promise.all([reload(), onChanged()]);
      void message.success(source ? '已更新资料归属' : '已核对飞书目录归属');
    });
  }

  const studies = data.sources.filter(study);
  const filtered = data.sources.filter(row => (filter === 'all' || (study(row) && (filter === 'studies' || pending(row))))
    && [row.title, row.id, ownerLabel(row.departments)].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const options = ownerOptions(departments);
  const shared = studies.filter(row => row.shared).length;
  const title = (id: string) => data.sources.find(row => row.id === id)?.title || '已移除资料';

  return <Drawer title={<Space><SafetyCertificateOutlined />用研权限控制台</Space>} open={open} onClose={onClose} size={1020} className="access-console">
    <Alert type="info" showIcon title="看板、原文和智能问答按提报部门统一授权"
      description="限制查看的部门无法读取彩妆品类事业部、新业务拓展部和待确认资料。子部门继承其上级范围。多部门账号取可见范围的并集，关联资料沿用更严格的限制。" />
    <Space wrap className="access-toolbar">
      <Button icon={<ReloadOutlined />} loading={busy} onClick={() => void run(reload)}>刷新</Button>
      <Button disabled={busy} onClick={() => update()}>核对飞书目录归属</Button>
      <span>资料库调研 {studies.length} 项 · 待确认 {studies.filter(pending).length} 项</span>
    </Space>
    {error && <Alert type="error" title={error} showIcon />}
    <Tabs items={[
      { key: 'ownership', label: '资料归属', children: <>
        <Space wrap className="access-toolbar">
          <Input.Search aria-label="搜索研究资料" placeholder="搜索名称或提报部门" value={query} allowClear onChange={e => setQuery(e.target.value)} />
          <Select aria-label="筛选资料" value={filter} onChange={setFilter} options={[
            { value: 'studies', label: '看板调研' }, { value: 'pending', label: '待确认调研' }, { value: 'all', label: '全部资料及目录记录' },
          ]} />
        </Space>
        <Table<Source> size="small" rowKey="id" loading={busy} dataSource={filtered} pagination={{ pageSize: 10 }} scroll={{ x: 780 }} columns={[
          { title: '研究资料', dataIndex: 'title', render: (name, row) => <>{name}<small className="access-secondary">{row.kind} · {row.status === 'ready' ? '已保存' : '未获取正文'}</small></> },
          { title: '当前归属', width: 184, render: (_, row) => <><Tag color={pending(row) ? 'orange' : 'blue'}>{ownerLabel(row.departments)}</Tag><small className="access-secondary">{row.basis}</small></> },
          { title: '提报部门', width: 348, render: (_, row) => row.basis === '跟随原资料'
            ? row.inherited_from.map(key => <Button key={key} type="link" onClick={() => {setFilter('all'); setQuery(key);}}>核对原资料 · {title(key).slice(0, 14)}</Button>)
            : <Space><Select style={{ width: 245 }} aria-label={'提报部门 ' + row.title} disabled={busy || !departments.length}
              showSearch={{ optionFilterProp: 'keywords' }} options={options} value={drafts[row.id] ?? row.department}
              onChange={value => setDrafts(old => ({ ...old, [row.id]: value }))} />
              <Button disabled={busy || drafts[row.id] === undefined || drafts[row.id] === row.department} onClick={() => update(row)}>保存</Button></Space> },
        ]} />
      </> },
      { key: 'departments', label: '部门范围', children: <Table<ResearchDepartment> size="small" rowKey="id" loading={busy} dataSource={departments} pagination={false} columns={[
        { title: '飞书部门', dataIndex: 'path' },
        { title: '查看范围', render: (_, row) => row.level === 'NONE' ? <Tag>无查看权限</Tag> : scopeTag(row.level === 'FULL') },
        { title: '提报需求', render: (_, row) => row.can_submit ? <Tag color="blue">可提报</Tag> : '不可提报' },
        { title: '可见的资料库调研', render: (_, row) => (row.level === 'FULL' ? studies.length : row.level === 'SHARED' ? shared : 0) + ' 项' },
      ]} /> },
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
        {preview && <><Alert type="info" title={[preview.access.name, preview.access.label, preview.access.can_submit ? '可提报' : '不可提报', '可见调研 ' + preview.sources.filter(study).length + ' 项'].join(' · ')}
          description={preview.access.department_names.join('、') || '未匹配已授权的飞书部门'} />
          <Table<Source> size="small" rowKey="id" dataSource={preview.sources} columns={[
            { title: '可见资料', dataIndex: 'title' }, { title: '提报部门', render: (_, row) => ownerLabel(row.departments) },
          ]} /></>}
      </> },
      { key: 'audit', label: '归属变更记录', children: <Table<Audit> size="small" rowKey="sequence" dataSource={data.audit.filter(row => row.action === 'assign_department')} columns={[
        { title: '时间', dataIndex: 'created_at', render: timeLabel },
        { title: '资料名称', render: (_, row) => title(row.target) },
        { title: '归属变更', render: (_, row) => (row.before_value?.department || '待确认') + ' → ' + (row.after_value?.department || '待确认') },
        { title: '依据', render: (_, row) => row.after_value?.basis },
        { title: '操作人', render: (_, row) => ({ 'research-dept-migration': '历史归属核对', 'feishu-sync': '飞书同步' }[row.actor] || row.actor) },
      ]} /> },
    ]} />
  </Drawer>;
}
