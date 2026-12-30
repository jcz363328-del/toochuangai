import { useEffect, useState } from 'react';
import { Alert, App, Button, Checkbox, Empty, Input, Modal, Radio, Segmented, Select, Space, Spin, Switch, Table, Tag } from 'antd';
import { PlusOutlined, SearchOutlined } from '@ant-design/icons';
import { api, errorText, ownerOptions, type ResearchDepartment } from './api';
import './permission-controls.css';

type Saved = (version: number) => void;
type Level = ResearchDepartment['level'];
interface Field { code: string; label: string; section_name: string; is_private: boolean }
interface Person { user_id: string; name: string }
interface Reader extends Person { mode: 'all' | 'none' | 'selected' | 'default'; codes: string[]; basis: string }
interface Privacy { fields: Field[]; readers: Reader[]; version: number; warnings: string[] }
const levels = { FULL: '全部调研', SHARED: '排除彩妆、新业务及待确认', CUSTOM: '自定义', NONE: '无查看权限' };
const modes = { all: '全部保密字段', selected: '指定字段', none: '不可见', default: '跟随默认权限' };
const fieldName = (field: Field) => field.code + ' · ' + field.label;
const matches = (query: string, ...values: string[]) => values.join(' ').toLowerCase().includes(query.trim().toLowerCase());
const same = (a: string[], b: string[]) => a.length === b.length && a.every(k => b.includes(k));

export function formatRule(action: string, value?: Record<string, any>) {
  if (action === 'set_fields') return Object.entries(value || {}).map(([k, v]) => k + (v ? ' 保密' : ' 普通')).join('、');
  if (action === 'set_departments' && value) return [levels[value.level as Level], ...value.owners, value.can_submit ? '可提报' : '不可提报'].join(' · ');
  return value ? [modes[value.mode as Reader['mode']], ...value.codes].join(' · ') : modes.default;
}

function useSave(onSaved: Saved) {
  const { message } = App.useApp();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function save(body: object, close: () => void) {
    setSaving(true);
    setError('');
    try {
      const result = await api<{version: number}>('/access/controls', { method: 'PATCH', body: JSON.stringify(body) });
      close();
      onSaved(result.version);
      void message.success('权限设置已保存');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  }
  return { saving, save, error, setError };
}

export function DepartmentTable({ departments, studies, busy, version, onSaved }: {
  departments: ResearchDepartment[]; studies: { shared: boolean; departments: string[] }[];
  busy: boolean; version: number; onSaved: Saved;
}) {
  const [draft, setDraft] = useState<(ResearchDepartment & {version: number})>();
  const { saving, save, error, setError } = useSave(onSaved);
  const original = departments.find(r => r.id === draft?.id);
  function count(row: ResearchDepartment) {
    if (row.level === 'FULL') return studies.length;
    if (row.level === 'SHARED') return studies.filter(s => s.shared).length;
    if (row.level === 'CUSTOM') return studies.filter(s => s.departments.length && s.departments.every(n => row.owners.includes(n))).length;
    return 0;
  }
  const close = () => setDraft(undefined);
  return <>
    <Table<ResearchDepartment> size="small" rowKey="id" loading={busy} dataSource={departments} pagination={false} scroll={{ x: 800 }} columns={[
      { title: '飞书部门', dataIndex: 'path' },
      { title: '查看范围', render: (_, r) => <><Tag color={r.level === 'FULL' ? 'blue' : r.level === 'CUSTOM' ? 'cyan' : undefined}>{levels[r.level]}</Tag>
        {r.level === 'CUSTOM' && <small className="access-secondary">{r.owners.join('、')}</small>}</> },
      { title: '提报需求', render: (_, r) => r.can_submit ? <Tag color="blue">可提报</Tag> : '不可提报' },
      { title: '可见的资料库调研', render: (_, r) => count(r) + ' 项' },
      { title: '操作', width: 105, fixed: 'end', render: (_, r) => <Button type="link" size="small" disabled={busy}
        onClick={() => { setError(''); setDraft({ ...r, version }); }}>调整权限</Button> },
    ]} />
    {draft && <Modal open title={'调整权限 · ' + draft.path} onCancel={close} mask={{ closable: false }} confirmLoading={saving}
      okText="保存权限" cancelText="取消" okButtonProps={{ disabled: !original || (draft.level === 'CUSTOM' && !draft.owners.length)
        || (draft.can_submit === original.can_submit && draft.level === original.level && (draft.level !== 'CUSTOM' || same(draft.owners, original.owners))) }}
      onOk={() => save({ action: 'department', version: draft.version, id: draft.id, level: draft.level,
        can_submit: draft.can_submit, owners: draft.level === 'CUSTOM' ? draft.owners : [] }, close)}>
      <div className="permission-form">
        <b>查看范围</b>
        <Radio.Group value={draft.level} onChange={e => setDraft({ ...draft, level: e.target.value })} className="permission-options">
          {Object.entries(levels).map(([key, label]) => <Radio key={key} value={key}>{label}</Radio>)}
        </Radio.Group>
        {draft.level === 'CUSTOM' && <Select mode="multiple" aria-label="允许查看的提报部门" placeholder="选择允许查看的提报部门"
          options={ownerOptions(departments).slice(1)} value={draft.owners} showSearch={{ optionFilterProp: 'keywords' }}
          onChange={owners => setDraft({ ...draft, owners })} />}
        <Alert type="info" showIcon title={'该部门可查看 ' + count(draft) + ' / ' + studies.length + ' 项调研'}
          description={draft.level === 'FULL' ? '包含尚未确认提报部门的调研。' : '不含待确认调研。多部门成员的实际范围取并集。'} />
        <div className="permission-bar"><b>允许提报调研需求</b><Switch aria-label="允许提报调研需求" checked={draft.can_submit}
          onChange={can_submit => setDraft({ ...draft, can_submit })} /></div>
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>}
  </>;
}

export function PrivacyPanel({ kind, onSaved }: { kind: 'fields' | 'readers'; onSaved: Saved }) {
  const [data, setData] = useState<Privacy>();
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let live = true;
    async function load() {
      setError('');
      const [privacy, staff] = await Promise.all([
        api<Pick<Privacy, 'fields' | 'version'>>('/access/privacy'),
        kind === 'readers' ? api<Omit<Privacy, 'fields'>>('/access/readers') : null,
      ]);
      if (staff && staff.version !== privacy.version) throw Error('设置已变更，请重新加载。');
      if (live) setData({ ...privacy, readers: staff?.readers || [], warnings: staff?.warnings || [] });
    }
    load().catch(e => { if (live) setError(errorText(e)); });
    return () => { live = false; };
  }, [kind, attempt]);
  if (error) return <Alert type="error" title={error} action={<Button onClick={() => retry(attempt + 1)}>重新加载</Button>} />;
  if (!data) return <div className="permission-loading"><Spin /> 正在读取权限设置</div>;
  return kind === 'fields' ? <FieldEditor {...data} onSaved={onSaved} /> : <ReaderEditor {...data} onSaved={onSaved} />;
}

