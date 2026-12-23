import { useState } from 'react';
import { Alert, App, Button, Checkbox, Input, Modal, Select } from 'antd';
import { ArrowDownOutlined, ArrowUpOutlined, CloseOutlined, LockOutlined, SearchOutlined } from '@ant-design/icons';
import { api, config, errorText } from './api';

export type DirectoryField = {
  code: string;
  label: string;
  section_name: string;
  is_private: boolean;
  is_builtin: boolean;
  options: string[];
};
export type Column = { code: string; label: string };
const defaults = ['M', 'N', 'O', 'G', 'H'];
const shortNames: Record<string, string> = { M: '年龄', N: '种族', O: '肤色', G: '职业', H: '国家' };
const storageKey = 'research:directory-columns:v1:' + config.access.user_id;

function readColumns(): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (Array.isArray(value) && value.every(k => typeof k === 'string')) return Array.from(new Set<string>(value));
  } catch { /* Use the original layout when browser storage is unavailable. */ }
  return defaults;
}

export function useColumns(tags: DirectoryField[]) {
  const { message } = App.useApp();
  const [preferred, setPreferred] = useState(readColumns);
  const choices = tags.filter(t => t.code !== 'B').map(t => ({
    ...t, label: shortNames[t.code] || t.label, original: t.label,
  }));
  // Keep the existing locked ethnicity placeholder on the default layout.
  if (!choices.some(t => t.code === 'N')) {
    choices.push({ code: 'N', label: '种族', original: '族裔', section_name: '基础信息',
      is_private: true, is_builtin: true, options: [] });
  }
  const byCode = new Map(choices.map(t => [t.code, t]));
  const columns = preferred.flatMap(code => byCode.get(code) || []);
  function saveColumns(codes: string[]) {
    setPreferred(codes);
    try {
      localStorage.setItem(storageKey, JSON.stringify(codes));
    } catch {
      void message.warning('浏览器禁止保存偏好，本次设置仅在当前工作台生效。');
    }
  }
  return { choices, columns, saveColumns };
}

export function ColumnSettings({ layout, close }: { layout: ReturnType<typeof useColumns>; close: () => void }) {
  const [picked, setPicked] = useState(layout.columns.map(t => t.code));
  const [search, setSearch] = useState('');
  const names = new Map(layout.choices.map(t => [t.code, t.label]));
  const groups = new Map<string, typeof layout.choices>();
  for (const t of layout.choices) {
    if (!(t.label + t.original + t.section_name).toLowerCase().includes(search.trim().toLowerCase())) continue;
    if (!groups.has(t.section_name)) groups.set(t.section_name, []);
    groups.get(t.section_name)!.push(t);
  }
  function remove(code: string) {
    setPicked(picked.filter(k => k !== code));
  }
  function move(i: number, step: number) {
    const next = [...picked];
    [next[i], next[i + step]] = [next[i + step], next[i]];
    setPicked(next);
  }
  return (
    <Modal open title="列设置" width={780} onCancel={close} centered
      footer={<div className="ud-column-footer">
        <Button type="link" onClick={() => { setPicked(defaults); setSearch(''); }}>恢复默认</Button>
        <Button onClick={close}>取消</Button>
        <Button type="primary" onClick={() => { layout.saveColumns(picked); close(); }}>保存为默认</Button>
      </div>}>
      <p className="ud-help">仅对当前浏览器中的本人账号生效。用户档案和头像固定在首列。</p>
      <div className="ud-columns">
        <section>
          <Input prefix={<SearchOutlined />} placeholder="搜索字段或标签" allowClear value={search}
            onChange={e => setSearch(e.target.value)} />
          <div className="ud-column-list">
            {!groups.size && <p className="ud-help">没有匹配的字段</p>}
            {Array.from(groups, ([name, items]) => (
              <div key={name}>
                <h4>{name}</h4>
                {items.map(t => (
                  <Checkbox key={t.code} checked={picked.includes(t.code)}
                    onChange={e => e.target.checked ? setPicked([...picked, t.code]) : remove(t.code)}>
                    {t.label} {t.is_private && <LockOutlined title="保密字段" />}
                  </Checkbox>
                ))}
              </div>
            ))}
          </div>
        </section>
        <section>
          <h4>展示顺序 · {picked.length + 1} 列</h4>
          <div className="ud-column-list">
            <div className="ud-column-fixed"><LockOutlined /> 用户档案</div>
            {picked.map((code, i) => {
              const name = names.get(code);
              return <div className="ud-picked" key={code}>
                <span title={name}>{name}</span>
                <Button size="small" type="text" aria-label={'上移' + name} icon={<ArrowUpOutlined />}
                  disabled={!i} onClick={() => move(i, -1)} />
                <Button size="small" type="text" aria-label={'下移' + name} icon={<ArrowDownOutlined />}
                  disabled={i === picked.length - 1} onClick={() => move(i, 1)} />
                <Button size="small" type="text" aria-label={'移除' + name} icon={<CloseOutlined />}
                  onClick={() => remove(code)} />
              </div>;
            })}
          </div>
        </section>
      </div>
    </Modal>
  );
}

