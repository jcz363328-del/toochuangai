import { useEffect, useState } from 'react';
import { Alert, App, Button, Drawer, Form, Input, Modal, Popconfirm, Select, Space, Table, Tabs, Tag } from 'antd';
import { ReloadOutlined, SafetyCertificateOutlined, UserAddOutlined } from '@ant-design/icons';
import { api, errorText, timeLabel, type AccessProfile } from './api';

type Group = 'COMMON' | 'TK' | 'LKK';
interface Rule { id: string; subject_type: 'user' | 'department'; subject_key: string; name: string; access_group: Group }
interface Person { user_id: string; name: string }
interface Source { id: string; title: string; group: string; catalog_group: string; override_group: Group | null; inherited_from: string[] }
interface AuditValue { name?: string; access_group?: string; catalog_group?: string; override_group?: string | null }
interface Audit { sequence: number; actor: string; action: string; target: string; created_at: string; before_value: AuditValue | null; after_value: AuditValue | null }
interface Overview { rules: Rule[]; sources: Source[]; audit: Audit[]; access: AccessProfile }
const labels: Record<string, string> = { COMMON: '普通组（空白）', TK: 'TK', LKK: 'LKK', UNCLASSIFIED: '待分组 · 仅 LKK' };
const choices = (['LKK', 'TK', 'COMMON'] as const).map(value => ({ value, label: labels[value] }));
const groupTag = (value: string) => <Tag color={value === 'LKK' ? 'purple' : value === 'TK' ? 'blue' : value === 'UNCLASSIFIED' ? 'orange' : 'default'}>{labels[value] || value}</Tag>;
function describeChange(audit: Audit) {
  const before = audit.before_value, after = audit.after_value;
  if (audit.action === 'delete_rule') return `${labels[before?.access_group || ''] || '指定规则'} → 恢复部门或默认规则`;
  if (audit.action === 'override_source_group') return `${labels[before?.override_group || ''] || '跟随飞书 / 关联资料'} → ${labels[after?.override_group || ''] || '跟随飞书 / 关联资料'}`;
  const previous = before?.access_group || before?.catalog_group || '';
  const next = after?.access_group || after?.catalog_group || '';
  return `${labels[previous] || '未设置'} → ${labels[next] || '待分组'}`;
}