function FieldEditor({ fields, version, onSaved }: Privacy & { onSaved: Saved }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('全部');
  const [changes, setChanges] = useState<Record<string, boolean>>({});
  const [confirm, setConfirm] = useState(false);
  const { saving, save, error, setError } = useSave(onSaved);
  const active = (f: Field) => changes[f.code] ?? f.is_private;
  const changed = fields.filter(f => active(f) !== f.is_private);
  const hide = changed.filter(active).map(fieldName);
  const reveal = changed.filter(f => !active(f)).map(fieldName);
  const selected = fields.filter(active).length;
  const groups = new Map<string, Field[]>();
  for (const f of fields) {
    if (!matches(query, f.code, f.label, f.section_name) || (filter !== '全部' && active(f) !== (filter === '保密'))) continue;
    const key = f.section_name || '其他字段';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(f);
  }
  return <>
    <div className="permission-bar permission-field-tools">
      <Space wrap>
        <Input aria-label="搜索画像字段" placeholder="搜字段名、列号或分组" prefix={<SearchOutlined />} allowClear value={query} onChange={e => setQuery(e.target.value)} />
        <Segmented value={filter} onChange={setFilter} options={['全部', '保密', '普通'].map((value, i) =>
          ({ value, label: value + ' ' + [fields.length, selected, fields.length - selected][i] }))} />
      </Space>
      <Space><Button disabled={!changed.length} onClick={() => setChanges({})}>放弃修改</Button>
        <Button type="primary" disabled={!changed.length} onClick={() => { setConfirm(true); setError(''); }}>保存字段{changed.length ? '（' + changed.length + '）' : ''}</Button>
      </Space>
    </div>
    <p className="access-help">勾选后设为保密，只有获授权的人员可查看。未勾选的字段对有权查看该档案的人员可见。</p>
    {!groups.size && <Empty description="没有匹配的字段" />}
    {Array.from(groups, ([group, rows]) => <section key={group} className="permission-group">
      <b>{group}</b>
      <div>{rows.map(f => <Checkbox key={f.code} checked={active(f)} onChange={e => setChanges({ ...changes, [f.code]: e.target.checked })}>
        <span className="permission-code">{f.code}</span>{f.label}{active(f) !== f.is_private && <Tag color="orange">已修改</Tag>}
      </Checkbox>)}</div>
    </section>)}
    <Modal title="确认调整保密字段" open={confirm} confirmLoading={saving} okText="确认保存" cancelText="取消" okButtonProps={{ danger: !!reveal.length }}
      onCancel={() => setConfirm(false)} onOk={() => save({ action: 'fields', version, changes: Object.fromEntries(changed.map(f => [f.code, active(f)])), confirm_public: !!reveal.length }, () => setConfirm(false))}>
      {!!hide.length && <p>设为保密　{hide.join('、')}</p>}
      {!!reveal.length && <Alert type="warning" showIcon title="以下字段将对所有有权查看对应档案的人员开放" description={reveal.join('、')} />}
      {error && <Alert type="error" showIcon title={error} />}
    </Modal>
  </>;
}