const lines = (v: string) => [...new Set(v.split('\n').map(s => s.trim()).filter(Boolean))];

export function CreateTag({ close, created, offerColumn = false }: {
  close: () => void;
  created: (code: string, show: boolean) => Promise<void>;
  offerColumn?: boolean;
}) {
  const [label, setLabel] = useState('');
  const [options, setOptions] = useState('');
  const [aliases, setAliases] = useState('');
  const [show, setShow] = useState(offerColumn);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { message } = App.useApp();
  async function submit() {
    if (busy || !label.trim()) return;
    setBusy(true);
    setError('');
    try {
      const { code } = await api<{ code: string }>('/workbench/tag', {
        method: 'POST', body: JSON.stringify({ label: label.trim(), options: lines(options), aliases: lines(aliases) }),
      });
      close();
      try {
        await created(code, show);
        void message.success('已新增标签「' + label.trim() + '」');
      } catch {
        void message.warning('标签已创建，请刷新工作台查看。');
      }
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Modal open title="新增标签" onCancel={() => !busy && close()} onOk={() => void submit()}
      confirmLoading={busy} okText="创建标签" cancelText="取消" okButtonProps={{ disabled: !label.trim() }}>
      <div className="ud-tag-form">
        <p className="ud-help">新标签会加入共享标签库。请勿在标签名或选项中填写个人联系方式。</p>
        <label>标签名称<Input value={label} maxLength={128} placeholder="例如，试用意愿"
          onChange={e => setLabel(e.target.value)} /></label>
        <label>标签选项（选填）<Input.TextArea value={options} rows={3} onChange={e => setOptions(e.target.value)}
          placeholder="每行一个选项，留空可自由填写" /></label>
        <label>同义问法（选填）<Input.TextArea value={aliases} rows={2} onChange={e => setAliases(e.target.value)}
          placeholder="每行一条，导入问卷时用于匹配" /></label>
        {offerColumn && <Checkbox checked={show} onChange={e => setShow(e.target.checked)}>同时设为默认展示列</Checkbox>}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>
  );
}

export function AssignTag({ tags, fields, close, refresh, save }: {
  tags: DirectoryField[];
  fields: Record<string, string>;
  close: () => void;
  refresh: () => Promise<void>;
  save: (code: string, value: string) => Promise<void>;
}) {
  const [code, setCode] = useState<string>();
  const [value, setValue] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const choices = tags.filter(t => !t.is_builtin && !t.is_private);
  const field = choices.find(t => t.code === code);
  const choose = (key: string) => { setCode(key); setValue(fields[key] || ''); setError(''); };
  async function submit() {
    if (!field || busy || !value.trim()) return;
    setBusy(true);
    try {
      await save(field.code, value.trim());
      close();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Modal open title="添加标签" okText="保存标签" cancelText="取消" onCancel={() => !busy && close()}
      onOk={() => void submit()} confirmLoading={busy}
      okButtonProps={{ disabled: !field || !value.trim() || value.trim() === fields[field.code] }}>
      <div className="ud-tag-form">
        <div className="ud-tag-choice">
          <Select value={code} placeholder="选择自定义标签" aria-label="选择自定义标签"
            showSearch={{ optionFilterProp: 'label' }} onChange={choose}
            options={choices.map(t => ({ label: t.label, value: t.code }))}
            notFoundContent="暂无匹配标签，可在右侧新增" />
          <Button onClick={() => setCreating(true)}>新增标签</Button>
        </div>
        {field && (field.options.length ? (
          <Select aria-label="标签值" placeholder="选择标签值" value={value || undefined} onChange={setValue}
            options={field.options.map(v => ({ value: v, label: v }))} />
        ) : (
          <Input aria-label="标签值" placeholder="输入标签值" maxLength={2000}
            value={value} onChange={e => setValue(e.target.value)} />
        ))}
        {field && fields[field.code] && <p className="ud-help">保存后会更新原标签值，历史记录将保留。</p>}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
      {creating && <CreateTag close={() => setCreating(false)}
        created={async key => { await refresh(); choose(key); }} />}
    </Modal>
  );
}