export default function AccessConsole({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => Promise<unknown> }) {
  const { message } = App.useApp();
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<Rule | 'new' | null>(null);
  const [form] = Form.useForm();
  const subjectType = Form.useWatch('subject_type', form) || 'user';
  const [query, setQuery] = useState('');
  const [people, setPeople] = useState<Person[]>([]);
  const [searching, setSearching] = useState(false);
  const [sourceQuery, setSourceQuery] = useState('');
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [previewPeople, setPreviewPeople] = useState<Person[]>([]);
  const [preview, setPreview] = useState<{ access: AccessProfile; sources: { id: string; title: string; project_group: string }[] } | null>(null);

  async function load() {
    setLoading(true); setError('');
    try { setData(await api<Overview>('/access')); setDrafts({}); }
    catch (caught) { setError(errorText(caught)); }
    finally { setLoading(false); }
  }
  useEffect(() => { if (open) void load(); }, [open]);
  async function change(action: () => Promise<unknown>) {
    setSaving(true); setError('');
    try { await action(); await onChanged(); await load(); void message.success('权限设置已保存'); return true; }
    catch (caught) { setError(errorText(caught)); return false; }
    finally { setSaving(false); }
  }
  function edit(rule: Rule | 'new') {
    setEditing(rule); setQuery(''); setPeople(rule === 'new' ? [] : [{ user_id: rule.subject_key, name: rule.name }]);
    form.resetFields(); form.setFieldsValue(rule === 'new' ? { subject_type: 'user', access_group: 'COMMON' } : rule);
  }
  async function findPeople(value: string, forPreview = false) {
    setSearching(true);
    try {
      const found = await api<{ people: Person[] }>(`/access/people?q=${encodeURIComponent(value.trim())}`);
      if (forPreview) setPreviewPeople(found.people); else setPeople(found.people);
      if (!found.people.length) void message.info('未找到对应账号，请输入完整姓名或飞书账号 ID。');
    } catch (caught) { setError(errorText(caught)); }
    finally { setSearching(false); }
  }
  async function showPreview(userId: string) {
    setSearching(true);
    try { setPreview(await api(`/access/preview?user_id=${encodeURIComponent(userId)}`)); }
    catch (caught) { setError(errorText(caught)); }
    finally { setSearching(false); }
  }
  const ruleColumns = [
    { title: '人员 / 部门', dataIndex: 'name', render: (value: string, rule: Rule) => <div>{value}<small className="access-secondary">{rule.subject_type === 'user' ? '个人指定 · 账号绑定' : '部门及其子部门'}</small></div> },
    { title: '所属组', dataIndex: 'access_group', render: groupTag },
    { title: '操作', render: (_: unknown, rule: Rule) => <Space><Button size="small" disabled={saving} onClick={() => edit(rule)}>编辑</Button><Popconfirm title="删除这条规则？" description="删除后将按其他部门规则或普通组计算权限。" onConfirm={() => change(() => api(`/access/rules/${rule.id}`, { method: 'DELETE' }))}><Button size="small" danger disabled={saving}>删除</Button></Popconfirm></Space> },
  ];
  return <Drawer title={<Space><SafetyCertificateOutlined />用研权限控制台</Space>} open={open} onClose={onClose} size={1020} className="access-console">
    <Alert type="info" showIcon title="LKK：全部资料；TK：除 LKK 外的资料；普通组：仅项目组为空的资料。" description="个人指定优先于部门规则；多个部门同时命中时按 LKK、TK、普通组的顺序确定。权限控制台仅供 LKK 组资料管理员使用。" />
    <div className="access-toolbar"><Button icon={<ReloadOutlined />} loading={loading} onClick={() => void load()}>刷新控制台</Button><Button loading={saving} onClick={() => void change(() => api('/access/sync', { method: 'POST', body: '{}' }))}>同步飞书分组</Button><span>分组变更会应用于原文、检索、导出和历史回答。</span></div>
    {error && <Alert type="error" showIcon title={error} className="form-error" />}
    <Tabs items={[
      { key: 'members', label: '人员与部门', children: <><Button type="primary" icon={<UserAddOutlined />} disabled={saving} onClick={() => edit('new')}>添加授权规则</Button><Table className="access-table" size="small" rowKey="id" loading={loading} dataSource={data?.rules || []} columns={ruleColumns} pagination={{ pageSize: 12 }} scroll={{ x: 560 }} /></> },
      { key: 'sources', label: '资料分组', children: <>
        <p className="access-help">默认跟随飞书目录“项目组”列。可设置本地覆盖，恢复“跟随飞书 / 关联资料”后重新按目录计算。相同来源的副本及关联资料会继承较严格的分组。</p>
        <Input.Search placeholder="搜索资料名称" aria-label="搜索权限资料" value={sourceQuery} onChange={event => setSourceQuery(event.target.value)} allowClear />
        <Table className="access-table" size="small" rowKey="id" loading={loading} dataSource={(data?.sources || []).filter(source => source.title.toLowerCase().includes(sourceQuery.toLowerCase()))} pagination={{ pageSize: 10 }} scroll={{ x: 750 }} columns={[
          { title: '研究资料', dataIndex: 'title', width: 280, render: (title: string, source: Source) => <div>{title}<small className="access-secondary">飞书：{labels[source.catalog_group] || '待分组'}{source.inherited_from.length ? ' · 继承关联资料' : ''}</small></div> },
          { title: '当前生效', dataIndex: 'group', render: groupTag },
          { title: '本地设置', render: (_: unknown, source: Source) => <Space><Select aria-label={`资料分组：${source.title}`} value={drafts[source.id] ?? source.override_group ?? 'FOLLOW'} style={{ width: 180 }} disabled={saving} options={[{ value: 'FOLLOW', label: '跟随飞书 / 关联资料' }, ...choices]} onChange={value => setDrafts({ ...drafts, [source.id]: value })} /><Button size="small" disabled={saving || drafts[source.id] === undefined} onClick={() => void change(() => api(`/access/sources/${source.id}`, { method: 'PATCH', body: JSON.stringify({ group: drafts[source.id] === 'FOLLOW' ? null : drafts[source.id] }) }))}>应用</Button></Space> },
        ]} />
      </> },
      { key: 'preview', label: '验证人员权限', children: <>
        <p className="access-help">查询指定账号的实际分组及可见资料，不切换当前登录身份。</p>
        <Input.Search aria-label="查找权限验证人员" placeholder="输入完整姓名或飞书账号 ID" enterButton="查找人员" loading={searching} onSearch={value => void findPeople(value, true)} />
        <Space className="access-toolbar" wrap>{previewPeople.map(person => <Button key={person.user_id} loading={searching} onClick={() => void showPreview(person.user_id)}>{person.name}<small className="access-secondary">{person.user_id}</small></Button>)}</Space>
        {preview && <><Alert type="success" title={<>{preview.access.name} · {groupTag(preview.access.group)} · 可见 {preview.sources.length} 份资料</>} description={`${preview.access.reason}；部门：${preview.access.department_names.join('、') || '未返回部门'}`} /><Table className="access-table" size="small" rowKey="id" dataSource={preview.sources} columns={[{ title: '可见资料', dataIndex: 'title' }, { title: '项目组', dataIndex: 'project_group', render: groupTag }]} pagination={{ pageSize: 10 }} /></>}
      </> },
      { key: 'audit', label: '变更记录', children: <Table size="small" rowKey="sequence" dataSource={data?.audit || []} pagination={{ pageSize: 12 }} scroll={{ x: 700 }} columns={[
        { title: '时间', dataIndex: 'created_at', render: timeLabel },
        { title: '操作', dataIndex: 'action', render: (action: string) => ({ set_rule: '设置人员/部门规则', delete_rule: '删除规则', sync_source_group: '同步飞书分组', override_source_group: '调整资料分组' }[action] || action) },
        { title: '对象 / 变更', render: (_: unknown, audit: Audit) => <div>{data?.sources.find(source => source.id === audit.target)?.title || audit.after_value?.name || audit.before_value?.name || audit.target}<small className="access-secondary">{describeChange(audit)}</small></div> },
        { title: '操作人', dataIndex: 'actor', render: (actor: string) => ({ 'initial-policy': '初始化名单', 'initial-directory-policy': '初始化目录', 'feishu-sync': '飞书同步' }[actor] || (actor === data?.access.user_id ? data.access.name : data?.rules.find(rule => rule.subject_type === 'user' && rule.subject_key === actor)?.name) || actor) },
      ]} /> },
    ]} />
    <Modal title={editing === 'new' ? '添加权限规则' : '编辑权限规则'} open={!!editing} onCancel={() => !saving && setEditing(null)} okText="保存权限" cancelText="取消" confirmLoading={saving} onOk={() => form.submit()}>
      <Form form={form} layout="vertical" onFinish={async values => {
        const success = await change(() => api(editing === 'new' ? '/access/rules' : `/access/rules/${(editing as Rule).id}`, { method: editing === 'new' ? 'POST' : 'PATCH', body: JSON.stringify(values) }));
        if (success) setEditing(null);
      }}>
        <Form.Item name="subject_type" label="授权对象"><Select disabled={editing !== 'new'} options={[{ value: 'user', label: '指定人员（优先于部门）' }, { value: 'department', label: '部门及其子部门' }]} onChange={() => form.setFieldValue('subject_key', undefined)} /></Form.Item>
        {subjectType === 'user' && editing === 'new' && <Input.Search aria-label="查找授权人员" placeholder="完整姓名或飞书账号 ID" value={query} onChange={event => setQuery(event.target.value)} enterButton="查找" loading={searching} onSearch={value => void findPeople(value)} />}
        <Form.Item name="subject_key" label={subjectType === 'user' ? '人员账号' : '部门名称'} rules={[{ required: true, message: '请指定授权对象' }]}>
          {subjectType === 'user' ? <Select disabled={editing !== 'new'} options={people.map(person => ({ value: person.user_id, label: `${person.name} · ${person.user_id}` }))} placeholder="查找后选择账号" /> : <Input disabled={editing !== 'new'} maxLength={120} placeholder="请输入完整部门名称" />}
        </Form.Item>
        <Form.Item name="access_group" label="所属项目组" rules={[{ required: true }]}><Select options={choices} /></Form.Item>
      </Form>
    </Modal>
  </Drawer>;
}