function ReaderEditor({ readers, fields, version, warnings, onSaved }: Privacy & { onSaved: Saved }) {
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Person[]>([]);
  const [open, setOpen] = useState(false);
  const [finding, setFinding] = useState(false);
  const [draft, setDraft] = useState<Reader>();
  const { saving, save, error, setError } = useSave(onSaved);
  const original = readers.find(r => r.user_id === draft?.user_id);
  const options = fields.filter(f => f.is_private).map(f => ({ label: fieldName(f), value: f.code }));
  function edit(person?: Person) {
    const current = readers.find(r => r.user_id === person?.user_id);
    setError(''); setOpen(true); setFound([]);
    setDraft(current || (person && { ...person, mode: 'selected', codes: [], basis: '' }));
  }
  async function find(name: string) {
    setError(''); setFinding(true); setFound([]);
    try {
      const result = await api<{people: Person[]}>('/access/people?q=' + encodeURIComponent(name.trim()));
      setFound(result.people);
      if (!result.people.length) setError('未找到匹配的飞书账号');
    } catch (e) { setError(errorText(e)); } finally { setFinding(false); }
  }
  const close = () => setOpen(false);
  return <>
    <div className="permission-bar">
      <Input aria-label="筛选可见人员" placeholder="搜姓名、账号或授权来源" prefix={<SearchOutlined />} allowClear value={query} onChange={e => setQuery(e.target.value)} />
      <Button type="primary" icon={<PlusOutlined />} onClick={() => edit()}>添加可见人员</Button>
    </div>
    <p className="access-help">本地开发员保留全部权限。个人设置优先于部门和主站默认授权，仅在本人有权查看的档案中生效，不额外授予编辑或导出权限。</p>
    {warnings.map(text => <Alert key={text} type="warning" showIcon title={text} />)}
    <Table<Reader> size="small" rowKey="user_id" dataSource={readers.filter(r => matches(query, r.name, r.user_id, r.basis))} scroll={{ x: 750 }} columns={[
      { title: '飞书成员', render: (_, r) => <>{r.name}<small className="access-secondary">{r.user_id}</small></> },
      { title: '授权来源', render: (_, r) => <>{r.basis || '个人设置'}{r.basis && r.mode !== 'default' && <Tag color="blue">已单独设置</Tag>}</> },
      { title: '保密字段范围', render: (_, r) => r.mode === 'selected' ? options.filter(o => r.codes.includes(o.value)).map(o => o.label).join('、') || '无可见字段'
        : <Tag color={r.mode === 'none' ? undefined : 'blue'}>{r.mode === 'default' ? modes.all : modes[r.mode]}</Tag> },
      { title: '操作', width: 105, fixed: 'end', render: (_, r) => <Button type="link" size="small" onClick={() => edit(r)}>调整权限</Button> },
    ]} />
    {open && <Modal open title={draft ? '保密字段权限 · ' + draft.name : '添加可见人员'} onCancel={close} mask={{ closable: false }}
      confirmLoading={saving} okText="保存授权" cancelText="取消" okButtonProps={{ disabled: !draft || (draft.mode === 'selected' && !draft.codes.length)
        || (draft.mode === (original?.mode || 'default') && (draft.mode !== 'selected' || same(draft.codes, original?.codes || []))) }}
      onOk={() => draft && save({ action: 'reader', version, user_id: draft.user_id, mode: draft.mode, codes: draft.mode === 'selected' ? draft.codes : [] }, close)}>
      <div className="permission-form">
        {!draft ? <>
          <Input.Search aria-label="查找可见人员" placeholder="输入完整姓名或飞书账号 ID" enterButton="查找" loading={finding} onSearch={find} />
          {found.map(p => <Button key={p.user_id} onClick={() => edit(p)}>{p.name} · {p.user_id}</Button>)}
        </> : <>
          <span className="access-secondary">{draft.user_id}　{draft.basis || '个人设置'}</span>
          <Radio.Group className="permission-options" value={draft.mode} onChange={e => setDraft({ ...draft, mode: e.target.value })}>
            {Object.entries(modes).map(([key, text]) => <Radio key={key} value={key}>{text}</Radio>)}
          </Radio.Group>
          {draft.mode === 'selected' && <Select mode="multiple" aria-label="允许查看的保密字段" placeholder="选择可见的保密字段"
            showSearch={{ optionFilterProp: 'label' }} options={options} value={draft.codes} onChange={codes => setDraft({ ...draft, codes })} />}
          <Alert type="info" showIcon title={{
            selected: '仅允许查看指定的保密字段。以后新增的保密字段需另行授权。',
            all: '允许查看当前和今后新增的全部保密字段。',
            none: '即使已通过部门或主站获得权限，也不可查看保密字段。',
            default: '清除个人设置，恢复部门及主站的默认授权。',
          }[draft.mode]} />
        </>}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>}
  </>;
}
